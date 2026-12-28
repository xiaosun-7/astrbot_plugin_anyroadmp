"""单飞（single-flight）内存缓存的行为测试。"""

from __future__ import annotations

import asyncio
import unittest

from armp_bot.cache import SingleFlightCache


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_requests_for_same_key_share_one_load(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def loader() -> str:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return "snapshot"

        cache: SingleFlightCache[str] = SingleFlightCache(30)
        first = asyncio.create_task(cache.get_or_load("live", loader))
        await started.wait()
        others = [asyncio.create_task(cache.get_or_load("live", loader)) for _ in range(4)]
        await asyncio.sleep(0)
        release.set()
        self.assertEqual(await asyncio.gather(first, *others), ["snapshot"] * 5)
        self.assertEqual(calls, 1)
        self.assertEqual(cache.size, 1)

    async def test_failure_is_not_cached_and_next_call_recovers(self) -> None:
        calls = 0

        async def flaky() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary failure")
            return "ok"

        cache: SingleFlightCache[str] = SingleFlightCache(30)
        with self.assertRaises(RuntimeError):
            await cache.get_or_load("key", flaky)
        self.assertEqual(cache.size, 0)
        self.assertEqual(await cache.get_or_load("key", flaky), "ok")
        self.assertEqual(calls, 2)

    async def test_ttl_uses_injected_clock_and_zero_disables_retention(self) -> None:
        now = [100.0]
        calls = 0

        async def loader() -> int:
            nonlocal calls
            calls += 1
            return calls

        cache: SingleFlightCache[int] = SingleFlightCache(10, clock=lambda: now[0])
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        now[0] = 109.9
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        now[0] = 110.0
        self.assertEqual(await cache.get_or_load("key", loader), 2)
        now[0] = 120.0
        self.assertEqual(await cache.get_or_load("key", loader, ttl=0), 3)
        self.assertEqual(await cache.get_or_load("key", loader, ttl=0), 4)

    async def test_different_keys_do_not_share_values(self) -> None:
        calls: list[str] = []

        async def loader_for(key: str) -> str:
            calls.append(key)
            return key.upper()

        cache: SingleFlightCache[str] = SingleFlightCache(30)
        self.assertEqual(
            await asyncio.gather(*(cache.get_or_load(key, lambda k=key: loader_for(k)) for key in ("a", "b", "a"))),
            ["A", "B", "A"],
        )
        # 同一 key 的并发请求被合并，因此一共回源两次。
        self.assertEqual(sorted(calls), ["a", "b"])

    async def test_expired_value_returns_immediately_and_refreshes_in_background(self) -> None:
        now = [100.0]
        calls = 0
        refresh_started = asyncio.Event()
        release_refresh = asyncio.Event()

        async def loader() -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                return 1
            refresh_started.set()
            await release_refresh.wait()
            return 2

        cache: SingleFlightCache[int] = SingleFlightCache(10, stale_grace_seconds=30, clock=lambda: now[0])
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        now[0] = 111.0
        # 已过期一秒，但仍在宽限期：两次读都立刻拿到旧值，并且只启动一个后台刷新。
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        await asyncio.wait_for(refresh_started.wait(), timeout=0.5)
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        self.assertEqual(calls, 2)
        self.assertEqual(cache.peek("key"), None)
        release_refresh.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(await cache.get_or_load("key", loader), 2)
        self.assertEqual(calls, 2)
        self.assertEqual(cache.peek("key"), 2)

    async def test_failed_background_refresh_keeps_snapshot_and_honors_cooldown(self) -> None:
        now = [100.0]
        calls = 0
        failed = asyncio.Event()

        async def loader() -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                return 1
            if calls == 2:
                failed.set()
                raise RuntimeError("upstream temporarily unavailable")
            return 3

        cache: SingleFlightCache[int] = SingleFlightCache(
            10, stale_grace_seconds=30, retry_delay_seconds=5, clock=lambda: now[0]
        )
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        now[0] = 111.0
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        await asyncio.wait_for(failed.wait(), timeout=0.5)
        await asyncio.sleep(0)
        self.assertEqual(cache.peek("key"), None)
        self.assertEqual(cache.size, 1)
        now[0] = 113.0
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        self.assertEqual(calls, 2, "冷却期内不重复击打已经失败的上游")
        now[0] = 117.0
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(await cache.get_or_load("key", loader), 3)
        self.assertEqual(calls, 3)

    async def test_grace_expiry_and_explicit_zero_disable_retention(self) -> None:
        now = [100.0]
        calls = 0

        async def loader() -> int:
            nonlocal calls
            calls += 1
            return calls

        cache: SingleFlightCache[int] = SingleFlightCache(10, stale_grace_seconds=30, clock=lambda: now[0])
        self.assertEqual(await cache.get_or_load("key", loader), 1)
        now[0] = 110.0
        self.assertEqual(await cache.get_or_load("key", loader, ttl=0), 2)
        self.assertEqual(cache.size, 0)
        self.assertEqual(await cache.get_or_load("key", loader), 3)
        self.assertEqual(cache.peek("key"), 3)
        now[0] = 151.0  # 第二次写入的新鲜期 10 秒 + 宽限 30 秒均已结束
        self.assertEqual(await cache.get_or_load("key", loader), 4)
        self.assertEqual(calls, 4)

    async def test_snapshot_round_trip_preserves_relative_freshness(self) -> None:
        now = [100.0]
        source: SingleFlightCache[str] = SingleFlightCache(10, stale_grace_seconds=30, clock=lambda: now[0])
        await source.get_or_load("key", lambda: asyncio.sleep(0, result="value"))
        exported = source.snapshot()["key"]
        self.assertEqual(exported.value, "value")
        self.assertAlmostEqual(exported.fresh_seconds, 10.0)
        self.assertAlmostEqual(exported.usable_seconds, 40.0)

        now[0] = 105.0
        restored: SingleFlightCache[str] = SingleFlightCache(10, stale_grace_seconds=30, clock=lambda: now[0])
        self.assertTrue(
            restored.restore(
                "key", exported.value, fresh_seconds=exported.fresh_seconds, usable_seconds=exported.usable_seconds
            )
        )
        self.assertEqual(restored.peek("key"), "value")
        self.assertFalse(restored.restore("bad", "x", fresh_seconds=-1, usable_seconds=0))
        self.assertFalse(restored.restore("bad2", "x", fresh_seconds=10, usable_seconds=-1))


if __name__ == "__main__":
    unittest.main()
