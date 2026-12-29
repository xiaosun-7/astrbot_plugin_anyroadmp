"""图片卡片验收：真实 Pillow 绘制、尺寸、空数据与文字降级。"""

from __future__ import annotations

import io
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
    {"name": "柏林", "x": 123000, "z": -23400},
    {"name": "慕尼黑", "x": 124000, "z": -24000},
    {"name": "苏黎世", "x": 120000, "z": -25000},
    {"name": "米兰", "x": 119000, "z": -28000},
]

LIVE = {
    "ts": TIMESTAMP_MS,
    "server": "asia-prod-1",
    "trucks": [
        [10086, 123120, -23420, 1.57],
        [10087, 123150, -23430, 0.25],
        [10088, 123180, -23440, -0.8],
        [10089, 123200, -23410, 2.9],
        [10090, 124020, -24010, 1.1],
        [10091, 124050, -23990, 1.2],
        [10092, 120010, -25010, 3.1],
    ],
    "weather": None,
    "clock": {"hour": 10, "minute": 19},
}

EUROPE_CITIES = [
    {"name": "远东海滨", "x": 123000, "z": -23400},  # lon 45.9，刚好超出底图东界
    {"name": "塞尔福斯", "x": -70767.24, "z": -96442.47},
    {"name": "巴黎", "x": -30494.9, "z": 6998.4},
    {"name": "AnyRoadMP HQ", "x": -4833.1, "z": 5602.5},
]

EUROPE_LIVE = {
    "ts": TIMESTAMP_MS,
    "server": "europe-prod-2",
    "trucks": [
        [20001, -70767.24, -96442.47, 0.5],
        [20002, -70600.0, -96300.0, 1.2],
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

    def test_traffic_snapshot_ranks_nearest_city_counts_and_ignores_broken_rows(self) -> None:
        broken = dict(LIVE, trucks=LIVE["trucks"] + [None, ["bad"], ["skip", "x", "z"]])
        server, total, rows, sampled = cards._traffic_snapshot(broken, CITIES, 6)
        self.assertEqual((server, total, sampled), ("asia-prod-1", len(broken["trucks"]), TIMESTAMP_MS))
        self.assertEqual(rows, [("柏林", 4), ("慕尼黑", 2), ("苏黎世", 1)])

    def test_traffic_card_is_complete_png_with_expected_height(self) -> None:
        png = cards.render_traffic_card(LIVE, CITIES, now_ms=TIMESTAMP_MS + 8000)
        # 欧洲地图底边 862；三行列表：968 + 52 + 3×106 = 1338；提示框底部 1498，再留 64。
        self.assertEqual(_png_size(png), (1080, 1562))
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(dict(LIVE, trucks=[]), CITIES)
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(LIVE, [{"name": "坐标缺失"}])

    def test_traffic_card_draws_only_europe_hotspots_with_expected_styles(self) -> None:
        hotspots = cards._traffic_hotspots(EUROPE_LIVE, EUROPE_CITIES)
        self.assertEqual(
            [(name, count) for name, count, _, _ in hotspots], [("塞尔福斯", 2), ("巴黎", 1), ("AnyRoadMP HQ", 1)]
        )
        self.assertAlmostEqual(hotspots[0][2], -20.8487, places=4)
        self.assertAlmostEqual(hotspots[0][3], 63.7879, places=4)
        self.assertNotIn("远东海滨", [name for name, *_ in hotspots])
        with self.assertRaises(cards.CardRenderError):
            cards._traffic_hotspots(dict(EUROPE_LIVE, trucks=[]), EUROPE_CITIES)
        self.assertEqual(cards._hotspot_style(42, 42), (cards._JAM, 16, 43))
        self.assertEqual(cards._hotspot_style(5, 42), (cards._EMBER, 11, 31))
        self.assertEqual(cards._hotspot_style(3, 42), (cards._BRAND, 8, 23))
        self.assertEqual(cards._hotspot_style(1, 42), (cards._SPARSE, 4, 15))
        # 四行榜单（含一辆图上范围外的公开车辆），地图展示只包含欧洲范围热区。
        self.assertEqual(_png_size(cards.render_traffic_card(EUROPE_LIVE, EUROPE_CITIES)), (1080, 1668))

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

    def test_cards_use_clean_gradient_and_bundled_europe_map(self) -> None:
        image, _ = cards._new_card(420)
        # 旧版在顶部叠加两枚大圆弧和半透明水印；现在同一行的左右像素只随纵向渐变。
        self.assertEqual(image.getpixel((0, 0)), image.getpixel((cards.WIDTH - 1, 0)))
        self.assertEqual(image.getpixel((0, 419)), image.getpixel((cards.WIDTH - 1, 419)))
        self.assertNotEqual(image.getpixel((0, 0)), image.getpixel((0, 419)))
        basemap = cards._europe_map_asset()
        self.assertEqual(basemap.mode, "RGBA")
        self.assertEqual(basemap.size, (936, 520))
        self.assertEqual(basemap.getpixel((0, 0))[3], 0)
        self.assertEqual(basemap.getpixel((468, 260))[3], 255)

    def test_header_keeps_official_logo_and_status_only(self) -> None:
        image, draw = cards._new_card(220)
        calls: list[str] = []
        original = cards.ImageDraw.ImageDraw.text

        def record_text(self: ImageDraw.ImageDraw, *args: object, **kwargs: object) -> object:
            calls.append(str(args[1]))
            return original(self, *args, **kwargs)  # type: ignore[arg-type]

        with patch.object(cards.ImageDraw.ImageDraw, "text", new=record_text):
            cards._draw_header(image, draw, "状态在线", cards._OK)
        self.assertEqual(calls, ["状态在线"])
        self.assertNotIn("驾驶助手", calls)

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

    def test_location_online_and_missing_are_both_images(self) -> None:
        online = cards.render_location_card(LIVE, 10086, name="公路巡航者", now_ms=TIMESTAMP_MS + 8000)
        self.assertEqual(_png_size(online), (1080, 1420))
        missing = cards.render_location_card(LIVE, 30001, name="夜班司机", now_ms=TIMESTAMP_MS + 8000)
        self.assertEqual(_png_size(missing), (1080, 1134))
        self.assertEqual(cards._display_name(None, 30001), ("司机 #30001", "驾"))
        self.assertEqual(cards._display_name("alpha车队", 30001), ("alpha车队", "A"))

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

    async def catalog(self) -> dict:
        self.calls.append("catalog")
        return {"cities": CITIES}

    async def account_by_number(self, number: int) -> dict:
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
        self.service = AnyRoadMPService(Settings.from_mapping({}), client=self.client, base_dir=Path(self._tmp.name))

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
        self.assertIn("不在当前公开节点", reply.text)
        self.assertIsNotNone(reply.image_png)
        self.assertEqual(_png_size(reply.image_png), (1080, 1134))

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
                    Settings.from_mapping({setting: "文字展示"}),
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
                {"display_servers": "图片展示", "display_traffic": "文字展示", "display_location": "文字展示"}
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
