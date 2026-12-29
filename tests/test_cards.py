"""图片卡片验收：真实 Pillow 绘制、尺寸、空数据与文字降级。"""

from __future__ import annotations

import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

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
        # 三行：704 + 52 + 3×106 = 1074；提示框底部 1234，再留 64。
        self.assertEqual(_png_size(png), (1080, 1298))
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(dict(LIVE, trucks=[]), CITIES)
        with self.assertRaises(cards.CardRenderError):
            cards.render_traffic_card(LIVE, [{"name": "坐标缺失"}])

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
