"""命令解析、配置校验与发布元数据的一致性测试。"""

from __future__ import annotations

import json
import re
import unittest
from dataclasses import fields
from pathlib import Path

from armp_bot import __version__
from armp_bot.commands import (
    DIRECT_COMMAND_NAMES,
    CommandInput,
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


class ReleaseMetadataTests(unittest.TestCase):
    def test_all_settings_have_dashboard_fields_and_valid_json(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema), {item.name for item in fields(Settings)})
        allowed_types = {"string", "int", "float", "bool"}
        for key, field in schema.items():
            with self.subTest(key=key):
                self.assertIn(field["type"], allowed_types)
                self.assertTrue(field["description"])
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
        self.assertEqual(__version__, "1.3.2")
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
