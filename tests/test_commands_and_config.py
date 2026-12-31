"""命令解析、配置校验与发布元数据的一致性测试。"""

from __future__ import annotations

import json
import re
import unittest
from dataclasses import fields
from pathlib import Path

from armp_bot import __version__
from armp_bot.commands import (
    ALIASES,
    COMMAND_ENTRY_PATTERN,
    DIRECT_COMMAND_NAMES,
    CommandInput,
    is_standard_command_entry,
    normalize_command_text,
    parse_command,
    parse_invocation,
    strip_invocation,
)
from armp_bot.config import Settings
from armp_bot.errors import ConfigurationError

ROOT = Path(__file__).resolve().parents[1]


class InvocationTests(unittest.TestCase):
    def test_direct_commands_need_no_plugin_prefix(self) -> None:
        self.assertEqual(parse_invocation("查询 8393"), CommandInput("profile", ("8393",)))
        self.assertEqual(parse_invocation("绑定 8393"), CommandInput("bind", ("8393",)))
        self.assertEqual(parse_invocation("排行 周 里程 2"), CommandInput("ranking", ("周", "里程", "2")))
        self.assertEqual(parse_invocation("／车队榜 月 积分 1"), CommandInput("vtc_ranking", ("月", "积分", "1")))
        self.assertEqual(parse_invocation("QUERY 8393"), CommandInput("profile", ("8393",)))

    def test_direct_keys_and_legacy_invocation_are_consistent(self) -> None:
        self.assertEqual(
            set(parse_command(name).command for name in DIRECT_COMMAND_NAMES),
            {
                "help",
                "version",
                "bind",
                "unbind",
                "whoami",
                "profile",
                "location",
                "ranking",
                "vtc_ranking",
                "rescue",
                "servers",
                "traffic",
                "clock",
                "events",
                "posts",
                "tasks",
                "streams",
                "roles",
                "find_driver",
                "find_vtc",
                "vtc_tag",
            },
        )
        self.assertIn("查询", DIRECT_COMMAND_NAMES)
        self.assertNotIn("help", DIRECT_COMMAND_NAMES)
        self.assertNotIn("armp", DIRECT_COMMAND_NAMES)

    def test_legacy_prefixed_entry_still_works(self) -> None:
        self.assertEqual(parse_invocation("/armp 查询 8393"), CommandInput("profile", ("8393",)))
        self.assertEqual(parse_invocation("／AR 排行 周 里程 2"), CommandInput("ranking", ("周", "里程", "2")))
        for raw in ("armp", "/armp", "AR", " /anyroadmp "):
            with self.subTest(raw=raw):
                self.assertEqual(parse_invocation(raw), CommandInput("help", ()))

    def test_direct_text_is_passed_through_but_legacy_prefix_is_stripped(self) -> None:
        self.assertEqual(normalize_command_text("查询 8393"), "查询 8393")
        self.assertEqual(normalize_command_text("/armp 查询 8393"), "查询 8393")
        self.assertEqual(normalize_command_text("armp"), "帮助")
        self.assertIsNone(normalize_command_text(None))

    def test_ordinary_chat_and_unknown_subcommand_are_not_rewritten(self) -> None:
        self.assertIsNone(strip_invocation("你好 armp"))
        self.assertIsNone(strip_invocation("armpfoo 查询"))
        self.assertIsNone(strip_invocation(""))
        self.assertIsNone(strip_invocation("你好"))
        tail = strip_invocation("/armp 神秘指令 参数")
        self.assertEqual(tail, "神秘指令 参数")
        self.assertIsNone(parse_command(tail))

    def test_legacy_core_parser_still_accepts_bare_subcommand(self) -> None:
        self.assertEqual(parse_command("/车队榜 月 积分 1"), CommandInput("vtc_ranking", ("月", "积分", "1")))
        self.assertEqual(parse_command("关于"), CommandInput("version", ()))

    def test_all_direct_commands_work_without_any_spaces(self) -> None:
        examples = {
            "帮助": CommandInput("help", ()),
            "版本": CommandInput("version", ()),
            "绑定信息": CommandInput("whoami", ()),
            "我的绑定": CommandInput("whoami", ()),
            "绑定7021": CommandInput("bind", ("7021",)),
            "绑定#7021": CommandInput("bind", ("#7021",)),
            "解绑": CommandInput("unbind", ()),
            "查询7021": CommandInput("profile", ("7021",)),
            "查7021": CommandInput("profile", ("7021",)),
            "位置7021": CommandInput("location", ("7021",)),
            "在哪里#7021": CommandInput("location", ("#7021",)),
            "排行周里程1": CommandInput("ranking", ("周", "里程", "1")),
            "排行榜月积分2": CommandInput("ranking", ("月", "积分", "2")),
            "rankweekkm2": CommandInput("ranking", ("week", "km", "2")),
            "车队榜周里程1": CommandInput("vtc_ranking", ("周", "里程", "1")),
            "车队排行榜月积分2": CommandInput("vtc_ranking", ("月", "积分", "2")),
            "vtcrankmonthpoints3": CommandInput("vtc_ranking", ("month", "points", "3")),
            "救援榜周2": CommandInput("rescue", ("周", "2")),
            "救援排行月3": CommandInput("rescue", ("月", "3")),
            "rescuemonth2": CommandInput("rescue", ("month", "2")),
            "服务器状态": CommandInput("servers", ()),
            "在线分布": CommandInput("traffic", ()),
            "游戏时间": CommandInput("clock", ()),
            "活动12": CommandInput("events", ("12",)),
            "活动event-2026": CommandInput("events", ("event-2026",)),
            "公告2": CommandInput("posts", ("2",)),
            "公告my-post": CommandInput("posts", ("my-post",)),
            "任务asia-prod-1": CommandInput("tasks", ("asia-prod-1",)),
            "主播列表": CommandInput("streams", ()),
            "官方机构": CommandInput("roles", ()),
            "找司机张三": CommandInput("find_driver", ("张三",)),
            "find张三": CommandInput("find_driver", ("张三",)),
            "找车队远航物流": CommandInput("find_vtc", ("远航物流",)),
            "车队搜索远航": CommandInput("find_vtc", ("远航",)),
            "车队CITG": CommandInput("vtc_tag", ("CITG",)),
            "查车队#CITG": CommandInput("vtc_tag", ("#CITG",)),
            "车队#CITG": CommandInput("vtc_tag", ("#CITG",)),
            "vtcCITG": CommandInput("vtc_tag", ("CITG",)),
        }
        entry_pattern = re.compile(COMMAND_ENTRY_PATTERN)
        for raw, expected in examples.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_command(raw), expected)
                self.assertEqual(parse_invocation(raw), expected)
                self.assertIsNotNone(entry_pattern.search(raw))

    def test_every_registered_alias_supports_its_compact_argument_form(self) -> None:
        suffix_by_command = {
            "bind": (("7021", ("7021",)), ("#7021", ("#7021",))),
            "profile": (("7021", ("7021",)),),
            "location": (("7021", ("7021",)), ("#7021", ("#7021",))),
            "ranking": (("周里程1", ("周", "里程", "1")),),
            "vtc_ranking": (("月积分2", ("月", "积分", "2")),),
            "rescue": (("周2", ("周", "2")),),
            "events": (("12", ("12",)), ("event-2026", ("event-2026",))),
            "posts": (("2", ("2",)), ("my-post", ("my-post",))),
            "tasks": (("asia-prod-1", ("asia-prod-1",)),),
            "find_driver": (("张三", ("张三",)),),
            "find_vtc": (("远航物流", ("远航物流",)),),
            "vtc_tag": (("CITG", ("CITG",)), ("#CITG", ("#CITG",))),
        }
        for alias, command in ALIASES.items():
            for suffix, args in suffix_by_command.get(command, (("", ()),)):
                raw = alias.upper() + suffix
                expected = CommandInput(command, args)
                with self.subTest(alias=alias, raw=raw):
                    self.assertEqual(parse_command(raw), expected)

    def test_compact_ranking_and_rescue_accept_reordered_or_omitted_parts(self) -> None:
        for raw, expected in {
            "排行周": ("周",),
            "排行2": ("2",),
            "排行周2": ("周", "2"),
            "排行里程月2": ("里程", "月", "2"),
            "排行week2": ("week", "2"),
            "排行w2": ("w", "2"),
            "排行totalpoints10": ("total", "points", "10"),
            "车队榜2": ("2",),
            "车队榜本月趟数3": ("本月", "趟数", "3"),
            "救援榜2": ("2",),
            "救援榜周2": ("周", "2"),
            "rescueM2": ("M", "2"),
        }.items():
            with self.subTest(raw=raw):
                parsed = parse_command(raw)
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed.args, expected)
                self.assertRegex(raw, COMMAND_ENTRY_PATTERN)

    def test_almost_matching_compact_chat_is_not_treated_as_a_command(self) -> None:
        for raw in (
            "查询一下7021",
            "位置abc",
            "绑定abc",
            "排行周飞1",
            "排行飞1",
            "排行周里程1啊",
            "救援榜飞2",
            "公告栏",
            "服务器状态异常",
            "时间怎么算",
            "帮助我",
            "车队是什么",
            "任务是什么",
            "我要查询7021",
            "armp查询7021",
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_invocation(raw))
                self.assertIsNone(parse_command(raw))

        # 排行/救援用完整后缀校验；其余带自由文本或宽边界的入口只在
        # service 拿到参数后判定合法性，不能被正则过滤器抢答“帮助我”。
        for raw in (
            "排行周飞1",
            "排行飞1",
            "排行周里程1啊",
            "救援榜飞2",
            "帮助我",
            "查询7021abc",
            "绑定7021手机号",
            "公告a",
            "活动abc",
            "任务!",
            "车队CITG啊",
        ):
            with self.subTest(no_false_wake=raw):
                self.assertIsNone(re.search(COMMAND_ENTRY_PATTERN, raw))

    def test_slash_prefixed_compact_forms_and_standard_filter_boundary(self) -> None:
        for raw, expected in {
            "/armp查询7021": CommandInput("profile", ("7021",)),
            "/armp位置#7021": CommandInput("location", ("#7021",)),
            "／AR排行周里程2": CommandInput("ranking", ("周", "里程", "2")),
            "/anyroadmp车队榜月积分1": CommandInput("vtc_ranking", ("月", "积分", "1")),
            "/armp 排行 周 里程 2": CommandInput("ranking", ("周", "里程", "2")),
            "armp": CommandInput("help", ()),
        }.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_invocation(raw), expected)
                self.assertIsNotNone(re.search(COMMAND_ENTRY_PATTERN, raw))

        # AstrBot 标准过滤器区分大小写且只认空白边界；带 @ 的紧凑写法
        # 必须由正则入口处理，标准写法仍只走原有入口，防止重复回复。
        for standard in ("查询 7021", "排行 周 里程 2", "服务器状态", "armp"):
            with self.subTest(standard=standard):
                self.assertTrue(is_standard_command_entry(standard))
        for compact in (
            "查询7021",
            "位置7021",
            "QUERY 7021",
            "@机器人 位置7021",
            "/armp查询7021",
            "哎呀 查询7021",
        ):
            with self.subTest(compact=compact):
                self.assertFalse(is_standard_command_entry(compact))


class SettingsTests(unittest.TestCase):
    def test_defaults_are_usable_without_any_dashboard_configuration(self) -> None:
        settings = Settings.from_mapping(None)
        self.assertEqual(settings.api_base, "https://anyroadmp.com")
        self.assertFalse(settings.open_api_enabled)
        self.assertEqual(settings.armp_key_id, "")

    def test_manual_string_booleans_are_not_treated_as_truthy_words(self) -> None:
        for raw in ("false", "0", "off", "NO", ""):
            with self.subTest(raw=raw):
                settings = Settings.from_mapping({"use_system_proxy": raw, "open_api_enabled": "false"})
                self.assertFalse(settings.use_system_proxy)
                self.assertFalse(settings.open_api_enabled)
        settings = Settings.from_mapping({"use_system_proxy": "on", "open_api_enabled": "yes"})
        self.assertTrue(settings.use_system_proxy)
        self.assertTrue(settings.open_api_enabled)

    def test_invalid_base_url_is_rejected_early(self) -> None:
        for value in ("ftp://example.test", "anyroadmp.com", "https://example.test/?a=1"):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError):
                    Settings.from_mapping({"api_base": value})

    def test_numeric_settings_are_clamped_to_supported_ranges(self) -> None:
        settings = Settings.from_mapping(
            {
                "api_timeout_seconds": 999,
                "cache_ttl_seconds": -4,
                "leaderboard_page_size": 2,
                "event_limit": 99,
                "task_limit": "invalid",
            }
        )
        self.assertEqual(settings.api_timeout_seconds, 30.0)
        self.assertEqual(settings.cache_ttl_seconds, 0)
        self.assertEqual(settings.leaderboard_page_size, 3)
        self.assertEqual(settings.event_limit, 10)
        self.assertEqual(settings.task_limit, 5)

    def test_relative_key_path_resolves_under_plugin_data_directory(self) -> None:
        base = Path("/plugin-data")
        settings = Settings.from_mapping({"armp_private_key_path": "secrets/open_api.pem"})
        self.assertEqual(settings.resolve_private_key_path(base), base / "secrets/open_api.pem")
        absolute = Path("/keys/private.pem")
        settings = Settings.from_mapping({"armp_private_key_path": str(absolute)})
        self.assertEqual(settings.resolve_private_key_path(base), absolute)
        self.assertIsNone(Settings.from_mapping({}).resolve_private_key_path(base))

    def test_display_modes_default_to_images_and_can_be_switched_independently(self) -> None:
        defaults = Settings.from_mapping(None)
        self.assertEqual(
            (defaults.display_servers, defaults.display_traffic, defaults.display_location),
            ("image", "image", "image"),
        )
        for raw in ("图片展示", "图片", "image", "IMAGE", "card", True, "yes", "unknown"):
            with self.subTest(image=raw):
                self.assertEqual(Settings.from_mapping({"display_servers": raw}).display_servers, "image")
        for raw in ("文字展示", "纯文字", "文字", "text", "TEXT", False, 0, "off"):
            with self.subTest(text=raw):
                self.assertEqual(Settings.from_mapping({"display_servers": raw}).display_servers, "text")
        mixed = Settings.from_mapping(
            {"display_servers": "文字展示", "display_traffic": "图片展示", "display_location": "text"}
        )
        self.assertEqual(
            (mixed.display_servers, mixed.display_traffic, mixed.display_location),
            ("text", "image", "text"),
        )
        self.assertFalse(defaults.traffic_all_labels)
        for raw in ("on", "yes", 1, True):
            self.assertTrue(Settings.from_mapping({"traffic_all_labels": raw}).traffic_all_labels)
        for raw in ("off", "no", 0, False):
            self.assertFalse(Settings.from_mapping({"traffic_all_labels": raw}).traffic_all_labels)


class ReleaseMetadataTests(unittest.TestCase):
    def test_all_settings_have_dashboard_fields_and_valid_json(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema), {item.name for item in fields(Settings)})
        allowed_types = {"string", "int", "float", "bool"}
        for key, field in schema.items():
            with self.subTest(key=key):
                self.assertIn(field["type"], allowed_types)
                self.assertTrue(field["description"])
                self.assertNotIn("。", field["description"])
                self.assertIn("default", field)

    def test_dashboard_help_text_is_short_and_private_key_has_no_extra_hint(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        for key, field in schema.items():
            with self.subTest(key=key):
                self.assertLessEqual(len(field["description"]), 36)
                self.assertNotIn("hint", field)
        private_key_path = schema["armp_private_key_path"]
        self.assertIn("私钥文件路径", private_key_path["description"])

    def test_all_three_display_fields_are_explicit_choices(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        for key in ("display_servers", "display_traffic", "display_location"):
            with self.subTest(key=key):
                self.assertEqual(schema[key]["type"], "string")
                self.assertEqual(schema[key]["options"], ["图片展示", "文字展示"])
                self.assertEqual(schema[key]["default"], "图片展示")

    def test_package_and_astrbot_metadata_versions_match(self) -> None:
        metadata = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        matched = re.search(r"^version:\s*([^\s#]+)\s*$", metadata, re.MULTILINE)
        self.assertIsNotNone(matched)
        self.assertEqual(__version__, "1.6.14")
        self.assertEqual(matched.group(1).strip("'\""), __version__)
        self.assertIn("name: astrbot_plugin_anyroadmp", metadata)
        self.assertIn("astrbot_version:", metadata)

    def test_public_package_api_is_importable(self) -> None:
        import armp_bot

        for name in armp_bot.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(armp_bot, name))


if __name__ == "__main__":
    unittest.main()
