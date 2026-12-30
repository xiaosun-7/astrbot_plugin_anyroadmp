"""AstrBot entry point for AnyRoadMP.

The plugin keeps transport-independent logic in :mod:`armp_bot`.  This module is
the small adapter between AstrBot events and the AnyRoadMPService.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image as MessageImage
from astrbot.api.star import Context, Star, StarTools

from .armp_bot import PLUGIN_NAME, AnyRoadMPService, CommandReply, Settings
from .armp_bot.commands import (
    COMMAND_ENTRY_PATTERN,
    DIRECT_COMMAND_NAMES,
    INVOCATION_NAMES,
    is_standard_command_entry,
    normalize_command_text,
    parse_invocation,
)
from .armp_bot.errors import AnyRoadMPError, ConfigurationError


class AnyRoadMPPlugin(Star):
    """AnyRoadMP 驾驶助手：直接指令入口与按用户隔离的跨会话绑定。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self._config: dict[str, Any] = dict(config or {})
        self._service: AnyRoadMPService | None = None
        self._service_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """准备数据目录并启动后台预热；网络请求不阻塞插件加载。"""

        # get_data_dir 是 AstrBot 管理的插件私有目录，适合放个人绑定和私钥。
        self._data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        # 提前校验配置，这样插件页保存明显错误的值时能在日志中直接看到。
        settings = Settings.from_mapping(self._config)
        async with self._service_lock:
            self._service = AnyRoadMPService(settings, base_dir=self._data_dir)
            warmup_task = self._service.start_warmup()
        logger.info(
            "AnyRoadMP 已加载（API: %s，缓存 %s 秒，过期无感窗口 %s 秒，启动预热: %s）",
            settings.api_base,
            settings.cache_ttl_seconds,
            settings.cache_stale_seconds,
            "已启动" if warmup_task is not None else "关闭",
        )

    async def terminate(self) -> None:
        """Close the owned HTTP session when AstrBot reloads or stops."""

        async with self._service_lock:
            service = self._service
            self._service = None
        if service is not None:
            await service.close()

    async def _get_service(self) -> AnyRoadMPService:
        if self._service is not None:
            return self._service
        async with self._service_lock:
            if self._service is None:
                settings = Settings.from_mapping(self._config)
                self._service = AnyRoadMPService(settings, base_dir=self._data_dir)
        return self._service

    @staticmethod
    def _binding_key(event: AstrMessageEvent) -> str:
        """Identify a person on one bot account, never a whole group."""

        platform_id = str(event.get_platform_id() or "").strip()
        sender_id = str(event.get_sender_id() or "").strip()
        if platform_id and sender_id:
            return f"{platform_id}:{sender_id}"
        # 某些适配器没有发送者 ID；按会话隔离比让所有人共用一份绑定更稳妥。
        return str(event.unified_msg_origin)

    @filter.command(
        "查询",
        # 所有常用直接命令均为入口；旧版 armp 前缀保留兼容，不出现在帮助中。
        alias=set(DIRECT_COMMAND_NAMES - {"查询"} | INVOCATION_NAMES),
    )
    async def handle_command(self, event: AstrMessageEvent) -> AsyncIterator[Any]:
        """处理直接指令，例如「查询 7021」「查询7021」「排行 周 里程 2」「排行周里程2」。"""

        try:
            service = await self._get_service()
        except ConfigurationError as exc:
            yield event.plain_result(f"⚠️ {exc}")
            return
        except Exception:
            logger.exception("AnyRoadMP 初始化失败，请检查插件配置与依赖版本")
            yield event.plain_result("⚠️ AnyRoadMP 插件初始化失败，请联系机器人管理员查看日志。")
            return

        text = normalize_command_text(event.message_str)
        if text is None:  # 正常不会发生；过滤器已确认是命令入口。
            text = "帮助"
        try:
            reply = await service.handle_message(text, self._binding_key(event))
        except AnyRoadMPError as exc:
            reply = CommandReply(f"⚠️ {exc}")
        except Exception:
            logger.exception("AnyRoadMP 处理指令时发生未预期异常")
            reply = CommandReply("⚠️ 处理指令时发生了意外错误，请稍后再试或联系机器人管理员。")

        if reply.image_png:
            try:
                image_reply = event.chain_result([MessageImage.fromBytes(reply.image_png)])
            except Exception:
                logger.exception("AnyRoadMP 图片回复构造失败，已改用文字发送")
            else:
                yield image_reply
                return
        if reply.text:
            yield event.plain_result(reply.text)

    @filter.regex(COMMAND_ENTRY_PATTERN)
    async def handle_unmentioned_command(self, event: AstrMessageEvent) -> AsyncIterator[Any]:
        """接管无空格紧凑指令，并允许群友省略 ``@`` 和唤醒词。

        AstrBot 的正则过滤器不受唤醒状态限制。本入口只接管原始消息开头
        确为 AnyRoadMP 指令的群消息；其他聊天仍遵循 AstrBot 原有唤醒规则。
        对「已唤醒且也会命中标准命令过滤器」的历史空格写法交给
        :meth:`handle_command`；紧凑写法（如 ``@机器人 位置7021``）不满足
        AstrBot 标准过滤器的空白边界，由本入口独立回复，仍不会重复。
        """

        if event.is_at_or_wake_command:
            raw = event.message_str
            parsed = parse_invocation(raw)
            if is_standard_command_entry(raw) or (parsed is not None and parsed.command == "help"):
                return
        async for reply in self.handle_command(event):
            yield reply


__all__ = ["AnyRoadMPPlugin"]
