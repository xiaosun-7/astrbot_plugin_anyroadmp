"""查询延迟相关行为：并发聚合、绑定快速路径、预热与取消清理。

这些测试只使用内存假客户端和可控事件，不访问 AnyRoadMP 或真实聊天平台。
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from armp_bot import AnyRoadMPService, Settings

PROFILE_FIXTURES = {
    "total": {
        "km": 123.4,
        "verifiedKm": 100.0,
        "delivered": 7,
        "verified": 6,
        "hours": 2.5,
        "points": 15,
        "avgDamage": 0.0,
    },
    "week": {"km": 12.3, "delivered": 1, "hours": 0.5},
}
LICENCE_FIXTURE = {"licence": {"statusLabel": "正常", "points": 12, "maxPoints": 12}}
STANDING_FIXTURE = {"status": "clean", "windowDays": 30}
LIVE_FIXTURE = {"server": "asia-1", "trucks": [[42, 120.0, -300.0, 1.5]], "ts": 1_800_000_000_000}


class _ControlledClient:
    """用一道闸门同时截住三段档案请求，证明它们同时在途。"""

    def __init__(self) -> None:
        self.started: set[str] = set()
        self.all_started = asyncio.Event()
        self.release = asyncio.Event()
        self.account_calls = 0
        self.closed = False

    async def _wait(self, name: str) -> None:
        self.started.add(name)
        if len(self.started) == 3:
            self.all_started.set()
        await self.release.wait()

    async def career(self, driver_id: int) -> dict:
        await self._wait("career")
        return PROFILE_FIXTURES

    async def licence(self, driver_id: int) -> dict:
        await self._wait("licence")
        return LICENCE_FIXTURE

    async def standing(self, driver_id: int) -> dict:
        await self._wait("standing")
        return STANDING_FIXTURE

    async def account_by_number(self, number: int) -> dict:
        self.account_calls += 1
        return {"account": {"id": 42, "name": "小孙", "since": "2026-10-31"}}

    async def close(self) -> None:
        self.closed = True


class _ControlledLocationClient:
    def __init__(self) -> None:
        self.account_started = asyncio.Event()
        self.live_started = asyncio.Event()
        self.release = asyncio.Event()
        self.closed = False

    async def account_by_number(self, number: int) -> dict:
        self.account_started.set()
        await self.release.wait()
        return {"account": {"id": 42, "name": "小孙"}}

    async def live(self) -> dict:
        self.live_started.set()
        await self.release.wait()
        return LIVE_FIXTURE

    async def close(self) -> None:
        self.closed = True


class _WarmClient:
    """记录所有预热调用；用极短 sleep 观测在途并发上限。"""

    def __init__(self, delay: float = 0.01) -> None:
        self.delay = delay
        self.calls: list[tuple[object, ...]] = []
        self.active = 0
        self.max_active = 0
        self.closed = False

    async def _call(self, name: str, *args: object, payload: object | None = None) -> object:
        self.calls.append((name, *args))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if name == "events":
                raise RuntimeError("simulated endpoint outage")
            if payload is not None:
                return payload
            return {}
        finally:
            self.active -= 1

    async def servers(self) -> object:
        return await self._call("servers")

    async def live(self) -> object:
        return await self._call("live")

    async def catalog(self) -> object:
        return await self._call("catalog")

    async def events(self) -> object:
        return await self._call("events")

    async def posts(self) -> object:
        posts = [{"slug": f"p{index}", "date": f"2026-12-{index:02d}"} for index in range(1, 6)]
        return await self._call("posts", payload={"posts": posts})

    async def post(self, slug: str) -> object:
        return await self._call("post", slug)

    async def tasks(self, server: str | None) -> object:
        return await self._call("tasks", server)

    async def leaderboard(self, period: str, by: str) -> object:
        return await self._call("leaderboard", period, by)

    async def vtc_rankings(self, period: str, metric: str) -> object:
        return await self._call("vtc_rankings", period, metric)

    async def rescue_rankings(self, period: str) -> object:
        return await self._call("rescue_rankings", period)

    async def streams(self) -> object:
        return await self._call("streams")

    async def roles(self) -> object:
        return await self._call("roles")

    async def career(self, driver_id: int) -> object:
        return await self._call("career", driver_id)

    async def licence(self, driver_id: int) -> object:
        return await self._call("licence", driver_id)

    async def standing(self, driver_id: int) -> object:
        return await self._call("standing", driver_id)

    async def account_by_number(self, number: int) -> dict:
        return await self._call("account_by_number", number, payload={"account": {"id": 42, "name": "小孙"}})

    async def close(self) -> None:
        self.closed = True


class LatencyBehaviorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="anyroadmp-latency-")
        self.addCleanup(self._tmp.cleanup)
        self.base_dir = Path(self._tmp.name)

    async def test_bound_profile_uses_known_id_and_runs_all_public_requests_in_parallel(self) -> None:
        client = _ControlledClient()
        service = AnyRoadMPService(Settings(startup_warmup=False), client=client, base_dir=self.base_dir)
        self.assertIsNotNone(service.bindings)
        await service.bindings.bind("qq-main:u1", number=7021, driver_id=42, name="小孙", bound_at=1.0)
        task = asyncio.create_task(service.handle_text("查询", "qq-main:u1"))
        try:
            await asyncio.wait_for(client.all_started.wait(), timeout=0.5)
            # 如果仍是顺序请求，这里只会看到 career；后两项会超时。
            self.assertEqual(client.started, {"career", "licence", "standing"})
            client.release.set()
            reply = await asyncio.wait_for(task, timeout=0.5)
        finally:
            client.release.set()
            await service.close()
        self.assertIn("小孙", reply)
        self.assertIn("123.4 km", reply)
        self.assertIn("2026-10-31", reply, "快速路径仍保留加入日期等基础资料")
        self.assertEqual(client.account_calls, 1)
        self.assertEqual(
            client.started,
            {"career", "licence", "standing"},
            "三段档案不等待账号查询，拿到已保存的 driver_id 后立即并发",
        )

    async def test_explicit_location_fetches_identity_and_live_in_parallel(self) -> None:
        client = _ControlledLocationClient()
        service = AnyRoadMPService(Settings(startup_warmup=False), client=client, base_dir=self.base_dir)
        task = asyncio.create_task(service.handle_text("位置 7021", "qq-main:u1"))
        try:
            await asyncio.wait_for(
                asyncio.gather(client.account_started.wait(), client.live_started.wait()), timeout=0.5
            )
            client.release.set()
            reply = await asyncio.wait_for(task, timeout=0.5)
        finally:
            client.release.set()
            await service.close()
        self.assertIn("小孙 在线位置", reply)
        self.assertIn("X 120", reply)

    async def test_decoding_account_envelope_for_bound_lookup_still_works(self) -> None:
        client = _ControlledClient()
        service = AnyRoadMPService(Settings(startup_warmup=False), client=client, base_dir=self.base_dir)
        client.release.set()
        try:
            # 不绑定、显式给号码：必须从 {"account": {...}} 中解出数字 ID 与昵称。
            task = asyncio.create_task(service.handle_text("查询 7021", "qq-main:u1"))
            await asyncio.sleep(0)
            reply = await asyncio.wait_for(task, timeout=0.5)
        finally:
            await service.close()
        self.assertEqual(client.account_calls, 1)
        self.assertIn("小孙", reply)
        self.assertIn("123.4 km", reply)
        self.assertIn("信誉", reply)

    async def test_warmup_preheats_common_pages_recent_drivers_and_top_posts(self) -> None:
        client = _WarmClient()
        service = AnyRoadMPService(Settings(), client=client, base_dir=self.base_dir)
        self.assertIsNotNone(service.bindings)
        for index in range(7):
            await service.bindings.bind(
                f"u{index}", number=7000 + index, driver_id=100 + index, name=f"司机{index}", bound_at=float(index)
            )
        # 同一司机被另一位用户更晚绑定：预热应按 driver_id 去重，而不是按用户条数重复请求。
        await service.bindings.bind("duplicate", number=7006, driver_id=106, name="司机6", bound_at=7.0)
        try:
            await asyncio.wait_for(service.warmup(), timeout=1.0)
        finally:
            await service.close()

        names = [call[0] for call in client.calls]
        for common in (
            "servers",
            "live",
            "catalog",
            "events",
            "posts",
            "tasks",
            "leaderboard",
            "vtc_rankings",
            "rescue_rankings",
            "streams",
            "roles",
        ):
            self.assertIn(common, names)
        for method in ("career", "licence", "standing"):
            drivers = [call[1] for call in client.calls if call[0] == method]
            self.assertEqual(sorted(drivers), [102, 103, 104, 105, 106], "只预热最近五个去重司机")
        self.assertEqual(
            [call for call in client.calls if call[0] == "post"], [("post", "p5"), ("post", "p4"), ("post", "p3")]
        )
        self.assertLessEqual(client.max_active, 6, "后台预热必须受并发上限保护")
        self.assertGreaterEqual(client.max_active, 2, "独立页面和档案段应当并发，不能串行等待")
        self.assertEqual(client.active, 0)

    async def test_warmup_can_be_disabled_and_bind_still_primes_only_when_cache_is_on(self) -> None:
        disabled_client = _WarmClient(delay=0.0)
        disabled = AnyRoadMPService(Settings(startup_warmup=False), client=disabled_client, base_dir=self.base_dir)
        self.assertIsNone(disabled.start_warmup())
        await asyncio.sleep(0.02)
        self.assertEqual(disabled_client.calls, [])
        await disabled.close()

        enabled_client = _WarmClient(delay=0.0)
        enabled = AnyRoadMPService(Settings(startup_warmup=False), client=enabled_client, base_dir=self.base_dir)
        try:
            reply = await enabled.handle_text("绑定 7021", "qq-main:new-user")
            await asyncio.sleep(0.05)
        finally:
            await enabled.close()
        self.assertIn("绑定成功", reply)
        self.assertIn(("account_by_number", 7021), enabled_client.calls)
        for method in ("career", "licence", "standing"):
            self.assertIn((method, 42), enabled_client.calls)

    async def test_close_cancels_unfinished_background_prewarm(self) -> None:
        client = _WarmClient(delay=5.0)
        service = AnyRoadMPService(Settings(), client=client, base_dir=self.base_dir)
        task = service.start_warmup()
        self.assertIsNotNone(task)
        await asyncio.sleep(0.01)
        await asyncio.wait_for(service.close(), timeout=0.5)
        self.assertTrue(task.done())
        self.assertTrue(task.cancelled())
        self.assertTrue(client.closed)
        self.assertEqual(client.active, 0)


if __name__ == "__main__":
    unittest.main()
