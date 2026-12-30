"""AnyRoadMP 异步 HTTP 客户端。

包含两组接口：

* 网站公开 JSON：用于零配置查询，不代表官方承诺长期兼容的开放协议；
* ``/open/v1``：官方开放 API，每个请求都按文档做 Ed25519 签名。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import quote, urlencode

from . import __version__
from .cache import SingleFlightCache
from .config import Settings
from .errors import (
    AnyRoadMPError,
    ConfigurationError,
    NotFoundError,
    OpenApiNotConfigured,
    UpstreamError,
)
from .signer import Ed25519Signer

try:  # aiohttp 是运行依赖；延迟报错让纯格式化单元测试也能被导入。
    import aiohttp
except ImportError:  # pragma: no cover
    aiohttp = None  # type: ignore[assignment]

LOGGER = logging.getLogger(__name__)
_RETRYABLE_STATUS = frozenset({500, 502, 503, 504})
_CACHE_SNAPSHOT_VERSION = 1
_CACHE_SNAPSHOT_NAME = "public_cache.json"
_CACHE_SNAPSHOT_LIMIT = 512
# 司机号到账号的映射变化很少：仍按配置刷新，但至少新鲜 5 分钟、可无感回旧 30 分钟。
_IDENTITY_MIN_TTL = 300.0
_IDENTITY_MIN_STALE = 1800.0
# 档案统计不是实时位置：新鲜期遵循用户配置，过期后至少允许 5 分钟先回旧值并后台刷新。
_PROFILE_MIN_STALE = 300.0


def _segment(value: object) -> str:
    return quote(str(value), safe="")


def _query(params: Mapping[str, Any] | None) -> str:
    if not params:
        return ""
    clean = {str(k): str(v) for k, v in params.items() if v is not None and str(v) != ""}
    return urlencode(clean, quote_via=quote, safe="-._~")


class AnyRoadMPClient:
    """一个插件实例对应一个客户端；缓存和连接池都归属于该实例。"""

    def __init__(
        self,
        settings: Settings,
        *,
        base_dir: Path | None = None,
        session: Any | None = None,
        signer: Ed25519Signer | None = None,
        sleep: Any = asyncio.sleep,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._base_dir = base_dir or Path.cwd()
        self._session = session
        self._owns_session = session is None
        self._signer = signer
        self._sleep = sleep
        self._wall_clock = wall_clock
        self._cache: SingleFlightCache[Any] = SingleFlightCache(
            settings.cache_ttl_seconds,
            stale_grace_seconds=settings.cache_stale_seconds,
        )
        self._snapshot_path = (
            Path(base_dir) / _CACHE_SNAPSHOT_NAME
            if base_dir is not None and settings.cache_persistence_enabled and settings.cache_ttl_seconds > 0
            else None
        )
        self._closed = False
        self._restore_snapshot()

    # ------------------------------------------------------------------ lifecycle
    def _ensure_http(self) -> Any:
        if aiohttp is None:  # pragma: no cover
            raise ConfigurationError("缺少 aiohttp 依赖，请先执行 pip install -r requirements.txt。")
        if self._closed:
            raise ConfigurationError("HTTP 客户端已关闭，请重新加载插件。")
        if self._session is None or getattr(self._session, "closed", False):
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._settings.api_timeout_seconds),
                trust_env=self._settings.use_system_proxy,
                connector=aiohttp.TCPConnector(
                    limit=32,
                    ttl_dns_cache=600,
                    keepalive_timeout=75,
                ),
                headers={
                    "User-Agent": f"AnyRoadMP-AstrBot/{__version__}",
                    "Accept": "application/json",
                },
            )
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        session, owns = self._session, self._owns_session
        self._session = None
        if not self._closed:
            self.flush_snapshot()
        self._closed = True
        self._cache.clear()
        if session is not None and owns and not getattr(session, "closed", True):
            await session.close()

    # ------------------------------------------------------------------ disk snapshot
    def _restore_snapshot(self) -> None:
        """恢复正常重载前的公开快照；只接受仍在有效期内的数据。"""

        path = self._snapshot_path
        if path is None:
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("version") != _CACHE_SNAPSHOT_VERSION:
                return
            saved_at = float(raw["saved_at"])
            entries = raw["entries"]
            if not isinstance(entries, dict) or not math.isfinite(saved_at):
                return
            age = max(0.0, self._wall_clock() - saved_at)
            restored = 0
            for key, item in entries.items():
                if restored >= _CACHE_SNAPSHOT_LIMIT:
                    break
                if (
                    not isinstance(key, str)
                    or not key.startswith(("http://", "https://"))
                    or not isinstance(item, dict)
                ):
                    continue
                try:
                    fresh = float(item["fresh_seconds"]) - age
                    usable = float(item["usable_seconds"]) - age
                except (KeyError, TypeError, ValueError):
                    continue
                if not (math.isfinite(fresh) and math.isfinite(usable)):
                    continue
                if self._cache.restore(key, item.get("value"), fresh_seconds=fresh, usable_seconds=usable):
                    restored += 1
        except (OSError, ValueError, TypeError, KeyError):
            # 缓存损坏或权限变化只影响加速，不影响查询本身。
            return

    def _save_snapshot(self) -> None:
        path = self._snapshot_path
        if path is None:
            return
        try:
            entries: dict[str, dict[str, Any]] = {}
            for key, snapshot in self._cache.snapshot().items():
                if len(entries) >= _CACHE_SNAPSHOT_LIMIT:
                    break
                if not isinstance(key, str) or not key.startswith(("http://", "https://")):
                    continue
                # 开放 API 查询带签名且可能返回个人结果，不进入磁盘快照。
                if self._settings.open_api_enabled and key.startswith(self._settings.open_api_base.rstrip("/") + "/"):
                    continue
                entries[key] = {
                    "value": snapshot.value,
                    "fresh_seconds": snapshot.fresh_seconds,
                    "usable_seconds": snapshot.usable_seconds,
                }
            payload = json.dumps(
                {"version": _CACHE_SNAPSHOT_VERSION, "saved_at": self._wall_clock(), "entries": entries},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_name: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=path.parent,
                    prefix=path.name + ".",
                    suffix=".tmp",
                    delete=False,
                ) as handle:
                    tmp_name = handle.name
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, path)
                tmp_name = None
            finally:
                if tmp_name is not None:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
        except (OSError, TypeError, ValueError) as exc:
            LOGGER.debug("AnyRoadMP cache snapshot was not saved: %s", type(exc).__name__)

    def flush_snapshot(self) -> None:
        """立即把当前有效公开缓存原子落盘；关闭后在途加载不再写盘。"""

        if not self._closed:
            self._save_snapshot()

    async def __aenter__(self) -> AnyRoadMPClient:
        self._ensure_http()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    # ------------------------------------------------------------------ transport
    def _ensure_signer(self) -> Ed25519Signer:
        if not self._settings.open_api_enabled:
            raise OpenApiNotConfigured()
        if self._signer is None:
            key_id = self._settings.armp_key_id
            if not key_id:
                raise ConfigurationError("已启用「官方开放接口」，但还没填 Key ID。")
            path = self._settings.resolve_private_key_path(self._base_dir)
            if path is None:
                raise ConfigurationError("已启用「官方开放接口」，但还没填 Ed25519 私钥路径。")
            if not path.is_file():
                raise ConfigurationError("「官方开放接口」的私钥文件不存在，请检查插件设置里的 Ed25519 私钥路径。")
            self._signer = Ed25519Signer.from_file(key_id, path)
        return self._signer

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        signed: bool = False,
        not_found: str = "没有找到对应的数据。",
    ) -> Any:
        method = method.upper()
        if method != "GET":
            # 当前版本只读；禁止把未审计的写请求混入签名通道。
            raise ValueError("AnyRoadMP client only supports read-only requests")
        attempts = 3
        last_failure: Exception | None = None
        for attempt in range(attempts):
            headers: dict[str, str] = {}
            if signed:
                headers.update(self._ensure_signer().headers(method=method, url=url, body=b""))
            try:
                session = self._ensure_http()
                async with session.request(method, url, headers=headers) as response:
                    status = int(response.status)
                    if 200 <= status < 300:
                        try:
                            return await response.json(content_type=None)
                        except (json.JSONDecodeError, ValueError, TypeError) as exc:
                            raise UpstreamError("AnyRoadMP 返回了无法解析的数据，请稍后再试。") from exc
                    if status == 404:
                        raise NotFoundError(not_found)
                    if signed and status in (401, 403):
                        raise ConfigurationError(
                            "「官方开放接口」鉴权未通过。请检查 Key ID、Ed25519 私钥与 AnyRoadMP 登记的公钥是否一致。"
                        )
                    if status == 429:
                        raise UpstreamError("AnyRoadMP 请求有点频繁，请稍后再试。", status=429)
                    if status in _RETRYABLE_STATUS:
                        failure = UpstreamError(
                            f"AnyRoadMP 服务暂时不可用（HTTP {status}），请稍后再试。", status=status
                        )
                        if signed:
                            raise failure
                        last_failure = failure
                    else:
                        raise UpstreamError(f"AnyRoadMP 暂时无法处理这个查询（HTTP {status}）。", status=status)
            except AnyRoadMPError as exc:
                # 公开 API 的 5xx 可在本轮做有限重试；开放 API 每个 nonce 只应使用一次。
                if signed or not isinstance(exc, UpstreamError) or exc.status not in _RETRYABLE_STATUS:
                    raise
                last_failure = exc
            except (TimeoutError, asyncio.TimeoutError) as exc:
                if signed:
                    raise UpstreamError("连接 AnyRoadMP 超时或失败，请稍后再试。") from exc
                last_failure = exc
            except Exception as exc:
                if aiohttp is not None and isinstance(exc, aiohttp.ClientError):
                    if signed:
                        raise UpstreamError("连接 AnyRoadMP 超时或失败，请稍后再试。") from exc
                    last_failure = exc
                else:
                    raise
            if attempt + 1 < attempts:
                await self._sleep(0.35 * (2**attempt))
        if isinstance(last_failure, AnyRoadMPError):
            raise last_failure
        LOGGER.warning("AnyRoadMP request failed after retries: %s", type(last_failure).__name__)
        raise UpstreamError("连接 AnyRoadMP 超时或失败，请稍后再试。")

    async def _public(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        ttl: float | None = None,
        stale_grace: float | None = None,
        not_found: str = "没有找到对应的数据。",
    ) -> Any:
        assert path.startswith("/")
        qs = _query(params)
        url = f"{self._settings.api_base}{path}" + (f"?{qs}" if qs else "")
        ttl_value = self._settings.cache_ttl_seconds if ttl is None else ttl

        async def load() -> Any:
            return await self._request_json("GET", url, not_found=not_found)

        # 即使本次 TTL 为 0，也通过缓存层合并同一时刻的并发回源。
        return await self._cache.get_or_load(
            url,
            load,
            ttl=max(0.0, ttl_value),
            stale_grace=stale_grace,
        )

    async def _open(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        not_found: str = "没有找到对应的数据。",
        max_ttl: float | None = None,
    ) -> Any:
        self._ensure_signer()
        assert path.startswith("/")
        qs = _query(params)
        url = f"{self._settings.open_api_base}{path}" + (f"?{qs}" if qs else "")
        ttl = self._settings.cache_ttl_seconds if max_ttl is None else min(self._settings.cache_ttl_seconds, max_ttl)
        return await self._cache.get_or_load(
            "open:" + url,
            lambda: self._request_json("GET", url, signed=True, not_found=not_found),
            ttl=ttl,
            stale_grace=0.0,
        )

    # ------------------------------------------------------------------ public JSON
    async def servers(self) -> dict[str, Any]:
        return await self._public("/api/servers", ttl=min(self._settings.cache_ttl_seconds, 10))

    async def live(self) -> dict[str, Any]:
        # 路况由司机自己更新；返回稍早的公开快照并后台刷新，最多多用 10 秒旧值。
        ttl = 0 if self._settings.cache_ttl_seconds == 0 else min(self._settings.cache_ttl_seconds, 5)
        stale = 0.0 if ttl == 0 else min(float(self._settings.cache_stale_seconds), 10.0)
        return await self._public("/api/live", ttl=ttl, stale_grace=stale)

    async def catalog(self) -> dict[str, Any]:
        # 城市坐标属于静态目录，允许比实时数据更长的缓存。
        ttl = 0 if self._settings.cache_ttl_seconds == 0 else max(self._settings.cache_ttl_seconds, 300)
        return await self._public("/api/catalog", ttl=ttl)

    async def account_by_number(self, number: int | str) -> dict[str, Any]:
        base_ttl = float(self._settings.cache_ttl_seconds)
        if base_ttl <= 0:
            ttl, stale = 0.0, 0.0
        else:
            ttl = max(base_ttl, _IDENTITY_MIN_TTL)
            configured_stale = float(self._settings.cache_stale_seconds)
            stale = max(configured_stale, _IDENTITY_MIN_STALE) if configured_stale > 0 else 0.0
        return await self._public(
            f"/api/numbers/{_segment(number)}",
            ttl=ttl,
            stale_grace=stale,
            not_found="没有找到这个司机号，请检查号码是否正确。",
        )

    def _profile_stale_grace(self) -> float:
        configured = float(self._settings.cache_stale_seconds)
        return max(configured, _PROFILE_MIN_STALE) if configured > 0 else 0.0

    async def career(self, driver_id: int | str) -> dict[str, Any]:
        return await self._public(
            f"/api/drivers/{_segment(driver_id)}/career",
            stale_grace=self._profile_stale_grace(),
            not_found="这位司机还没有公开生涯数据。",
        )

    async def licence(self, driver_id: int | str) -> dict[str, Any]:
        return await self._public(
            f"/api/drivers/{_segment(driver_id)}/licence",
            stale_grace=self._profile_stale_grace(),
            not_found="暂时没有这位司机的驾照数据。",
        )

    async def standing(self, driver_id: int | str) -> dict[str, Any]:
        return await self._public(
            f"/api/drivers/{_segment(driver_id)}/standing",
            stale_grace=self._profile_stale_grace(),
            not_found="暂时没有这位司机的信誉数据。",
        )

    async def leaderboard(self, period: str, by: str) -> dict[str, Any]:
        return await self._public("/api/leaderboard", {"period": period, "by": by, "kind": "all"})

    async def vtc_rankings(self, period: str, metric: str) -> dict[str, Any]:
        return await self._public("/api/vtc/rankings", {"period": period, "metric": metric})

    async def rescue_rankings(self, period: str) -> dict[str, Any]:
        return await self._public("/api/rescue-leaderboard", {"period": period})

    async def events(self) -> dict[str, Any]:
        return await self._public("/api/events")

    async def event(self, event_id: str) -> dict[str, Any]:
        return await self._public(
            f"/api/events/{_segment(event_id)}", not_found="没有找到这场活动，可能尚未公开或已下线。"
        )

    async def posts(self) -> dict[str, Any]:
        return await self._public("/api/posts")

    async def post(self, slug: str) -> dict[str, Any]:
        return await self._public(f"/api/posts/{_segment(slug)}", not_found="没有找到这篇公告，可能已撤回。")

    async def tasks(self, server: str | None = None) -> dict[str, Any]:
        return await self._public("/api/tasks", {"server": server} if server else None)

    async def streams(self) -> dict[str, Any]:
        return await self._public("/api/streams")

    async def roles(self) -> dict[str, Any]:
        return await self._public("/api/roles")

    async def site(self) -> dict[str, Any]:
        return await self._public("/api/site")

    # ------------------------------------------------------------------ signed Open API
    async def open_search_players(self, query: str, limit: int = 5) -> dict[str, Any]:
        return await self._open("/players", {"q": query, "limit": limit})

    async def open_search_vtcs(self, query: str, limit: int = 5) -> dict[str, Any]:
        return await self._open("/vtcs", {"q": query, "limit": limit})

    async def open_vtc_by_tag(self, tag: str) -> dict[str, Any]:
        return await self._open(f"/vtcs/by-tag/{_segment(tag)}", not_found="没有找到这个标签的车队。")

    async def open_player_live(self, driver_id: int | str) -> dict[str, Any]:
        # 在线状态是实时信息：即使公共缓存配置更长，也只复用最多 5 秒内的结果，且不返回过期宽限值。
        return await self._open(
            f"/players/{_segment(driver_id)}/live",
            not_found="没有找到这名司机的在线状态。",
            max_ttl=5.0,
        )
