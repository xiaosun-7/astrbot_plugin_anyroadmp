"""AstrBot 适配层契约测试。

用最小模块替身隔离 AstrBot 应用本体：真实框架通常拉起整个应用和数据库，
不适合在纯单元测试里偶然初始化。这里验证装饰器参数、入口生命周期、事件
中的用户隔离键与异常边界；真实 AnyRoadMP 请求由单独的联网冒烟脚本验证。
"""

from __future__ import annotations

import base64
import importlib
import re
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _install_astrbot_stubs() -> None:
    """只在测试进程且尚未导入真实 astrbot 时安装轻量替身。"""

    if "astrbot" in sys.modules:
        return

    class _Logger:
        def info(self, *args: object, **kwargs: object) -> None:
            pass

        def exception(self, *args: object, **kwargs: object) -> None:
            pass

    class _Filter:
        @staticmethod
        def command(name: str, alias: set[str] | None = None):
            def decorate(function):
                function._test_command = (name, alias)
                return function

            return decorate

        @staticmethod
        def regex(pattern: str):
            def decorate(function):
                function._test_regex = pattern
                return function

            return decorate

    class _Star:
        def __init__(self, context: object) -> None:
            self.context = context

    class _StarTools:
        root: Path | None = None

        @classmethod
        def get_data_dir(cls, plugin_name: str | None = None) -> Path:
            assert cls.root is not None
            return cls.root / (plugin_name or "unknown")

    class _Image:
        """与 AstrBot Image.fromBytes 一致，用 base64:// 承载图片。"""

        def __init__(self, file: str) -> None:
            self.file = file

        @classmethod
        def fromBytes(cls, byte: bytes) -> _Image:
            return cls("base64://" + base64.b64encode(byte).decode("ascii"))

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.AstrBotConfig = dict
    api.logger = _Logger()
    event = types.ModuleType("astrbot.api.event")
    event.AstrMessageEvent = object
    event.filter = _Filter()
    message_components = types.ModuleType("astrbot.api.message_components")
    message_components.Image = _Image
    star = types.ModuleType("astrbot.api.star")
    star.Context = object
    star.Star = _Star
    star.StarTools = _StarTools

    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event,
            "astrbot.api.message_components": message_components,
            "astrbot.api.star": star,
        }
    )


_install_astrbot_stubs()
main = importlib.import_module("astrbot_plugin_anyroadmp.main")


@dataclass
class _FakeEvent:
    message_str: str
    platform_id: str = "qq-official"
    sender_id: str = "user-1001"
    unified_msg_origin: str = "qq_official:FriendMessage:private-1"
    is_at_or_wake_command: bool = False

    def get_platform_id(self) -> str:
        return self.platform_id

    def get_sender_id(self) -> str:
        return self.sender_id

    def plain_result(self, text: str) -> str:
        return text

    def chain_result(self, chain: list[object]) -> list[object]:
        return chain


class _FakeService:
    def __init__(
        self, reply: str = "查询结果", error: BaseException | None = None, image_png: bytes | None = None
    ) -> None:
        self.reply = reply
        self.error = error
        self.image_png = image_png
        self.received: list[tuple[str, str]] = []
        self.closed = False
        self.warmup_started = False

    async def handle_message(self, raw: str, binding_key: str) -> object:
        from astrbot_plugin_anyroadmp.armp_bot.service import CommandReply

        self.received.append((raw, binding_key))
        if self.error is not None:
            raise self.error
        return CommandReply(self.reply, self.image_png)

    async def close(self) -> None:
        self.closed = True

    def start_warmup(self) -> None:
        self.warmup_started = True
        return None


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="anyroadmp-adapter-")
        self.addCleanup(self._tmp.cleanup)
        main.StarTools.root = Path(self._tmp.name)

    async def asyncTearDown(self) -> None:
        main.StarTools.root = None

    @staticmethod
    async def _collect(plugin: main.AnyRoadMPPlugin, event: _FakeEvent) -> list[str]:
        return [message async for message in plugin.handle_command(event)]

    async def test_decorator_registers_every_direct_command_and_legacy_aliases(self) -> None:
        from astrbot_plugin_anyroadmp.armp_bot.commands import DIRECT_COMMAND_NAMES, INVOCATION_NAMES

        name, alias = main.AnyRoadMPPlugin.handle_command._test_command
        self.assertEqual(name, "查询")
        self.assertEqual(alias, set(DIRECT_COMMAND_NAMES - {"查询"} | INVOCATION_NAMES))
        for command in ("查询", "帮助", "绑定", "排行", "车队榜", "公告", "任务", "找司机", "车队"):
            self.assertIn(command, {name} | alias)
        self.assertNotIn("help", alias)
        self.assertNotIn("查询", alias)
        self.assertTrue(callable(main.AnyRoadMPPlugin.handle_command))

    async def test_initialize_creates_only_its_managed_data_directory(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={"startup_warmup": False})
        await plugin.initialize()
        expected = Path(self._tmp.name) / "astrbot_plugin_anyroadmp"
        self.assertEqual(plugin._data_dir, expected)
        self.assertTrue(expected.is_dir())
        await plugin.terminate()

    async def test_handler_passes_direct_command_unchanged_and_keeps_legacy_prefix(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        fake = _FakeService(reply="司机档案：正常")
        plugin._service = fake
        replies = await self._collect(plugin, _FakeEvent("查询 8393"))
        legacy_replies = await self._collect(plugin, _FakeEvent("/armp 查询 8393"))
        compact_replies = await self._collect(plugin, _FakeEvent("查询8393"))
        prefixed_compact_replies = await self._collect(plugin, _FakeEvent("/armp位置#8393"))
        self.assertEqual(replies, ["司机档案：正常"])
        self.assertEqual(legacy_replies, ["司机档案：正常"])
        self.assertEqual(compact_replies, ["司机档案：正常"])
        self.assertEqual(prefixed_compact_replies, ["司机档案：正常"])
        self.assertEqual(
            fake.received,
            [
                ("查询 8393", "qq-official:user-1001"),
                ("查询 8393", "qq-official:user-1001"),
                ("查询8393", "qq-official:user-1001"),
                ("位置#8393", "qq-official:user-1001"),
            ],
        )

    async def test_bare_help_and_legacy_alias_open_help_instead_of_empty_reply(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        fake = _FakeService(reply="功能菜单")
        plugin._service = fake
        for text in ("帮助", "armp", "/ar", "／AnyRoadMP"):
            with self.subTest(text=text):
                replies = await self._collect(plugin, _FakeEvent(text))
                self.assertEqual(replies, ["功能菜单"])
        self.assertEqual([raw for raw, _ in fake.received], ["帮助"] * 4)

    async def test_group_regex_entry_matches_commands_only_and_skips_duplicate_when_woken(self) -> None:
        pattern = main.AnyRoadMPPlugin.handle_unmentioned_command._test_regex
        regex = re.compile(pattern)
        for text in (
            "查询",
            "查询 7021",
            "查 7021",
            "绑定 7021",
            "帮助",
            "QUERY 7021",
            "／AnyRoadMP",
            "/armp 查询 7021",
            "查询7021",
            "位置7021",
            "绑定#7021",
            "排行周里程2",
            "排行周2",
            "车队榜月积分1",
            "救援榜周2",
            "活动event-2026",
            "公告my-post",
            "任务asia-prod-1",
            "车队CITG",
            "找司机张三",
            "/armp查询7021",
        ):
            with self.subTest(matched=text):
                self.assertIsNotNone(regex.search(text.strip()))
        for text in (
            "",
            "今天天气不错",
            "我想查询 7021",
            "查询一下7021",
            "公告栏",
            "help",
            "x 查询 7021",
            "排行周飞1",
            "帮助我",
            "位置abc",
        ):
            with self.subTest(unmatched=text):
                self.assertIsNone(regex.search(text.strip()))

        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        fake = _FakeService(reply="功能菜单")
        plugin._service = fake
        unmentioned = [message async for message in plugin.handle_unmentioned_command(_FakeEvent("帮助"))]
        already_woken = [
            message
            async for message in plugin.handle_unmentioned_command(_FakeEvent("帮助", is_at_or_wake_command=True))
        ]
        self.assertEqual(unmentioned, ["功能菜单"])
        self.assertEqual(already_woken, [])
        self.assertEqual(fake.received, [("帮助", "qq-official:user-1001")])

    async def test_compact_commands_are_handled_without_wake_and_woke_forms_stay_deduplicated(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        fake = _FakeService(reply="已处理")
        plugin._service = fake

        for text in ("位置7021", "查询8393", "排行周里程2", "车队CITG"):
            with self.subTest(unwoken_compact=text):
                replies = [message async for message in plugin.handle_unmentioned_command(_FakeEvent(text))]
                self.assertEqual(replies, ["已处理"])
            with self.subTest(woken_compact=text):
                replies = [
                    message
                    async for message in plugin.handle_unmentioned_command(_FakeEvent(text, is_at_or_wake_command=True))
                ]
                self.assertEqual(replies, ["已处理"])

        # 旧空格写法已有标准处理器，即使 @ 了机器人也不能再回复一次。
        for text in ("查询 8393", "排行 周 里程 2", "帮助"):
            with self.subTest(woken_standard=text):
                replies = [
                    message
                    async for message in plugin.handle_unmentioned_command(_FakeEvent(text, is_at_or_wake_command=True))
                ]
                self.assertEqual(replies, [])
        self.assertEqual(len(fake.received), 8)

    async def test_binding_key_isolates_users_and_bots_but_survives_group_change(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        group_a = _FakeEvent("", unified_msg_origin="qq_official:GroupMessage:100")
        group_b = _FakeEvent("", unified_msg_origin="qq_official:GroupMessage:200")
        another_user = _FakeEvent("", sender_id="user-2002")
        another_bot = _FakeEvent("", platform_id="telegram-main")
        key = plugin._binding_key(group_a)
        self.assertEqual(key, plugin._binding_key(group_b))
        self.assertNotEqual(key, plugin._binding_key(another_user))
        self.assertNotEqual(key, plugin._binding_key(another_bot))

        no_sender_id = _FakeEvent("", sender_id="")
        self.assertEqual(plugin._binding_key(no_sender_id), no_sender_id.unified_msg_origin)

    async def test_service_is_created_shared_warm_and_closed_on_terminate(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        created: list[tuple[object, object]] = []

        def factory(settings, *, base_dir=None):
            created.append((settings, base_dir))
            return _FakeService(reply="已连接")

        with patch.object(main, "AnyRoadMPService", side_effect=factory):
            await plugin.initialize()
            first = await self._collect(plugin, _FakeEvent("版本"))
            second = await self._collect(plugin, _FakeEvent("帮助"))
        self.assertEqual(first, ["已连接"])
        self.assertEqual(second, ["已连接"])
        self.assertEqual(len(created), 1)
        settings, base_dir = created[0]
        self.assertEqual(settings.api_base, "https://anyroadmp.com")
        self.assertEqual(base_dir, Path(self._tmp.name) / "astrbot_plugin_anyroadmp")
        service = plugin._service
        self.assertTrue(service.warmup_started)
        await plugin.terminate()
        self.assertTrue(service.closed)
        self.assertIsNone(plugin._service)

    async def test_bad_config_returns_readable_warning_not_traceback(self) -> None:
        plugin = main.AnyRoadMPPlugin(context=object(), config={"api_base": "ftp://broken"})
        plugin._data_dir = Path(self._tmp.name)
        replies = await self._collect(plugin, _FakeEvent("帮助"))
        self.assertEqual(len(replies), 1)
        self.assertTrue(replies[0].startswith("⚠️"))
        self.assertIn("api_base", replies[0])
        self.assertIsNone(plugin._service)

    async def test_domain_errors_reach_user_without_swallowing_generic_errors(self) -> None:
        from astrbot_plugin_anyroadmp.armp_bot.errors import UpstreamError

        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        plugin._service = _FakeService(error=UpstreamError("上游暂时繁忙"))
        replies = await self._collect(plugin, _FakeEvent("查询 8393"))
        self.assertEqual(replies, ["⚠️ 上游暂时繁忙"])

        plugin._service = _FakeService(error=RuntimeError("private-token-should-not-leak"))
        with patch.object(main.logger, "exception") as log_exception:
            replies = await self._collect(plugin, _FakeEvent("查询 8393"))
        log_exception.assert_called_once()
        self.assertEqual(len(replies), 1)
        self.assertNotIn("private-token", replies[0])
        self.assertIn("意外错误", replies[0])

    async def test_png_reply_is_sent_as_a_real_base64_chain_component(self) -> None:
        png = b"\x89PNG\r\n\x1a\nfake-card-for-adapter-contract"
        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        plugin._service = _FakeService(reply="图片的文字备份", image_png=png)
        replies = await self._collect(plugin, _FakeEvent("路况"))
        self.assertEqual(len(replies), 1)
        self.assertIsInstance(replies[0], list)
        self.assertEqual(len(replies[0]), 1)
        component = replies[0][0]
        self.assertTrue(component.file.startswith("base64://"))
        self.assertEqual(base64.b64decode(component.file.removeprefix("base64://")), png)

    async def test_chain_result_failure_degrades_to_plain_text_without_losing_reply(self) -> None:
        class _BrokenChainEvent(_FakeEvent):
            def chain_result(self, chain: list[object]) -> list[object]:
                raise RuntimeError("adapter cannot build chain")

        plugin = main.AnyRoadMPPlugin(context=object(), config={})
        plugin._service = _FakeService(reply="文字仍然可用", image_png=b"\x89PNG\r\n\x1a\n")
        with patch.object(main.logger, "exception") as log_exception:
            replies = await self._collect(plugin, _BrokenChainEvent("路况"))
        self.assertEqual(replies, ["文字仍然可用"])
        log_exception.assert_called_once()


if __name__ == "__main__":
    unittest.main()
