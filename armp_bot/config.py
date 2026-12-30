"""把 AstrBot 的原始配置字典收敛成一个带校验的不可变对象。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import ConfigurationError

DEFAULT_BASE_URL = "https://anyroadmp.com"


def _clamp_int(raw: Any, *, name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _clean_url(raw: Any, *, name: str) -> str:
    value = str(raw or "").strip().rstrip("/")
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ConfigurationError(f"配置项 {name} 必须是完整的 http(s) 地址。")
    # 基址不接受查询串或片段，避免与签名路径拼接后产生歧义。
    if parts.query or parts.fragment:
        raise ConfigurationError(f"配置项 {name} 只填写域名或路径前缀，不带查询参数。")
    return value


def _as_bool(raw: Any, *, default: bool = False) -> bool:
    """兼容 AstrBot 布尔开关与手工填写配置文件时常见的字符串写法。"""

    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return raw != 0
    value = str(raw).strip().casefold()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    return default


def _display_mode(raw: Any) -> str:
    """把面板选项和手工配置统一成 ``image`` / ``text``，未知值保持默认图片。"""

    if raw is None:
        return "image"
    value = str(raw).strip().casefold()
    if value in {"文字展示", "纯文字", "文字", "text", "plain", "false", "0", "off"}:
        return "text"
    return "image"


@dataclass(frozen=True, slots=True)
class Settings:
    """运行配置。

    公开功能只依赖 ``api_base``。开放 API 的私钥仅存路径，配置对象不持有私钥内容。
    """

    api_base: str = DEFAULT_BASE_URL
    api_timeout_seconds: float = 10.0
    cache_ttl_seconds: int = 30
    cache_stale_seconds: int = 90
    cache_persistence_enabled: bool = True
    startup_warmup: bool = True
    default_server: str = ""
    display_servers: str = "image"
    display_traffic: str = "image"
    display_location: str = "image"
    traffic_all_labels: bool = False
    leaderboard_page_size: int = 10
    event_limit: int = 5
    task_limit: int = 5
    use_system_proxy: bool = False
    open_api_base: str = DEFAULT_BASE_URL + "/open/v1"
    open_api_enabled: bool = False
    armp_key_id: str = ""
    armp_private_key_path: str = ""

    @property
    def open_api_configured(self) -> bool:
        """是否已具备调用官方个人接口的三项开关；具体文件校验仍由客户端完成。"""

        return bool(self.open_api_enabled and self.armp_key_id and self.armp_private_key_path)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any] | None) -> Settings:
        src: Mapping[str, Any] = raw or {}
        timeout_raw = src.get("api_timeout_seconds", 10.0)
        try:
            timeout = float(timeout_raw)
        except (TypeError, ValueError):
            timeout = 10.0
        timeout = max(2.0, min(30.0, timeout))
        return cls(
            api_base=_clean_url(src.get("api_base", DEFAULT_BASE_URL), name="api_base") or DEFAULT_BASE_URL,
            api_timeout_seconds=timeout,
            cache_ttl_seconds=_clamp_int(
                src.get("cache_ttl_seconds", 30),
                name="cache_ttl_seconds",
                default=30,
                low=0,
                high=600,
            ),
            cache_stale_seconds=_clamp_int(
                src.get("cache_stale_seconds", 90),
                name="cache_stale_seconds",
                default=90,
                low=0,
                high=600,
            ),
            cache_persistence_enabled=_as_bool(src.get("cache_persistence_enabled", True), default=True),
            startup_warmup=_as_bool(src.get("startup_warmup", True), default=True),
            default_server=str(src.get("default_server", "") or "").strip(),
            display_servers=_display_mode(src.get("display_servers")),
            display_traffic=_display_mode(src.get("display_traffic")),
            display_location=_display_mode(src.get("display_location")),
            traffic_all_labels=_as_bool(src.get("traffic_all_labels", False)),
            leaderboard_page_size=_clamp_int(
                src.get("leaderboard_page_size", 10),
                name="leaderboard_page_size",
                default=10,
                low=3,
                high=20,
            ),
            event_limit=_clamp_int(
                src.get("event_limit", 5),
                name="event_limit",
                default=5,
                low=1,
                high=10,
            ),
            task_limit=_clamp_int(
                src.get("task_limit", 5),
                name="task_limit",
                default=5,
                low=1,
                high=20,
            ),
            use_system_proxy=_as_bool(src.get("use_system_proxy", False)),
            open_api_base=_clean_url(
                src.get("open_api_base", DEFAULT_BASE_URL + "/open/v1"),
                name="open_api_base",
            )
            or DEFAULT_BASE_URL + "/open/v1",
            open_api_enabled=_as_bool(src.get("open_api_enabled", False)),
            armp_key_id=str(src.get("armp_key_id", "") or "").strip(),
            armp_private_key_path=str(src.get("armp_private_key_path", "") or "").strip(),
        )

    def resolve_private_key_path(self, base_dir: Path) -> Path | None:
        """空路径表示未配置；相对路径相对于 AstrBot 的数据目录解析。"""

        if not self.armp_private_key_path:
            return None
        path = Path(self.armp_private_key_path).expanduser()
        return path if path.is_absolute() else base_dir / path
