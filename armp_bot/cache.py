"""异步内存缓存：TTL、过期后后台刷新与同 key 的单飞（single-flight）。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(slots=True)
class _Entry(Generic[T]):
    value: T
    expires_at: float
    stale_until: float
    retry_at: float = 0.0


@dataclass(frozen=True, slots=True)
class CacheSnapshot(Generic[T]):
    """供客户端持久化使用的相对时效；不暴露单调时钟的绝对值。"""

    value: T
    fresh_seconds: float
    usable_seconds: float


class SingleFlightCache(Generic[T]):
    """带 TTL 的进程内缓存。

    - ``ttl <= 0`` 关闭缓存，但仍保留同一时刻同 key 的在途请求合并。
    - ``stale_grace_seconds`` 开启 stale-while-revalidate：超过新鲜期、仍在
      宽限期内时先返回旧值，并只启动一个后台刷新任务。
    - 回源抛错不写入失败结果；后台刷新失败时短暂冷却，已有快照不会卡住
      Future，也不会被错误覆盖。
    - 单进程内有效；是否持久化由客户端决定，缓存本身只存在内存里。
    """

    def __init__(
        self,
        ttl_seconds: float,
        *,
        stale_grace_seconds: float = 0.0,
        retry_delay_seconds: float = 0.5,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._stale_grace = max(0.0, float(stale_grace_seconds))
        self._retry_delay = max(0.0, float(retry_delay_seconds))
        self._clock = clock
        self._entries: dict[str, _Entry[T]] = {}
        self._inflight: dict[str, asyncio.Task[T]] = {}

    def peek(self, key: str) -> T | None:
        """只读查看仍在新鲜期内的值；过期快照留给 ``get_or_load`` 判断。"""

        entry = self._entries.get(key)
        if entry is None:
            return None
        now = self._clock()
        if entry.expires_at > now:
            return entry.value
        if entry.stale_until <= now:
            self._entries.pop(key, None)
        return None

    def _task_finished(self, task: asyncio.Task[T]) -> None:
        # 后台刷新没有调用方 await；在这里取走异常，避免未检索异常告警。
        if task.cancelled():
            return
        try:
            task.exception()
        except asyncio.CancelledError:
            pass

    def _start(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        ttl: float,
        grace: float,
    ) -> asyncio.Task[T]:
        task = asyncio.create_task(self._load_and_store(key, loader, ttl, grace))
        self._inflight[key] = task
        task.add_done_callback(self._task_finished)
        return task

    async def get_or_load(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        *,
        ttl: float | None = None,
        stale_grace: float | None = None,
    ) -> T:
        """返回缓存值；``ttl=0`` 跳过旧缓存，只保留并发合并。"""

        effective_ttl = self._ttl if ttl is None else max(0.0, float(ttl))
        effective_grace = self._stale_grace if stale_grace is None else max(0.0, float(stale_grace))
        now = self._clock()
        entry = self._entries.get(key)
        if entry is not None and now < entry.expires_at and effective_ttl > 0:
            return entry.value

        task = self._inflight.get(key)
        if entry is not None and effective_ttl > 0:
            # 宽限期由配置上限与 TTL 成比例决定；调用方不能靠 stale_grace 绕过 TTL=0。
            usable_until = min(entry.stale_until, entry.expires_at + effective_ttl * 3)
            if usable_until > now and effective_grace > 0:
                if task is None and now >= entry.retry_at:
                    self._start(key, loader, effective_ttl, min(effective_grace, effective_ttl * 3))
                return entry.value
            self._entries.pop(key, None)
        elif effective_ttl <= 0:
            self._entries.pop(key, None)

        if task is None:
            task = self._start(key, loader, effective_ttl, effective_grace)
        # 调用方被取消时，独立回源任务仍会自行清理，不留下悬空异常。
        return await asyncio.shield(task)

    async def _load_and_store(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
        ttl: float,
        grace: float,
    ) -> T:
        try:
            value = await loader()
            if ttl > 0:
                now = self._clock()
                expires_at = now + ttl
                self._entries[key] = _Entry(
                    value=value,
                    expires_at=expires_at,
                    stale_until=expires_at + (grace if grace > 0 else 0.0),
                )
            return value
        except asyncio.CancelledError:
            raise
        except Exception:
            # 后台刷新失败后保留原快照到宽限期结束，并在冷却期内避免每个请求都回源。
            stale = self._entries.get(key)
            if stale is not None and self._clock() < stale.stale_until:
                stale.retry_at = self._clock() + self._retry_delay
            raise
        finally:
            # 必须由同一事件循环里的回源任务清理自己。
            self._inflight.pop(key, None)

    def snapshot(self) -> dict[str, CacheSnapshot[T]]:
        """导出仍在新鲜期或宽限期内的条目，供客户端按需落盘。"""

        now = self._clock()
        result: dict[str, CacheSnapshot[T]] = {}
        for key, entry in self._entries.items():
            if entry.stale_until <= now:
                continue
            result[key] = CacheSnapshot(
                value=entry.value,
                fresh_seconds=entry.expires_at - now,
                usable_seconds=entry.stale_until - now,
            )
        return result

    def restore(
        self,
        key: str,
        value: T,
        *,
        fresh_seconds: float,
        usable_seconds: float,
    ) -> bool:
        """恢复一条尚未过期的快照；负的新鲜剩余表示已过期但可后台刷新。"""

        if usable_seconds <= 0 or self._ttl <= 0:
            return False
        capped_fresh = min(float(fresh_seconds), float(usable_seconds))
        now = self._clock()
        self._entries[key] = _Entry(
            value=value,
            expires_at=now + capped_fresh,
            stale_until=now + float(usable_seconds),
        )
        return True

    def clear(self) -> None:
        self._entries.clear()

    @property
    def size(self) -> int:
        now = self._clock()
        return sum(1 for entry in self._entries.values() if entry.stale_until > now)
