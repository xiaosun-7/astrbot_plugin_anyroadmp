"""把公开游戏坐标换算为经纬度，并按欧陆标准差距离找附近城市。

这里只做几何计算：司机坐标来自官方开放接口，城市坐标来自公开目录。
结果用于回答“大概在哪一带”，不等同于游戏内导航路线或行政区划。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

CitySource = Mapping[str, Any] | Sequence[Mapping[str, Any]] | None

_EARTH_RADIUS_KM = 6371.0088
_MERC_RADIUS = 6370997.0
_MERC_WORLD = _MERC_RADIUS * math.pi / 180.0
_MERC_Y = math.log(math.cos(37 * math.pi / 180) / math.cos(65 * math.pi / 180)) / math.log(
    math.tan(math.pi / 4 - 37 * math.pi / 360) / math.tan(math.pi / 4 - 65 * math.pi / 360)
)
_MERC_Q = math.cos(37 * math.pi / 180) / (_MERC_Y * math.tan(math.pi / 4 - 37 * math.pi / 360) ** _MERC_Y)
_MERC_B = _MERC_RADIUS * _MERC_Q * math.tan(math.pi / 4 - 50 * math.pi / 360) ** _MERC_Y
_MERC_X_RATE, _MERC_Y_RATE = -0.000171570875, 0.0001729241463
_NON_CITY_IDS = frozenset({"anyroadmp"})
_COMPASS = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
_OPPOSITE = {
    "北": "南",
    "东北": "西南",
    "东": "西",
    "东南": "西北",
    "南": "北",
    "西南": "东北",
    "西": "东",
    "西北": "东南",
}
_DIRECTION_LIMIT_KM = 500.0


@dataclass(frozen=True, slots=True)
class NearbyCity:
    """一座城市相对司机当前位置的估算结果。"""

    name: str
    name_en: str | None
    distance_km: float
    direction: str

    @property
    def driver_side(self) -> str:
        """司机相对这座城市的方位，例如城市在司机南边时为「北」。"""

        return _OPPOSITE.get(self.direction, self.direction)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def game_plane_offset(x: float, z: float) -> tuple[float, float]:
    """归一化到官方投影使用的平面原点，并校正英国扇区的 0.75 倍比例。"""

    dx, dz = x - 16660.0, z - 4150.0
    cell_x, cell_z = math.floor(x / 4000.0), math.floor(z / 4000.0)
    if -25 <= cell_x <= -8 and -14 <= cell_z <= -2 and (cell_x, cell_z) != (-8, -2):
        dx = (dx - 31100.0 / 2.0) * 0.75
        dz = (dz - 5500.0 / 2.0) * 0.75
    return dx, dz


def game_to_geo(x: float, z: float) -> tuple[float, float] | None:
    """将公开游戏坐标投影为 (经度, 纬度)；无效坐标返回 None。"""

    if _number(x) is None or _number(z) is None:
        return None
    dx, dz = game_plane_offset(float(x), float(z))
    projected_x = dx * _MERC_Y_RATE * _MERC_WORLD
    projected_y = dz * _MERC_X_RATE * _MERC_WORLD
    offset = _MERC_B - projected_y
    magnitude = math.hypot(projected_x, offset)
    base = magnitude / (_MERC_RADIUS * _MERC_Q)
    if not math.isfinite(base) or base <= 0:
        return None
    try:
        longitude = (math.atan2(projected_x, offset) / _MERC_Y + 15.0 * math.pi / 180.0) * 180.0 / math.pi
        latitude = (math.pi / 2.0 - 2.0 * math.atan(base ** (1.0 / _MERC_Y))) * 180.0 / math.pi
    except (OverflowError, ValueError):
        return None
    if not (math.isfinite(longitude) and math.isfinite(latitude)):
        return None
    return longitude, latitude


def haversine_km(origin: tuple[float, float], target: tuple[float, float]) -> float:
    """两点 (经度, 纬度) 之间的球面直线距离，单位公里。"""

    lon1, lat1 = map(math.radians, origin)
    lon2, lat2 = map(math.radians, target)
    delta_lat, delta_lon = lat2 - lat1, lon2 - lon1
    value = math.sin(delta_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, max(0.0, value))))


def _compass(bearing: float) -> str:
    return _COMPASS[int((bearing % 360.0 + 22.5) // 45.0) % len(_COMPASS)]


def _bearing(origin: tuple[float, float], target: tuple[float, float]) -> float:
    lon1, lat1 = map(math.radians, origin)
    lon2, lat2 = map(math.radians, target)
    delta_lon = lon2 - lon1
    east = math.sin(delta_lon) * math.cos(lat2)
    north = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(delta_lon)
    if abs(east) < 1e-12 and abs(north) < 1e-12:
        return 0.0
    return math.degrees(math.atan2(east, north)) % 360.0


def standard_cities(cities: CitySource) -> list[Mapping[str, Any]]:
    """筛出标准欧洲图里带有效坐标的城市，不把模组地图或总部条目算进来。

    既接受目录接口的完整 ``{"cities": [...]}`` 包络，也接受已解包的列表。
    """

    usable: list[Mapping[str, Any]] = []
    rows = cities.get("cities") if isinstance(cities, Mapping) else cities
    for city in rows or ():
        if not isinstance(city, Mapping) or city.get("map"):
            continue
        if str(city.get("id") or "").strip().lower() in _NON_CITY_IDS:
            continue
        if _number(city.get("x")) is None or _number(city.get("z")) is None:
            continue
        if not str(city.get("name") or city.get("nameEn") or "").strip():
            continue
        usable.append(city)
    return usable


def nearby_cities(x: float, z: float, cities: CitySource, *, limit: int = 4) -> list[NearbyCity]:
    """返回按球面直线距离排序的城市；只计算几何关系，不推测道路或行政归属。"""

    origin = game_to_geo(x, z)
    if origin is None or limit <= 0:
        return []
    rows: list[NearbyCity] = []
    for city in standard_cities(cities):
        target = game_to_geo(float(city["x"]), float(city["z"]))
        if target is None:
            continue
        distance = haversine_km(origin, target)
        direction = "附近" if distance < 1.0 else _compass(_bearing(origin, target))
        name_en = str(city.get("nameEn") or "").strip() or None
        rows.append(
            NearbyCity(
                name=str(city.get("name") or name_en or "").strip(),
                name_en=name_en,
                distance_km=distance,
                direction=direction,
            )
        )
    rows.sort(key=lambda row: (row.distance_km, row.name))
    return rows[:limit]


def distance_label(distance_km: float, *, approximate: bool = False) -> str:
    """卡面与文本共用的距离格式；不足一公里时不虚报成整公里。"""

    lead = "约 " if approximate else ""
    if distance_km < 1.0:
        return "<1 km" if not approximate else "不足 1 km"
    return f"{lead}{distance_km:.0f} km"


__all__ = [
    "NearbyCity",
    "distance_label",
    "game_plane_offset",
    "game_to_geo",
    "haversine_km",
    "nearby_cities",
    "standard_cities",
]
