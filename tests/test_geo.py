"""附近城市估算的几何回归：真实坐标、相对方位、筛选与降级边界。"""

from __future__ import annotations

import unittest
from typing import ClassVar

from armp_bot import geo


class NearbyCityTests(unittest.TestCase):
    CITIES: ClassVar[list[dict[str, object]]] = [
        {"name": "美因河畔法兰克福", "x": -6112.3, "z": 2633.6},
        {"name": "曼海姆", "x": -7751.2, "z": 6075.1},
        {"name": "卡塞尔", "x": -3031.3, "z": -3898.7},
        {"name": "斯图加特", "x": -4957.8, "z": 10047},
        {"name": "科隆", "x": -8341, "z": 15721},
    ]

    def test_real_driver_coordinate_finds_frankfurt_and_three_closer_alternatives(self) -> None:
        nearby = geo.nearby_cities(-6141, 2116, self.CITIES, limit=4)
        self.assertEqual([city.name for city in nearby], ["美因河畔法兰克福", "曼海姆", "卡塞尔", "斯图加特"])
        frankfurt, mannheim, kassel, stuttgart = nearby
        self.assertAlmostEqual(frankfurt.distance_km, 10.19, delta=0.1)
        self.assertEqual(frankfurt.direction, "南")
        self.assertEqual(frankfurt.driver_side, "北")
        self.assertAlmostEqual(mannheim.distance_km, 84.1, delta=0.2)
        self.assertEqual(mannheim.direction, "南")
        self.assertAlmostEqual(kassel.distance_km, 133.4, delta=0.2)
        self.assertEqual(kassel.direction, "东北")
        self.assertEqual(kassel.driver_side, "西南")
        self.assertAlmostEqual(stuttgart.distance_km, 157.6, delta=0.2)
        self.assertEqual(stuttgart.direction, "南")

    def test_mod_maps_headquarters_invalid_rows_and_non_cities_are_excluded(self) -> None:
        cities = [
            *self.CITIES,
            {"id": "anyroadmp", "name": "AnyRoadMP HQ", "x": -6142, "z": 2117},
            {"name": "模组城", "x": -6142, "z": 2117, "map": "mod-map"},
            {"name": "缺失坐标"},
            {"name": "布尔坐标", "x": True, "z": 1},
            {"name": "   ", "x": 1, "z": 1},
            "unexpected-row",
            None,
        ]
        usable = geo.standard_cities(cities)
        self.assertEqual([city["name"] for city in usable], [city["name"] for city in self.CITIES])
        nearby = geo.nearby_cities(-6141, 2116, cities)
        self.assertNotIn("AnyRoadMP HQ", [city.name for city in nearby])
        self.assertNotIn("模组城", [city.name for city in nearby])
        self.assertAlmostEqual(nearby[0].distance_km, 10.19, delta=0.1)
        self.assertEqual(len(nearby), 4, "默认只保留最近四座城市，其中一座作为最近城市，其余三座作为附近城市")
        wrapped = geo.nearby_cities(-6141, 2116, {"cities": cities})
        self.assertEqual(wrapped, nearby, "服务层传入目录响应包络时，结果应与解包后的列表一致")

    def test_under_one_kilometre_is_marked_as_nearby_not_as_falsely_precise_address(self) -> None:
        nearby = geo.nearby_cities(-6141, 2116, [{"name": "同城位置", "x": -6141, "z": 2120}, *self.CITIES])
        self.assertEqual(nearby[0].direction, "附近")
        self.assertLess(nearby[0].distance_km, 1.0)
        self.assertEqual(nearby[0].driver_side, "附近")
        self.assertEqual(geo.distance_label(nearby[0].distance_km, approximate=True), "不足 1 km")
        self.assertEqual(geo.distance_label(10.19, approximate=True), "约 10 km")
        self.assertEqual(geo.distance_label(10.19), "10 km")

    def test_empty_or_invalid_inputs_degrade_without_guessing(self) -> None:
        self.assertEqual(geo.nearby_cities(-6141, 2116, []), [])
        self.assertEqual(geo.nearby_cities(-6141, 2116, None), [])
        self.assertEqual(geo.nearby_cities(-6141, 2116, self.CITIES, limit=0), [])
        self.assertEqual(geo.nearby_cities(float("nan"), 2116, self.CITIES), [])
        self.assertEqual(geo.nearby_cities(True, 2116, self.CITIES), [])  # type: ignore[arg-type]
        self.assertIsNone(geo.game_to_geo(float("inf"), 2116))


if __name__ == "__main__":
    unittest.main()
