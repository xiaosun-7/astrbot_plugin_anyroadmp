"""许可证与使用授权回归：确保非商业限制、官方授权要求及 README 居中声明不被误改。"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from armp_bot import __version__, formatters


class LicensingTests(unittest.TestCase):
    root = Path(__file__).resolve().parent.parent

    def test_noncommercial_license_is_complete_and_keeps_required_notice(self) -> None:
        license_text = (self.root / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("Required Notice: Copyright (c) 2026 小孙"))
        for phrase in (
            "# PolyForm Noncommercial License 1.0.0",
            "https://polyformproject.org/licenses/noncommercial/1.0.0",
            "## Noncommercial Purposes",
            "## No Other Rights",
            "## Definitions",
        ):
            self.assertIn(phrase, license_text)

    def test_authorization_covers_commercial_official_and_interpretation(self) -> None:
        notice = (self.root / "AUTHORIZATION.md").read_text(encoding="utf-8")
        for phrase in (
            "不得将本项目用于任何商业目的",
            "必须事先取得作者的书面授权",
            "将本机器人（包括其修改版、衍生版、重新打包版或主要功能）用于面向玩家提供服务",
            "授权范围及使用规则的最终解释权归作者所有",
            "v1.6.7 及更早版本",
            "不因本声明而追溯撤销",
        ):
            self.assertIn(phrase, notice)

    def test_readme_is_centered_with_noncommercial_license_and_rights_summary(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        for phrase in (
            '<p align="center">',
            "license-Non--Commercial_1.0.0",
            "🚫 禁止商用 · 商用须事先取得作者书面授权",
            "AnyRoadMP 官方或其授权方将本机器人用于面向玩家提供服务，须事先取得作者授权",
            "授权范围与使用规则的解释权归作者所有",
            "AUTHORIZATION.md",
        ):
            self.assertIn(phrase, readme)
        self.assertNotIn("license-MIT", readme)
        self.assertNotIn("许可证是 MIT", readme)
        self.assertNotIn("默认回复带有 AnyRoadMP 官方品牌标识", readme)

    def test_readme_uses_reviewed_feature_banner(self) -> None:
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn(
            '<source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-query-driver-id-7px.png">',
            readme,
        )
        self.assertIn(
            '<img src="docs/assets/banner-query-driver-id-7px.png" alt="AnyRoadMP 驾驶助手 · AstrBot 插件：官方字标、欧洲实时路况地图、司机定位与本周里程榜，并展示服务器状态、司机档案、榜单中心、活动公告、赏金任务、主播与机构、游戏时间，以及可选开放 API 的更多搜索。">',
            readme,
        )
        self.assertNotIn("docs/assets/banner.svg", readme)
        banner_png = (self.root / "docs" / "assets" / "banner-query-driver-id-7px.png").read_bytes()
        self.assertEqual(len(banner_png), 1_138_502)
        self.assertEqual(
            hashlib.sha256(banner_png).hexdigest(), "607835ce1da6aab823927c0c36be02d7bad893513c6a79c59c86c8ae08053b07"
        )
        banner_svg = (self.root / "docs" / "assets" / "banner.svg").read_text(encoding="utf-8")
        self.assertIn("AnyRoadMP 驾驶助手 · AstrBot 插件", banner_svg)
        self.assertNotIn("PUBLIC DATA  /  OPTIONAL OPEN API", banner_svg)

    def test_config_descriptions_explain_what_each_option_changes(self) -> None:
        schema = json.loads((self.root / "_conf_schema.json").read_text(encoding="utf-8"))
        for key, command in (
            ("display_servers", "服务器"),
            ("display_traffic", "路况"),
            ("display_location", "位置"),
        ):
            description = schema[key]["description"]
            self.assertTrue(description.startswith(f"{command}："))
            self.assertNotIn("只管", description)
            self.assertNotIn("独立生效", description)
            self.assertIn("图片", description)
            self.assertIn("文字", description)
        self.assertEqual(
            schema["traffic_all_labels"]["description"],
            "关闭只标有车城市，开启再补全386城",
        )
        self.assertIn("需开放接口", schema["display_location"]["description"])

    def test_version_output_states_current_license_boundary(self) -> None:
        version = formatters.format_version()
        self.assertIn(f"v{__version__}", version)
        self.assertIn("禁止商用", version)
        self.assertIn("AnyRoadMP 官方面向玩家服务须经作者授权", version)
        self.assertNotIn("MIT License", version)


if __name__ == "__main__":
    unittest.main()
