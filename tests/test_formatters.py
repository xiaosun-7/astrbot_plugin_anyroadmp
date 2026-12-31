"""聊天文字排版回归测试：移动端菜单、简洁卡片、无分隔横杠与来源署名。"""

from __future__ import annotations

import unicodedata
import unittest
from pathlib import Path

from armp_bot import __version__, format_help, format_version, formatters
from armp_bot.errors import OpenApiNotConfigured


class FormatterTests(unittest.TestCase):
    def test_driver_profile_is_compact_and_complete(self) -> None:
        output = formatters.format_profile(
            {"number": 7021, "name": "小孙", "since": "2026-10-31"},
            {
                "total": {
                    "km": 0,
                    "verifiedKm": 0,
                    "delivered": 0,
                    "verified": 0,
                    "hours": 0,
                    "points": 0,
                    "avgDamage": 0,
                },
                "week": {"km": 0, "delivered": 0, "hours": 0},
            },
            {"licence": {"statusLabel": "正常", "points": 12, "maxPoints": 12}},
            {"status": "clean", "windowDays": 30},
        )
        self.assertEqual(
            output,
            "\n".join(
                [
                    "🚛 AnyRoadMP 驾驶档案",
                    "司机　小孙（#7021）",
                    "信誉　🟢 良好（近 30 天无公开违规）",
                    "驾照　正常 · 12 / 12 分",
                    "加入　2026-10-31",
                    "",
                    "📊 生涯累计",
                    "  里程　0.0 km｜认证 0.0 km",
                    "  交付　0 趟｜认证 0 趟",
                    "  时长　0.0 小时｜积分 0",
                    "  货损　平均 0.00%",
                    "",
                    "📈 本周",
                    "  0.0 km｜0 趟｜0.0 小时",
                ]
            ),
        )

    def test_help_ends_without_version_while_version_command_still_reports_it(self) -> None:
        help_text = format_help()
        version_text = format_version()
        for output in (help_text, version_text):
            self.assertNotIn("━━", output)
            self.assertNotIn("数据来自", output)
        self.assertIn("查询 [司机号]", help_text)
        self.assertNotIn("/armp", help_text)
        self.assertNotIn(__version__, help_text)
        self.assertNotIn("版本", help_text)
        self.assertTrue(help_text.endswith("（需管理员配置API）"))
        self.assertIn(f"v{__version__}", version_text)

    def test_help_is_a_compact_single_column_mobile_layout(self) -> None:
        help_text = format_help()
        self.assertEqual(
            help_text,
            "\n".join(
                [
                    "🚛 AnyRoadMP 驾驶助手",
                    "查司机、路况、榜单和动态",
                    "直接发送，空格可省略",
                    "",
                    "👤 我的资料",
                    "查询 [司机号] · 看档案与信誉",
                    "绑定 <司机号> · 绑定当前账号",
                    "我的绑定 · 查看当前绑定",
                    "解绑 · 解除当前绑定",
                    "",
                    "🏆 排行榜",
                    "排行 [周期] [指标] [页码]",
                    "车队榜 [周期] [指标] [页码]",
                    "救援榜 [周期] [页码]",
                    "周期：周 / 月 / 总",
                    "指标：里程 / 趟数 / 积分",
                    "",
                    "🌐 在线状态",
                    "服务器 · 状态与在线人数",
                    "路况 · 实时热门城市",
                    "时间 · 当前游戏时间",
                    "",
                    "📣 社区与任务",
                    "活动 [序号/ID] · 查看详情",
                    "公告 [序号/slug] · 查看正文",
                    "任务 [服务器ID] · 赏金任务",
                    "主播 · 推荐主播列表",
                    "机构 · 官方机构与招募",
                    "",
                    "🔎 官方开放接口",
                    "位置 [司机号] · 官方实时位置",
                    "找司机 <关键词> · 按昵称搜",
                    "找车队 <关键词> · 按名称搜",
                    "车队 <标签> · 查看车队详情",
                    "（需管理员配置API）",
                ]
            ),
        )

    def test_help_lines_fit_a_narrow_phone_chat_window(self) -> None:
        """按保守字宽估算：每行不超过 32 个半角列，不依赖空格对齐。"""

        for number, line in enumerate(format_help().splitlines(), start=1):
            if not line:
                continue
            with self.subTest(line=number, text=line):
                width = 0
                for char in line:
                    if char == "\ufe0f" or char == "\u200d" or unicodedata.combining(char):
                        continue
                    # 歧义宽度字符按全角计，给 QQ / Android 字体留出余量。
                    width += 2 if unicodedata.east_asian_width(char) in "WFA" else 1
                self.assertLessEqual(width, 32)
                self.assertEqual(line, line.strip())
                self.assertNotIn("  ", line)
                self.assertNotIn("\t", line)
                self.assertNotIn("\u3000", line)

    def test_all_user_facing_formatter_text_has_no_separator_or_credit(self) -> None:
        source = Path(formatters.__file__).read_text(encoding="utf-8")
        for unwanted in ("━━", "数据来自", "来源：AnyRoadMP", "主播列表与链接来自 AnyRoadMP"):
            with self.subTest(unwanted=unwanted):
                self.assertNotIn(unwanted, source)

    def test_unconfigured_open_api_error_lists_location_and_search(self) -> None:
        text = OpenApiNotConfigured().user_message
        self.assertIn("位置", text)
        self.assertIn("官方开放接口", text)
        self.assertIn("还没开启", text)
        self.assertNotIn("更多搜索", text)

    def test_official_live_normalizes_status_and_never_guesses_position(self) -> None:
        online = formatters.normalize_official_live(
            {
                "data": {
                    "player": {"is_online": True},
                    "position": {"x": "120.5", "z": -340.25, "heading": 180},
                    "server_name": "asia-prod-1",
                    "city": {"name": "柏林"},
                    "updated_at": 1_798_510_760,
                }
            },
            driver_id=7021,
        )
        self.assertIs(online["online"], True)
        self.assertEqual(online["driver_id"], 7021)
        self.assertEqual(online["x"], 120.5)
        self.assertEqual(online["z"], -340.25)
        self.assertAlmostEqual(online["heading"], 3.14159265, places=6)
        self.assertEqual(online["server"], "asia-prod-1")
        self.assertEqual(online["city"], "柏林")
        self.assertEqual(online["ts"], 1_798_510_760_000)

        offline = formatters.normalize_official_live({"live": {"online": False, "position": {"x": 1, "z": 2}}})
        self.assertIs(offline["online"], False)
        unknown = formatters.normalize_official_live({"ok": True, "requestId": "abc"})
        self.assertIsNone(unknown["online"])
        self.assertIsNone(unknown["x"])

    def test_location_text_distinguishes_online_position_status_only_and_offline(self) -> None:
        cities = [
            {"name": "测试城", "x": 120, "z": -30},
            {"name": "近郊城", "x": 120000, "z": -30},
            {"name": "模组城", "x": 121, "z": -31, "map": "mod-map"},
            {"id": "anyroadmp", "name": "AnyRoadMP HQ", "x": 121, "z": -31},
        ]
        located = formatters.format_location(
            {"online": True, "server": "asia-prod-1", "x": 120.4, "z": -29.6, "heading": 1.25, "ts": 1_798_510_760_000},
            name="小孙",
            cities={"cities": cities},
        )
        self.assertIn("小孙 在线位置", located)
        self.assertIn("位置　测试城附近", located)
        self.assertIn("距市中心　不足 1 km（直线）", located)
        self.assertIn("附近城市", located)
        self.assertIn("近郊城", located)
        for excluded in ("X 坐标", "Z 坐标", "朝向", "模组城", "AnyRoadMP HQ", "━━", "数据来自"):
            self.assertNotIn(excluded, located)

        # 司机在法兰克福北面约 10 km；附近排序与相对方位来自目录坐标的球面几何。
        cities = [
            {"name": "美因河畔法兰克福", "x": -6112.3, "z": 2633.6},
            {"name": "曼海姆", "x": -7751.2, "z": 6075.1},
            {"name": "卡塞尔", "x": -3031.3, "z": -3898.7},
            {"name": "斯图加特", "x": -4957.8, "z": 10047},
        ]
        near_frankfurt = formatters.format_location({"online": True, "x": -6141, "z": 2116}, name="小孙", cities=cities)
        self.assertIn("位置　美因河畔法兰克福附近", near_frankfurt)
        self.assertIn("相对位置　司机位于该市北侧", near_frankfurt)
        self.assertIn("距市中心　约 10 km（直线）", near_frankfurt)
        self.assertIn("曼海姆", near_frankfurt)
        self.assertLess(near_frankfurt.index("曼海姆"), near_frankfurt.index("卡塞尔"))

        no_catalog = formatters.format_location({"online": True, "x": 120, "z": -30}, name="小孙")
        self.assertIn("位置　附近城市暂不可用", no_catalog)
        status_only = formatters.format_location({"online": True, "server": "eu-1"}, name="小孙")
        self.assertIn("当前在线", status_only)
        self.assertIn("未返回坐标", status_only)
        offline = formatters.format_location({"online": False, "server": "eu-1"}, name="小孙")
        self.assertIn("当前离线", offline)
        self.assertNotIn("不在当前公开节点", offline)
        unknown = formatters.format_location({"unexpected": []}, name="小孙")
        self.assertIn("缺少可识别的在线状态字段", unknown)


if __name__ == "__main__":
    unittest.main()
