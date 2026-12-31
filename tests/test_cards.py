"""图片卡片验收：真实 Pillow 绘制、尺寸、空数据与文字降级。"""

from __future__ import annotations

import hashlib
import io
import json
import math
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from armp_bot import AnyRoadMPService, Settings, cards

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
TIMESTAMP_MS = 1798510760950

SERVERS = {
    "ts": TIMESTAMP_MS,
    "total": 78,
    "servers": [
        {
            "id": "asia-prod-1",
            "name": "亚洲模拟 AS1",
            "region": "ASIA",
            "recommended": True,
            "online": True,
            "drivers": 78,
        },
        {
            "id": "europe-prod-2",
            "name": "欧洲模拟 EU2",
            "region": "EUROPE",
            "recommended": False,
            "online": False,
            "drivers": 0,
        },
    ],
}

CITIES = [
    {"name": "柏林", "x": 10343.0, "z": -9903.6},
    {"name": "慕尼黑", "x": 3179.1, "z": 14133.0},
    {"name": "苏黎世", "x": -8473.8, "z": 17968.5},
    {"name": "米兰", "x": -6616.3, "z": 28982.8},
]

LIVE = {
    "ts": TIMESTAMP_MS,
    "server": "asia-prod-1",
    "trucks": [
        [10086, 10300, -10000, 1.57],
        [10087, 10350, -10100, 0.25],
        [10088, 10400, -9950, -0.8],
        [10089, 10250, -9850, 2.9],
        [10090, 3100, 14080, 1.1],
        [10091, 3150, 14180, 1.2],
        [10092, -8450, 17920, 3.1],
    ],
    "weather": None,
    "clock": {"hour": 10, "minute": 19},
}

LOCATION_API_SETTINGS = {
    "open_api_enabled": True,
    "armp_key_id": "ak_offline_test",
    "armp_private_key_path": "test-only-ed25519.pem",
}
LOCATED_LIVE = {
    "data": {
        "id": 10086,
        "online": True,
        "server": "asia-prod-1",
        "position": {"x": 10300, "z": -10000, "heading": 1.57},
        "updatedAt": TIMESTAMP_MS,
    }
}
ONLINE_WITHOUT_COORDINATES = {
    "data": {"id": 10087, "online": True, "server": "europe-prod-2", "updatedAt": TIMESTAMP_MS}
}
OFFLINE_LIVE = {"data": {"id": 30001, "online": False, "server": "asia-prod-1", "updatedAt": TIMESTAMP_MS}}

EUROPE_CITIES = [
    {"id": "far-east", "name": "远东海滨", "x": 123000, "z": -23400},  # 映射到参考图 x≈2563，落在底图右边界之外
    {"id": "helsinki", "name": "赫尔辛基", "x": 44357.5, "z": -55531.1},
    {"id": "paris", "name": "巴黎", "x": -30494.9, "z": 6998.4},
    {"id": "anyroadmp", "name": "AnyRoadMP HQ", "x": -4833.1, "z": 5602.5},  # 真实目录中的非城市总部条目
]

EUROPE_LIVE = {
    "ts": TIMESTAMP_MS,
    "server": "europe-prod-2",
    "trucks": [
        [20001, 44357.5, -55531.1, 0.5],
        [20002, 44320.0, -55500.0, 1.2],
        [20003, -4833.1, 5602.5, 0.0],
        [20004, -30494.9, 6998.4, 0.0],
        [20005, 123000, -23400, 0.0],
        ["bad", "x", "z"],
    ],
    "weather": None,
    "clock": {"hour": 10, "minute": 19},
}


def _png_size(png: bytes) -> tuple[int, int]:
    assert png.startswith(PNG_MAGIC)
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        return image.size


class CardRenderingTests(unittest.TestCase):
    def test_servers_card_draws_one_node_and_caps_long_lists_at_ten(self) -> None:
        single = cards.render_servers_card({"total": 78, "servers": SERVERS["servers"][:1]})
        self.assertEqual(_png_size(single), (1080, 914))

        many = dict(SERVERS, servers=[dict(SERVERS["servers"][0], id=f"node-{i}", name=f"节点 {i}") for i in range(12)])
        packed = cards.render_servers_card(many)
        # 十行 + 两行间距 + “另有 2 个节点”提示 + 底边距。
        self.assertEqual(_png_size(packed), (1080, 712 + 10 * 132 + 9 * 18 + 48 + 70))

    def test_servers_card_rejects_empty_payload_and_tolerates_bad_fields(self) -> None:
        with self.assertRaises(cards.CardRenderError):
            cards.render_servers_card({"servers": []})
        weird = {"servers": [None, {"id": None, "name": "\n", "online": True, "drivers": "七十八"}]}
        self.assertEqual(_png_size(cards.render_servers_card(weird))[0], 1080)

    def test_traffic_counts_rank_nearest_cities_and_ignore_broken_rows(self) -> None:
        broken = dict(LIVE, trucks=LIVE["trucks"] + [None, ["bad"], ["skip", "x", "z"]])
        usable, counts = cards._traffic_counts(broken, CITIES)
        self.assertEqual(len(usable), len(CITIES))
        rows = [(usable[index]["name"], count) for index, count in sorted(counts.items())]
        self.assertEqual(rows, [("柏林", 4), ("慕尼黑", 2), ("苏黎世", 1)])

    def test_traffic_card_is_a_full_height_dashboard_and_rejects_empty_data(self) -> None:
        png = cards.render_traffic_card(LIVE, CITIES, now_ms=TIMESTAMP_MS + 8000)
        # 固定 1080 × 2547：标题 + 936 × 1093 全欧路网 + 六行榜单 + 采样时间 + 口径提示。
        self.assertEqual(_png_size(png), (1080, cards._TRAFFIC_CARD_HEIGHT))
        self.assertEqual(cards._TRAFFIC_CARD_HEIGHT, 2547)
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(dict(LIVE, trucks=[]), CITIES)
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(LIVE, [{"name": "坐标缺失"}])

    def test_clean_map_labels_only_online_cities_and_full_layer_is_opt_in(self) -> None:
        hotspots = cards._traffic_hotspots(LIVE, CITIES)
        names = {city["name"] for city in CITIES}
        for all_labels, expected in (
            (False, {"柏林", "慕尼黑", "苏黎世"}),
            (True, names),
        ):
            drawn: list[str] = []
            original = ImageDraw.ImageDraw.text

            def record(
                self: ImageDraw.ImageDraw,
                xy: object,
                text: object,
                *args: object,
                _drawn: list[str] = drawn,
                _original: object = original,
                _names: set[str] = names,
                **kwargs: object,
            ) -> object:
                if str(text) in _names:
                    _drawn.append(str(text))
                return _original(self, xy, str(text), *args, **kwargs)

            image = Image.new("RGB", (1080, cards._TRAFFIC_CARD_HEIGHT))
            with self.subTest(all_labels=all_labels), patch.object(ImageDraw.ImageDraw, "text", record):
                cards._draw_europe_hotspots(image, ImageDraw.Draw(image), hotspots, 7, all_labels=all_labels)
            self.assertEqual(set(drawn), expected)
            self.assertEqual(_png_size(cards.render_traffic_card(LIVE, CITIES, all_labels=all_labels)), (1080, 2547))

    def test_hotspot_pills_stay_in_map_avoid_one_another_and_clear_markers(self) -> None:
        image = Image.new("RGB", (1080, cards._TRAFFIC_CARD_HEIGHT))
        draw = ImageDraw.Draw(image)
        names = ("柏林", "慕尼黑", "苏黎世", "米兰", "罗马")
        markers = []
        for index, name in enumerate(names):
            color, radius, _halo = cards._hotspot_style(12 - index * 2, 12)
            markers.append((name, 12 - index * 2, 220.0 + index * 135, 650.0 + index * 160, color, radius))
        pills = cards._place_hotspot_pills(markers, draw, cards._font(23))
        self.assertEqual(len(pills), len(markers))
        for _name, _count, x, y, _color, radius, left, top, right, bottom in pills:
            self.assertGreaterEqual(left, cards._MAP_RENDER_LEFT + 12)
            self.assertLessEqual(right, cards._MAP_RENDER_RIGHT - 12)
            self.assertGreaterEqual(top, cards._MAP_RENDER_TOP + 12)
            self.assertLessEqual(bottom, cards._MAP_RENDER_BOTTOM - 12)
            self.assertFalse(
                cards._overlaps(
                    (left, top, right, bottom),
                    (round(x - radius - 6), round(y - radius - 6), round(x + radius + 6), round(y + radius + 6)),
                    1,
                )
            )
        boxes = [pill[6:10] for pill in pills]
        for index, box in enumerate(boxes):
            for other in boxes[index + 1 :]:
                self.assertFalse(cards._overlaps(box, other, 4))

    def test_hotspot_pills_center_vehicle_counts_in_dedicated_badges(self) -> None:
        image = Image.new("RGB", (1080, cards._TRAFFIC_CARD_HEIGHT))
        draw = ImageDraw.Draw(image)
        font = cards._font(23)
        x, y = 367.0, 1350.0
        markers = [("维戈", 90, x, y, cards._JAM, 16)]
        pill = cards._place_hotspot_pills(markers, draw, font)[0]
        left, top, right, bottom = pill[6:10]
        name_width = cards._ink_text_width(draw, "维戈", font)
        count_width = cards._ink_text_width(draw, "90 辆", font)
        badge_width = count_width + cards._HOTSPOT_COUNT_PAD_X * 2
        # 名称左侧留 15 px，名称墨迹与徽标间隔 10 px，徽标右侧留 10 px。
        measured_width = (
            cards._HOTSPOT_PILL_PAD_LEFT
            + name_width
            + cards._HOTSPOT_PILL_GAP
            + badge_width
            + cards._HOTSPOT_PILL_PAD_RIGHT
        )
        self.assertEqual(right - left, measured_width)
        # 胶囊跟随当前字体的实际墨迹宽度，不绑定 Windows 字体的 157 px。
        # 仍需保持紧凑：Linux Noto CJK 的同文案实测约 155 px，允许少量字形差异。
        self.assertGreaterEqual(right - left, 145)
        self.assertLessEqual(right - left, 170)
        badge_right = right - cards._HOTSPOT_PILL_PAD_RIGHT
        badge_left = badge_right - badge_width
        badge_center_x = (badge_left + badge_right) / 2
        expected_badge_box = (badge_left, top + 5, badge_right, bottom - 5)

        measured: dict[str, tuple[int, int, int, int]] = {}
        centers: dict[str, float] = {}
        rounded_boxes: list[tuple[int, int, int, int]] = []
        badge_styles: list[tuple[object, object]] = []
        text_colors: dict[str, object] = {}
        original = cards._draw_centered_text
        original_rounded = ImageDraw.ImageDraw.rounded_rectangle

        def capture(
            target: ImageDraw.ImageDraw,
            center_x: float,
            center_y: float,
            text: str,
            *args: object,
            **kwargs: object,
        ) -> tuple[int, int, int, int]:
            box = original(target, center_x, center_y, text, *args, **kwargs)  # type: ignore[arg-type]
            expected_center = left + cards._HOTSPOT_PILL_PAD_LEFT if text == "维戈" else badge_center_x
            if text in {"维戈", "90 辆"} and center_x == expected_center:
                measured[text] = box
                centers[text] = center_x
                if len(args) >= 2:
                    text_colors[text] = args[1]
            return box

        def capture_rounded(
            target: ImageDraw.ImageDraw,
            xy: object,
            *args: object,
            **kwargs: object,
        ) -> object:
            rounded_boxes.append(tuple(round(float(value)) for value in xy))  # type: ignore[union-attr, arg-type]
            if tuple(round(float(value)) for value in xy) == expected_badge_box:  # type: ignore[union-attr, arg-type]
                badge_styles.append((kwargs.get("fill"), kwargs.get("outline")))
            return original_rounded(target, xy, *args, **kwargs)  # type: ignore[arg-type]

        with (
            patch.object(cards, "_draw_centered_text", side_effect=capture),
            patch.object(ImageDraw.ImageDraw, "rounded_rectangle", capture_rounded),
        ):
            cards._draw_europe_hotspots(image, draw, [("维戈", 90, x, y)], 90)
        self.assertEqual(set(measured), {"维戈", "90 辆"})
        self.assertIn(expected_badge_box, rounded_boxes)
        # 数量徽标使用分类实色底和深色字，缩到手机宽度时仍是独立、清楚的圆角块。
        self.assertEqual(badge_styles, [(cards._JAM, cards._mix(cards._JAM, cards._TEXT, 0.28))])
        self.assertEqual(text_colors["90 辆"], cards._mix(cards._BG_TOP, cards._JAM, 0.06))
        name_box, count_box = measured["维戈"], measured["90 辆"]
        self.assertAlmostEqual(centers["维戈"], left + cards._HOTSPOT_PILL_PAD_LEFT)
        self.assertAlmostEqual(centers["90 辆"], badge_center_x)
        self.assertLessEqual(abs(name_box[0] - (left + cards._HOTSPOT_PILL_PAD_LEFT)), 1)
        self.assertLessEqual(abs((count_box[0] + count_box[2]) / 2 - badge_center_x), 0.6)
        left_margin, right_margin = count_box[0] - badge_left, badge_right - count_box[2]
        self.assertLessEqual(abs(left_margin - right_margin), 1)
        self.assertGreaterEqual(min(left_margin, right_margin), cards._HOTSPOT_COUNT_PAD_X - 1)
        self.assertLessEqual(abs((badge_left - name_box[2]) - cards._HOTSPOT_PILL_GAP), 1)
        for box in (name_box, count_box):
            self.assertLessEqual(abs((box[1] + box[3]) / 2 - (top + bottom) / 2), 1.0)

    def test_full_city_name_layer_is_complete_inside_map_and_conflict_free(self) -> None:
        layout = cards._city_label_layout()
        self.assertEqual(len(layout), 386)
        layout_path = Path(__file__).resolve().parents[1] / "armp_bot" / "assets" / "city-label-layout.json"
        payload = json.loads(layout_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["font_px"], cards._CITY_LABEL_FONT_PX)
        self.assertEqual(payload["line_height"], cards._CITY_LABEL_LINE_HEIGHT)
        boxes = list(layout.values())
        for left, top, right, bottom in boxes:
            self.assertGreaterEqual(left, cards._MAP_RENDER_LEFT + 10)
            self.assertGreaterEqual(top, cards._MAP_RENDER_TOP + 10)
            self.assertLessEqual(right, cards._MAP_RENDER_RIGHT - 10)
            self.assertLessEqual(bottom, cards._MAP_RENDER_BOTTOM - 10)
        for index, box in enumerate(boxes):
            for other in boxes[index + 1 :]:
                self.assertFalse(cards._overlaps(box, other))

    def test_traffic_card_shows_in_range_cities_and_never_counts_headquarters(self) -> None:
        hotspots = cards._traffic_hotspots(EUROPE_LIVE, EUROPE_CITIES)
        self.assertEqual([(name, count) for name, count, _, _ in hotspots], [("赫尔辛基", 2), ("巴黎", 2)])
        self.assertNotIn("AnyRoadMP HQ", [name for name, *_ in hotspots])
        # 城市与从 AnyRoadMP 官方取得的 Web Mercator 矢量路网对齐，而不是旧截图仿射坐标。
        self.assertAlmostEqual(hotspots[0][2], 851.74, delta=0.05)
        self.assertAlmostEqual(hotspots[0][3], 913.48, delta=0.05)
        self.assertNotIn("远东海滨", [name for name, *_ in hotspots])
        with self.assertRaises(cards.CardRenderError):
            cards._traffic_hotspots(dict(EUROPE_LIVE, trucks=[]), EUROPE_CITIES)
        self.assertEqual(_png_size(cards.render_traffic_card(EUROPE_LIVE, EUROPE_CITIES)), (1080, 2547))

    def test_standard_map_excludes_mod_map_cities_when_assigning_trucks(self) -> None:
        cities = [
            {"id": "helsinki", "name": "赫尔辛基", "x": 44357.5, "z": -55531.1},
            {
                "id": "helsinki-utopia",
                "name": "乌托邦赫尔辛基",
                "x": -520000,
                "z": -800000,
                "map": "armp_european_grand_utopia",
            },
            {"id": "paris", "name": "巴黎", "x": -30494.9, "z": 6998.4},
            {"id": "port-meli", "name": "梅利港", "x": -560000, "z": -860000, "map": "armp_european_grand_utopia"},
        ]
        live = {"trucks": [[1, 44357.5, -55531.1], [2, -30494.9, 6998.4]]}
        usable, counts = cards._traffic_counts(live, cities)
        self.assertEqual([city["id"] for city in usable], ["helsinki", "paris"])
        self.assertEqual(list(counts.values()), [1, 1])
        hotspots = cards._traffic_hotspots(live, cities)
        self.assertEqual([(name, count) for name, count, _, _ in hotspots], [("赫尔辛基", 1), ("巴黎", 1)])
        self.assertNotIn("乌托邦赫尔辛基", [name for name, *_ in hotspots])
        # 即便是零车辆城市也保留在标注层，不能只画有人城市。
        idle = [*list(cities), {"id": "berlin", "name": "柏林", "x": 10343.0, "z": -9903.6}]
        idle_hotspots = cards._traffic_hotspots(live, idle)
        self.assertEqual(
            [(name, count) for name, count, _, _ in idle_hotspots], [("赫尔辛基", 1), ("巴黎", 1), ("柏林", 0)]
        )

    def test_traffic_card_draws_hud_markers_rankings_time_and_notice(self) -> None:
        labels: list[tuple[str, object]] = []
        ellipses = 0
        original_text = ImageDraw.ImageDraw.text
        original_ellipse = ImageDraw.ImageDraw.ellipse

        def record_text(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            labels.append((str(args[1]), kwargs))
            return original_text(self, *args, **kwargs)  # type: ignore[arg-type]

        def record_ellipse(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            nonlocal ellipses
            ellipses += 1
            return original_ellipse(self, *args, **kwargs)  # type: ignore[arg-type]

        with (
            patch.object(ImageDraw.ImageDraw, "text", new=record_text),
            patch.object(ImageDraw.ImageDraw, "ellipse", new=record_ellipse),
        ):
            cards.render_traffic_card(LIVE, CITIES, now_ms=TIMESTAMP_MS + 8000, all_labels=True)
        rendered = [text for text, _ in labels]
        self.assertIn("路况简报", rendered)
        self.assertIn("在线车辆", rendered)
        self.assertIn("热门城市排行", rendered)
        self.assertIn("按最近城市估算", rendered)
        self.assertIn("柏林", rendered)
        self.assertIn("米兰", rendered)  # 开启完整标注后，当前无人城市仍显示小字。
        self.assertIn("4 辆", rendered)
        self.assertIn("采样于 2026-12-29 10:19:20 · 约 8 秒前", rendered)
        self.assertIn("这是玩家位置分布，不代表道路拥堵或事故情况。", rendered)
        # 在线光晕、热度圆点、图例、排行徽章与采样指示都属于恢复后的完整视觉。
        self.assertGreaterEqual(ellipses, len(LIVE["trucks"]) + 8)

    def test_notice_footer_centers_real_ink_horizontally_and_vertically(self) -> None:
        captured: dict[str, object] = {}
        original = cards._draw_notice_footer

        def capture(
            draw: ImageDraw.ImageDraw,
            panel_box: tuple[int, int, int, int],
            text: str,
            font: object,
            **kwargs: object,
        ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
            result = original(draw, panel_box, text, font, **kwargs)  # type: ignore[arg-type]
            captured.update(panel_box=panel_box, bar_box=result[0], text_box=result[1], text=text)
            return result

        with patch.object(cards, "_draw_notice_footer", side_effect=capture):
            png = cards.render_traffic_card(LIVE, CITIES, now_ms=TIMESTAMP_MS + 8000)
        panel_box = captured["panel_box"]
        bar_box = captured["bar_box"]
        text_box = captured["text_box"]
        assert isinstance(panel_box, tuple)
        assert isinstance(bar_box, tuple)
        assert isinstance(text_box, tuple)
        self.assertEqual(captured["text"], "这是玩家位置分布，不代表道路拥堵或事故情况。")

        # 整组以「竖条最左像素 .. 文字墨迹最右像素」为左右边界；坐标均为闭区间。
        group_left = min(bar_box[0], text_box[0])
        group_top = min(bar_box[1], text_box[1])
        group_right = max(bar_box[2], text_box[2])
        group_bottom = max(bar_box[3], text_box[3])
        panel_center_x = (panel_box[0] + panel_box[2]) / 2
        panel_center_y = (panel_box[1] + panel_box[3]) / 2
        self.assertLessEqual(abs((group_left + group_right) / 2 - panel_center_x), 0.5)
        self.assertLessEqual(abs((group_top + group_bottom) / 2 - panel_center_y), 0.5)
        # 竖条本身也在整组和底栏的垂直中线上，不再比文字低半截。
        self.assertLessEqual(abs((bar_box[1] + bar_box[3]) / 2 - (text_box[1] + text_box[3]) / 2), 0.5)
        self.assertEqual(text_box[0] - bar_box[2] - 1, 19)
        # 文字作为一个整体略靠右，为左侧图标留位；加上竖条、间距后整组回到中线。
        self.assertLessEqual(abs((text_box[0] + text_box[2]) / 2 - panel_center_x - 13.0), 0.5)

        image = Image.open(io.BytesIO(png)).convert("RGB")
        footer = image.crop((panel_box[0], panel_box[1], panel_box[2] + 1, panel_box[3] + 1))
        # 用真实输出反查位置：纯色竖条最亮像素的外框必须与布局结果逐像素一致。
        accent_points = [
            (x + panel_box[0], y + panel_box[1])
            for y in range(footer.height)
            for x in range(footer.width)
            if footer.getpixel((x, y)) == cards._BRAND_DEEP
        ]
        self.assertTrue(accent_points)
        actual_bar = (
            min(x for x, _ in accent_points),
            min(y for _, y in accent_points),
            max(x for x, _ in accent_points),
            max(y for _, y in accent_points),
        )
        self.assertEqual(actual_bar, bar_box)
        self.assertEqual((actual_bar[2] - actual_bar[0] + 1, actual_bar[3] - actual_bar[1] + 1), (7, 19))
        # 字形实心像素在掩码边界内，不会越出计算的居中范围。边缘抗锯齿会随
        # FreeType 版本与字体变化；CI 的 Noto CJK 在右缘可让出 2 个实心像素，
        # 因此允许边界内 2 px 的渲染差异，同时仍以布局边界约束居中结果。
        notice_fill = cards._mix(cards._MUTED, cards._TEXT, 0.28)
        solid_points = [
            (x + panel_box[0], y + panel_box[1])
            for y in range(footer.height)
            for x in range(footer.width)
            if footer.getpixel((x, y)) == notice_fill
            and text_box[0] - 1 <= x + panel_box[0] <= text_box[2] + 1
            and text_box[1] - 1 <= y + panel_box[1] <= text_box[3] + 1
        ]
        self.assertTrue(solid_points)
        actual_text = (
            min(x for x, _ in solid_points),
            min(y for _, y in solid_points),
            max(x for x, _ in solid_points),
            max(y for _, y in solid_points),
        )
        self.assertGreaterEqual(actual_text[0], text_box[0])
        self.assertLessEqual(actual_text[0] - text_box[0], 2)
        self.assertGreaterEqual(actual_text[1], text_box[1])
        self.assertLessEqual(actual_text[1] - text_box[1], 2)
        self.assertLessEqual(actual_text[2], text_box[2])
        self.assertGreaterEqual(text_box[2] - actual_text[2], 0)
        self.assertLessEqual(text_box[2] - actual_text[2], 2)
        self.assertLessEqual(actual_text[3], text_box[3])
        self.assertGreaterEqual(text_box[3] - actual_text[3], 0)
        self.assertLessEqual(text_box[3] - actual_text[3], 2)

    def test_official_projections_cover_known_cities_and_reject_bad_coordinates(self) -> None:
        self.assertEqual(cards._game_to_geo(16660, 4150), (14.999999999999998, 49.99999999999999))
        samples = {
            "Selfoss": (-70767.24, -96442.47, -20.8487, 63.7879),
            "AnyRoadMP HQ": (-4833.1, 5602.5, 9.08703, 49.58797),
            "Paris": (-30494.9, 6998.4, 2.19939, 48.75791),
            "Helsinki": (44357.5, -55531.1, 24.84719, 60.19018),
        }
        for name, (x, z, expected_lon, expected_lat) in samples.items():
            with self.subTest(name=name):
                position = cards._game_to_geo(x, z)
                self.assertIsNotNone(position)
                assert position is not None
                self.assertAlmostEqual(position[0], expected_lon, places=4)
                self.assertAlmostEqual(position[1], expected_lat, places=4)
        self.assertIsNone(cards._game_to_geo(0, 1e308))

    def test_map_pixels_follow_geographic_projection_and_mercator_latitude(self) -> None:
        # 底图统一采用经纬度 Web Mercator：先由游戏坐标取得经纬度，再投影到卡面中央的 925×1027 显示矩形。
        # 原始 984×1093 素材保持不变，以免重采样悄悄改变校准基准。
        samples = {
            "赫尔辛基": (44357.5, -55531.1, 851.7383, 913.4849),
            "巴黎": (-30494.9, 6998.4, 516.5510, 1206.7427),
            "AnyRoadMP HQ": (-4833.1, 5602.5, 618.4881, 1187.9732),
            "伦敦（英国扇区修正）": (-39546.54, -11564.13, 476.5468, 1145.2419),
            "柏林": (10343.0, -9903.6, 678.6379, 1120.1713),
        }
        for name, (x, z, expected_x, expected_y) in samples.items():
            with self.subTest(name=name):
                position = cards._map_xy(x, z)
                self.assertIsNotNone(position)
                assert position is not None
                self.assertAlmostEqual(position[0], expected_x, delta=0.01)
                self.assertAlmostEqual(position[1], expected_y, delta=0.01)
        self.assertIsNone(cards._map_xy(float("nan"), 0.0))
        self.assertIsNone(cards._map_xy(0.0, float("inf")))

    def test_map_hotspots_are_confined_to_the_rounded_basemap(self) -> None:
        cities = [
            {"id": "isafjordur", "name": "伊萨菲厄泽", "x": -71094.0073768312, "z": -112565.7603121598},
            {"name": "赫尔辛基", "x": 44357.5, "z": -55531.1},
            {"name": "远东海滨", "x": 123000.0, "z": -23400.0},
            {"name": "极北小站", "x": 15000.0, "z": 900000.0},
        ]
        live = {
            "server": "test",
            "trucks": [
                [1, 44357.5, -55531.1],
                [2, 123000, -23400],
                [3, 15000, 900000],
                [4, -71094.0073768312, -112565.7603121598],
            ],
        }
        hotspots = cards._traffic_hotspots(live, cities)
        # 伊萨菲厄泽位于冰岛、赫尔辛基位于芬兰，新版全欧图两者都在范围内。
        self.assertEqual([(name, count) for name, count, _, _ in hotspots], [("伊萨菲厄泽", 1), ("赫尔辛基", 1)])
        self.assertNotIn("远东海滨", [name for name, *_ in hotspots])
        self.assertNotIn("极北小站", [name for name, *_ in hotspots])
        for _, _, x, y in hotspots:
            self.assertGreater(x, cards._MAP_RENDER_LEFT)
            self.assertLess(x, cards._MAP_RENDER_RIGHT)
            self.assertGreater(y, cards._MAP_RENDER_TOP)
            self.assertLess(y, cards._MAP_RENDER_BOTTOM)

    def test_cards_use_clean_gradient_and_bundled_europe_map(self) -> None:
        image, _ = cards._new_card(420)
        # 旧版在顶部叠加两枚大圆弧和半透明水印；现在同一行的左右像素只随纵向渐变。
        self.assertEqual(image.getpixel((0, 0)), image.getpixel((cards.WIDTH - 1, 0)))
        self.assertEqual(image.getpixel((0, 419)), image.getpixel((cards.WIDTH - 1, 419)))
        self.assertNotEqual(image.getpixel((0, 0)), image.getpixel((0, 419)))
        basemap = cards._europe_map_asset()
        self.assertEqual(basemap.mode, "RGBA")
        self.assertEqual(basemap.size, (984, 1093))
        self.assertEqual(basemap.getpixel((0, 0))[3], 0)
        # 底图是圆角深蓝面板与单色暖金路网：主次道路仅以线宽区分，不再分亮金与暗棕。
        self.assertEqual(basemap.getpixel((490, 700))[:3], (12, 19, 29))
        self.assertEqual(basemap.getpixel((799, 428)), (253, 213, 105, 255))
        self.assertEqual(basemap.getpixel((840, 29)), (253, 213, 105, 255))
        self.assertEqual(basemap.getpixel((940, 469)), (253, 213, 105, 255))
        # 旧底图在这里分别是亮金高速和暗棕普通道路；现在所有道路实心像素同色。
        # 半透明抗锯齿边只能是从深蓝底 (12, 19, 29) 到同一暖金的线性混色；
        # 不能再出现另一套暗棕描边。逐像素检查，避免只盯三个抽样点而漏掉双色残留。
        palette_errors = []
        pixels = basemap.load()
        for y in range(basemap.height):
            for x in range(basemap.width):
                r, g, b, alpha = pixels[x, y]
                if alpha == 255 and r - b >= 24:
                    gold_coverage = (r - 12) / 241
                    if abs(g - (19 + 194 * gold_coverage)) > 1 or abs(b - (29 + 76 * gold_coverage)) > 1:
                        palette_errors.append((x, y, r, g, b))
        self.assertEqual(palette_errors, [])

    def test_map_is_inset_inside_its_panel_with_real_road_clearance(self) -> None:
        # 原始素材不重采样、不改尺寸；卡面只在中央绘制 94% 的副本，投影同步缩放。
        native = cards._europe_map_asset()
        displayed = cards._europe_map_for_card()
        self.assertEqual(native.size, (984, 1093))
        self.assertEqual(displayed.size, (cards._MAP_RENDER_WIDTH, cards._MAP_RENDER_HEIGHT))
        self.assertEqual(displayed.size, (925, 1027))
        self.assertEqual(
            (
                cards._MAP_RENDER_LEFT,
                cards._MAP_RENDER_TOP,
                cards._MAP_RENDER_RIGHT,
                cards._MAP_RENDER_BOTTOM,
            ),
            (77, 469, 1002, 1496),
        )
        # 相对 984×1093 的外层面板，左、右各缩 29 / 30 px，上、下各缩 33 px。
        self.assertEqual(cards._MAP_RENDER_LEFT - cards._MAP_LEFT, 29)
        self.assertEqual(cards._MAP_RIGHT - cards._MAP_RENDER_RIGHT, 30)
        self.assertEqual(cards._MAP_RENDER_TOP - cards._MAP_TOP, 33)
        self.assertEqual(cards._MAP_BOTTOM - cards._MAP_RENDER_BOTTOM, 33)

        # 逐像素取暖色道路的实际边界：相对腰圆形面板四条边，最近处仍留有明显深蓝边距。
        warm_x: list[int] = []
        warm_y: list[int] = []
        pixels = displayed.load()
        for py in range(displayed.height):
            for px in range(displayed.width):
                red, _green, blue, alpha = pixels[px, py]
                if alpha and red - blue >= 24 and red > 50:
                    warm_x.append(px)
                    warm_y.append(py)
        road_left = cards._MAP_RENDER_LEFT + min(warm_x)
        road_top = cards._MAP_RENDER_TOP + min(warm_y)
        road_right = cards._MAP_RENDER_LEFT + max(warm_x)
        road_bottom = cards._MAP_RENDER_TOP + max(warm_y)
        # 官网瓦片最东的道路超过旧底图 32°E 的裁切线；按 0.94 倍绘制后仍越过旧 880 宽右界。
        self.assertGreaterEqual(max(warm_x), 899)
        for clearance in (
            road_left - cards._MAP_LEFT,
            cards._MAP_RIGHT - road_right,
            road_top - cards._MAP_TOP,
            cards._MAP_BOTTOM - road_bottom,
        ):
            self.assertGreaterEqual(clearance, 28)

    def test_header_uses_upright_wordmark_and_status_only(self) -> None:
        image, draw = cards._new_card(220)
        calls: list[str] = []
        original = cards.ImageDraw.ImageDraw.text

        def record_text(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            calls.append(str(args[1]))
            return original(self, *args, **kwargs)  # type: ignore[arg-type]

        with (
            patch.object(cards.ImageDraw.ImageDraw, "text", new=record_text),
            patch.object(cards, "_brand_asset", wraps=cards._brand_asset) as brand_asset,
        ):
            cards._draw_header(image, draw, "状态在线", cards._OK)
        brand_asset.assert_called_once_with("armp-horizontal-upright.png", 82)
        self.assertEqual(calls, ["状态在线"])
        self.assertNotIn("驾驶助手", calls)
        # 真资源回归：保留原箭头图标的 RGBA 像素，仅将文字重排成直立字形。
        assets = Path(cards.__file__).with_name("assets")
        current = (assets / "armp-horizontal-upright.png").read_bytes()
        self.assertEqual(
            hashlib.sha256(current).hexdigest(),
            "253316f21959e8811f4fee8018aa2476f2eafbc30c4fa32258d25a7e23869031",
        )
        with (
            Image.open(assets / "armp-horizontal-upright.png") as upright,
            Image.open(assets / "armp-horizontal.png") as official,
        ):
            self.assertEqual(upright.convert("RGBA").size, (1148, 166))
            self.assertEqual(
                upright.convert("RGBA").crop((0, 0, 207, upright.height)).tobytes(),
                official.convert("RGBA").crop((0, 0, 207, official.height)).tobytes(),
            )

    def test_capsule_labels_use_actual_glyph_center(self) -> None:
        cases = (("状态在线", 26, True), ("推荐", 23, True), ("在线车辆", 24, False), ("密集", 22, False))
        for text, size, bold in cases:
            with self.subTest(text=text):
                image = Image.new("RGB", (260, 120), (0, 0, 0))
                draw = cards.ImageDraw.Draw(image)
                box = cards._draw_centered_text(draw, 130.25, 60.5, text, cards._font(size, bold), (255, 255, 255))
                rendered = image.getbbox()
                self.assertIsNotNone(rendered)
                for actual, reported in zip(rendered, box, strict=True):
                    self.assertLessEqual(abs(actual - reported), 1)
                # Pillow 取整与光栅抗锯齿可能让可见边缘相差 1 像素；四边都不超过 1 像素即为实际居中。
                for bounds in (box, rendered):
                    self.assertLessEqual(abs((bounds[0] + bounds[2]) / 2 - 130.25), 1.0)
                    self.assertLessEqual(abs((bounds[1] + bounds[3]) / 2 - 60.5), 1.0)

    def test_ink_centered_footer_uses_visible_glyphs_not_advance_width(self) -> None:
        text = "官方开放 API · 地图位置与城市均为坐标估算。"
        image = Image.new("RGB", (1080, 120), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        target_x, target_y = 540.0, 60.0
        reported = cards._draw_ink_centered_text(draw, target_x, target_y, text, cards._font(28), (255, 255, 255))
        rendered = image.getbbox()
        self.assertIsNotNone(rendered)
        for actual, expected in zip(rendered, reported, strict=True):
            self.assertLessEqual(abs(actual - expected), 1)
        # 真实可见墨迹的中心必须落在底栏中线，不能像 advance width 那样整体偏左。
        # Image.getbbox 的右、下边界是开区间；首尾可见像素的中心用 right-1 计算。
        self.assertLessEqual(abs((rendered[0] + rendered[2] - 1) / 2 - target_x), 1.0)
        self.assertLessEqual(abs((rendered[1] + rendered[3] - 1) / 2 - target_y), 1.0)

    def test_identity_status_and_online_dot_share_one_visual_centerline(self) -> None:
        image = Image.new("RGB", (1080, 700), cards._PANEL)
        draw = ImageDraw.Draw(image)
        cards._identity_panel(draw, 3566420259, "小孙", online=True, driver_number=7021)
        pixels = image.load()
        dot = []
        label = []
        status_fill = cards._mix(cards._MINT, cards._TEXT, 0.25)
        for y in range(380, 530):
            for x in range(700, 1000):
                color = pixels[x, y]
                if color == cards._MINT:
                    dot.append((x, y))
                elif color == status_fill:
                    label.append((x, y))
        self.assertTrue(dot)
        self.assertTrue(label)
        dot_y = (min(y for _, y in dot) + max(y for _, y in dot)) / 2
        label_y = (min(y for _, y in label) + max(y for _, y in label)) / 2
        self.assertLessEqual(abs(dot_y - label_y), 0.5)
        self.assertGreater(min(x for x, _ in dot), 700)
        # 微软雅黑与 Noto CJK 的墨迹宽度、抗锯齿边缘不同，不能锁死某一套字体的像素坐标。
        # 按同一字体的真实掩码计算目标右边界与圆点锚点，再核对输出像素落在该几何内。
        mask_left, mask_top, mask_right, mask_bottom = cards._font(29).getmask("当前在线", mode="L").getbbox()
        ink_width, ink_height = mask_right - mask_left, mask_bottom - mask_top
        target_x, center_y = cards.WIDTH - cards.MARGIN - 38, 443
        ink_left = math.floor(target_x - ink_width + 0.5)
        ink_top = math.floor(center_y - (ink_height - 1) / 2 + 0.5)
        expected_label = (ink_left, ink_top, ink_left + ink_width - 1, ink_top + ink_height - 1)
        actual_label = (
            min(x for x, _ in label),
            min(y for _, y in label),
            max(x for x, _ in label),
            max(y for _, y in label),
        )
        # 纯色像素是实色字芯；字体抗锯齿会让四边比掩码外框各缩进至多 2 px。
        for actual, expected in zip(actual_label[:2], expected_label[:2], strict=True):
            self.assertGreaterEqual(actual, expected)
            self.assertLessEqual(actual, expected + 2)
        for actual, expected in zip(actual_label[2:], expected_label[2:], strict=True):
            self.assertLessEqual(actual, expected)
            self.assertGreaterEqual(actual, expected - 2)
        self.assertLessEqual(abs((actual_label[0] + actual_label[2]) - (expected_label[0] + expected_label[2])), 2.0)
        dot_center_x = ink_left - 13 - 8
        self.assertEqual(
            (min(x for x, _ in dot), max(x for x, _ in dot), min(y for _, y in dot), max(y for _, y in dot)),
            (dot_center_x - 8, dot_center_x + 8, center_y - 8, center_y + 8),
        )

    def test_server_tags_share_the_visible_id_center(self) -> None:
        measured: list[tuple[str, float]] = []
        original = cards._draw_centered_text

        def capture_center(
            draw: ImageDraw.ImageDraw, center_x: float, center_y: float, text: str, *args: object, **kwargs: object
        ):
            measured.append((text, center_y))
            return original(draw, center_x, center_y, text, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(cards, "_draw_centered_text", side_effect=capture_center):
            cards.render_servers_card({"total": 78, "servers": SERVERS["servers"][:1]})

        id_bbox = ImageDraw.Draw(Image.new("RGB", (1080, 914))).textbbox(
            (164, 712 + 81), "asia-prod-1", font=cards._font(27)
        )
        id_center = (id_bbox[1] + id_bbox[3]) / 2
        tag_centers = [(label, center_y) for label, center_y in measured if label in {"推荐", "亚洲"}]
        self.assertEqual([label for label, _ in tag_centers], ["推荐", "亚洲"])
        for label, target_center_y in tag_centers:
            with self.subTest(label=label):
                self.assertAlmostEqual(target_center_y, id_center)

    def test_location_cards_cover_coordinates_status_only_offline_and_unknown(self) -> None:
        located = cards.render_location_card(LOCATED_LIVE, 10086, name="公路巡航者", now_ms=TIMESTAMP_MS + 8000)
        self.assertEqual(_png_size(located), (1080, 2380))
        status_only = cards.render_location_card(
            ONLINE_WITHOUT_COORDINATES, 10087, name="夜班司机", now_ms=TIMESTAMP_MS + 8000
        )
        self.assertEqual(_png_size(status_only), (1080, 1134))
        offline = cards.render_location_card(OFFLINE_LIVE, 30001, name="夜班司机", now_ms=TIMESTAMP_MS + 8000)
        self.assertEqual(_png_size(offline), (1080, 1134))
        unknown = cards.render_location_card({"ok": True}, 30002, name="夜班司机")
        self.assertEqual(_png_size(unknown), (1080, 1134))
        self.assertEqual(cards._display_name(None, 30001), ("司机 #30001", "驾"))
        self.assertEqual(cards._display_name("alpha车队", 30001), ("alpha车队", "A"))

    def test_location_card_replaces_raw_coordinates_with_estimated_nearby_cities(self) -> None:
        live = {
            "data": {
                "id": 3566420259,
                "online": True,
                "position": {"x": -6141, "z": 2116, "heading": 0.9773843811168246},
                "updatedAt": TIMESTAMP_MS,
            }
        }
        cities = [
            {"name": "美因河畔法兰克福", "x": -6112.3, "z": 2633.6},
            {"name": "曼海姆", "x": -7751.2, "z": 6075.1},
            {"name": "卡塞尔", "x": -3031.3, "z": -3898.7},
            {"name": "斯图加特", "x": -4957.8, "z": 10047},
            {"name": "科隆", "x": -8341, "z": 15721},
            {"name": "模组城", "x": -6142, "z": 2117, "map": "mod-map"},
            {"id": "anyroadmp", "name": "AnyRoadMP HQ", "x": -6142, "z": 2117},
        ]
        drawn: list[str] = []
        original = ImageDraw.ImageDraw.text

        def record_text(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            drawn.append(str(args[1]))
            return original(self, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(ImageDraw.ImageDraw, "text", new=record_text):
            png = cards.render_location_card(
                live, 3566420259, name="小孙", driver_number=7021, now_ms=TIMESTAMP_MS + 5000, cities=cities
            )
        self.assertEqual(_png_size(png), (1080, 2380))
        for expected in (
            "司机编号 #7021",
            "司机位置",
            "最近城市 · 坐标估算",
            "美因河畔法兰克福",
            "约 10 km",
            "司机位于该市北侧",
            "附近城市",
            "曼海姆",
            "南 · 约 84 km",
            "卡塞尔",
            "东北 · 约 133 km",
            "斯图加特",
            "南 · 约 158 km",
        ):
            self.assertIn(expected, drawn)
        for excluded in ("X 坐标", "Z 坐标", "0.98 rad", "位置示意图", "模组城", "AnyRoadMP HQ", "科隆", "节点未提供"):
            self.assertNotIn(excluded, drawn)
        self.assertNotIn("司机编号 #3566420259", drawn)

        drawn.clear()
        with patch.object(ImageDraw.ImageDraw, "text", new=record_text):
            fallback = cards.render_location_card(live, 3566420259, name="小孙", now_ms=TIMESTAMP_MS, cities=[])
        self.assertEqual(_png_size(fallback), (1080, 2380))
        self.assertIn("附近城市暂不可用", drawn)
        self.assertIn("城市坐标目录尚未就绪，稍后再试即可。", drawn)
        self.assertIn("官方开放接口 · 实时公开位置", drawn)
        self.assertIn("司机位置", drawn)

    def test_location_map_puts_marker_on_the_projected_road_network(self) -> None:
        projected = cards._map_xy(10300, -10000)
        self.assertIsNotNone(projected)
        point = cards._location_map_point(10300, -10000)
        self.assertIsNotNone(point)
        center_x, center_y = projected
        self.assertEqual(point, (center_x, center_y + cards._LOCATION_MAP_SHIFT))
        center_x, center_y = round(center_x), round(center_y + cards._LOCATION_MAP_SHIFT)
        self.assertGreaterEqual(center_y - cards._LOCATION_MARKER_RADIUS, cards._LOCATION_MAP_RENDER_TOP)
        self.assertLessEqual(center_y + cards._LOCATION_MARKER_RADIUS, cards._LOCATION_MAP_RENDER_BOTTOM)

        png = cards.render_location_card(LOCATED_LIVE, 10086, name="公路巡航者", now_ms=TIMESTAMP_MS + 8000)
        with Image.open(io.BytesIO(png)) as image:
            rgb = image.convert("RGB")
            self.assertEqual(rgb.getpixel((center_x, center_y)), (255, 255, 255))
            self.assertEqual(rgb.getpixel((center_x + 20, center_y)), tuple(cards._SPARSE))
            self.assertEqual(rgb.getpixel((center_x + 15, center_y)), (234, 248, 255))
            # 底图在标记之外仍然保留，并非只画了一张空地图或占位框。
            outside_marker = rgb.crop(
                (
                    cards._MAP_RENDER_LEFT,
                    cards._LOCATION_MAP_RENDER_TOP,
                    cards._MAP_RENDER_RIGHT,
                    cards._LOCATION_MAP_RENDER_BOTTOM,
                )
            )
            self.assertIsNotNone(outside_marker.convert("RGB").getbbox())

    def test_location_map_reports_out_of_frame_coordinates_instead_of_clamping(self) -> None:
        x, z = 123000, -23400
        projected = cards._map_xy(x, z)
        self.assertIsNotNone(projected)
        self.assertIsNone(cards._location_map_point(x, z))
        live = {"data": {"online": True, "position": {"x": x, "z": z}, "updatedAt": TIMESTAMP_MS}}
        drawn: list[str] = []
        original = ImageDraw.ImageDraw.text

        def record_text(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            drawn.append(str(args[1]))
            return original(self, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(ImageDraw.ImageDraw, "text", new=record_text):
            png = cards.render_location_card(live, 10088, name="测试司机", now_ms=TIMESTAMP_MS, cities=[])
        self.assertEqual(_png_size(png), (1080, 2380))
        self.assertIn("坐标超出全欧底图显示范围", drawn)
        self.assertNotIn("司机位置", drawn)

    def test_age_label_and_timestamp_handle_unknown_and_future_values(self) -> None:
        self.assertEqual(cards._timestamp(None), "时间待定")
        self.assertEqual(cards._timestamp(0), "时间待定")
        self.assertEqual(cards._age_label(TIMESTAMP_MS, None)[0], "—")
        self.assertEqual(cards._age_label(TIMESTAMP_MS - 5000, TIMESTAMP_MS)[0], "刚刚")
        self.assertEqual(cards._age_label(TIMESTAMP_MS + 61_000, TIMESTAMP_MS)[0], "约 1 分钟前")


class _CardClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def servers(self) -> dict:
        self.calls.append("servers")
        return SERVERS

    async def live(self) -> dict:
        self.calls.append("live")
        return LIVE

    async def open_player_live(self, driver_id: int) -> dict:
        self.calls.append(f"open_player_live:{driver_id}")
        if driver_id == 10086:
            return LOCATED_LIVE
        if driver_id == 10087:
            return ONLINE_WITHOUT_COORDINATES
        return OFFLINE_LIVE

    async def catalog(self) -> dict:
        self.calls.append("catalog")
        return {"cities": CITIES}

    async def account_by_number(self, number: int) -> dict:
        self.calls.append(f"account:{number}")
        if number == 10086:
            return {"id": number, "name": "公路巡航者"}
        return {"id": number, "name": "夜班司机"}

    async def close(self) -> None:
        return None


class ServiceImageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="anyroadmp-cards-")
        self.addCleanup(self._tmp.cleanup)
        self.client = _CardClient()
        self.service = AnyRoadMPService(
            Settings.from_mapping(LOCATION_API_SETTINGS), client=self.client, base_dir=Path(self._tmp.name)
        )

    async def test_message_entry_returns_png_and_matching_text_for_all_three_commands(self) -> None:
        cases = [
            ("服务器", "🚛 AnyRoadMP 服务器"),
            ("路况", "AnyRoadMP 路况简报"),
            ("位置 10086", "在线位置"),
        ]
        for raw, marker in cases:
            with self.subTest(raw=raw):
                reply = await self.service.handle_message(raw, "bot-a:user-1")
                self.assertIn(marker, reply.text)
                self.assertIsNotNone(reply.image_png)
                self.assertEqual(_png_size(reply.image_png)[0], 1080)

    async def test_offline_location_still_returns_an_image_with_explanation(self) -> None:
        reply = await self.service.handle_message("位置 30001", "bot-a:user-1")
        self.assertIn("当前离线", reply.text)
        self.assertIn("官方开放接口报告该司机当前离线", reply.text)
        self.assertIsNotNone(reply.image_png)
        self.assertEqual(_png_size(reply.image_png), (1080, 1134))
        self.assertCountEqual(self.client.calls, ["account:30001", "open_player_live:30001", "catalog"])
        self.assertNotIn("live", self.client.calls)

    async def test_location_survives_a_city_catalog_outage_with_clear_text(self) -> None:
        with patch.object(self.client, "catalog", side_effect=RuntimeError("temporary catalog outage")):
            reply = await self.service.handle_message("位置 10086", "bot-a:user-1")
        self.assertIn("在线状态　在线", reply.text)
        self.assertIn("位置　附近城市暂不可用", reply.text)
        self.assertNotIn("X 坐标", reply.text)
        self.assertIsNotNone(reply.image_png)
        self.assertEqual(_png_size(reply.image_png), (1080, 2380))
        self.assertEqual(self.client.calls, ["account:10086", "open_player_live:10086"])

    async def test_status_only_location_keeps_missing_coordinates_explicit(self) -> None:
        reply = await self.service.handle_message("位置 10087", "bot-a:user-1")
        self.assertIn("当前在线", reply.text)
        self.assertIn("本次响应未返回坐标", reply.text)
        self.assertNotIn("在线位置", reply.text)
        self.assertNotIn("X 坐标", reply.text)
        self.assertIsNotNone(reply.image_png)
        self.assertEqual(_png_size(reply.image_png), (1080, 1134))

    async def test_location_without_open_api_credentials_explains_setup_without_calling_upstream(self) -> None:
        service = AnyRoadMPService(Settings.from_mapping({}), client=self.client, base_dir=Path(self._tmp.name))
        reply = await service.handle_message("位置 10086", "bot-a:user-1")
        self.assertIn("位置", reply.text)
        self.assertIn("官方开放接口", reply.text)
        self.assertIn("Key ID", reply.text)
        self.assertIsNone(reply.image_png)
        self.assertEqual(self.client.calls, [])

    async def test_enabled_location_without_key_id_reports_the_missing_field(self) -> None:
        incomplete = {**LOCATION_API_SETTINGS, "armp_key_id": "", "armp_private_key_path": ""}
        service = AnyRoadMPService(Settings.from_mapping(incomplete), client=self.client, base_dir=Path(self._tmp.name))
        reply = await service.handle_message("位置 10086", "bot-a:user-1")
        self.assertIn("已启用「官方开放接口」", reply.text)
        self.assertIn("还没填 Key ID", reply.text)
        self.assertNotIn("还没开启", reply.text)
        self.assertIsNone(reply.image_png)
        self.assertEqual(self.client.calls, [])

    async def test_render_failure_keeps_full_text_reply(self) -> None:
        with patch.object(cards, "render_servers_card", side_effect=OSError("missing font")):
            reply = await self.service.handle_message("服务器", "bot-a:user-1")
        self.assertIn("🚛 AnyRoadMP 服务器", reply.text)
        self.assertIsNone(reply.image_png)

    async def test_text_only_entry_never_starts_image_rendering(self) -> None:
        with patch.object(cards, "render_traffic_card", side_effect=AssertionError("unexpected render")):
            text = await self.service.handle_text("路况", "bot-a:user-1")
        self.assertIn("AnyRoadMP 路况简报", text)

    async def test_each_display_setting_switches_only_its_own_command_to_text(self) -> None:
        cases = (
            ("display_servers", "服务器", "render_servers_card"),
            ("display_traffic", "路况", "render_traffic_card"),
            ("display_location", "位置 10086", "render_location_card"),
        )
        for setting, raw, renderer in cases:
            with self.subTest(setting=setting):
                service = AnyRoadMPService(
                    Settings.from_mapping({**LOCATION_API_SETTINGS, setting: "文字展示"}),
                    client=self.client,
                    base_dir=Path(self._tmp.name),
                )
                with patch.object(cards, renderer, side_effect=AssertionError("unexpected render")):
                    reply = await service.handle_message(raw, "bot-a:user-1")
                self.assertIsNone(reply.image_png)
                self.assertTrue(reply.text)

    async def test_mixed_display_modes_are_honored_per_command(self) -> None:
        service = AnyRoadMPService(
            Settings.from_mapping(
                {
                    **LOCATION_API_SETTINGS,
                    "display_servers": "图片展示",
                    "display_traffic": "文字展示",
                    "display_location": "文字展示",
                }
            ),
            client=self.client,
            base_dir=Path(self._tmp.name),
        )
        servers = await service.handle_message("服务器", "bot-a:user-1")
        self.assertIsNotNone(servers.image_png)
        self.assertIn("🚛 AnyRoadMP 服务器", servers.text)
        with patch.object(cards, "render_traffic_card", side_effect=AssertionError("unexpected render")):
            traffic = await service.handle_message("路况", "bot-a:user-1")
        self.assertIsNone(traffic.image_png)
        self.assertIn("AnyRoadMP 路况简报", traffic.text)
        with patch.object(cards, "render_location_card", side_effect=AssertionError("unexpected render")):
            location = await service.handle_message("位置 10086", "bot-a:user-1")
        self.assertIsNone(location.image_png)
        self.assertIn("在线位置", location.text)

    async def test_card_work_runs_off_the_event_loop_thread(self) -> None:
        original = cards.render_servers_card
        worker_threads: list[int] = []

        def probe(payload: dict) -> bytes:
            worker_threads.append(threading.get_ident())
            return original(payload)

        with patch.object(cards, "render_servers_card", side_effect=probe):
            reply = await self.service.handle_message("服务器", "bot-a:user-1")
        self.assertIsNotNone(reply.image_png)
        self.assertEqual(len(worker_threads), 1)
        self.assertNotEqual(worker_threads[0], threading.get_ident())

    async def test_location_image_cache_returns_same_bytes_within_a_freshness_second(self) -> None:
        clock = [TIMESTAMP_MS / 1000 + 0.5]

        async def account(_number: int) -> dict:
            return {"id": 3566420259, "name": "小孙"}

        async def live(_driver_id: int) -> dict:
            return LOCATED_LIVE

        service = AnyRoadMPService(
            Settings.from_mapping(LOCATION_API_SETTINGS),
            client=self.client,
            base_dir=Path(self._tmp.name),
            clock=lambda: clock[0],
        )
        with (
            patch.object(self.client, "account_by_number", new=account),
            patch.object(self.client, "open_player_live", new=live),
            patch.object(cards, "render_location_card", wraps=cards.render_location_card) as renderer,
        ):
            first = await service.handle_message("位置7021", "bot-a:user-1")
            second = await service.handle_message("位置7021", "bot-a:user-1")
            self.assertEqual(renderer.call_count, 1)
            self.assertIs(first.image_png, second.image_png)
            self.assertEqual(renderer.call_args.kwargs["driver_number"], 7021)
            clock[0] += 1.05
            third = await service.handle_message("位置7021", "bot-a:user-1")
            self.assertEqual(renderer.call_count, 2)
            self.assertIsNot(second.image_png, third.image_png)

    async def test_location_image_cache_can_be_disabled(self) -> None:
        async def account(_number: int) -> dict:
            return {"id": 3566420259, "name": "小孙"}

        async def live(_driver_id: int) -> dict:
            return LOCATED_LIVE

        service = AnyRoadMPService(
            Settings.from_mapping({**LOCATION_API_SETTINGS, "cache_ttl_seconds": 0}),
            client=self.client,
            base_dir=Path(self._tmp.name),
        )
        with (
            patch.object(self.client, "account_by_number", new=account),
            patch.object(self.client, "open_player_live", new=live),
            patch.object(cards, "render_location_card", wraps=cards.render_location_card) as renderer,
        ):
            first = await service.handle_message("位置7021", "bot-a:user-1")
            second = await service.handle_message("位置7021", "bot-a:user-1")
        self.assertEqual(renderer.call_count, 2)
        self.assertIsNot(first.image_png, second.image_png)
