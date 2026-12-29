"""路况、司机位置与服务器状态的图片卡片。

路况卡的欧洲底图来自随包分发的 Natural Earth 公版边界；玩家热区由公开车辆坐标
估算，不表示道路级拥堵。Pillow 与中文字体仅在真正渲染时加载，缺依赖或缺字体时
由业务层自动退回同内容的文字卡片。
"""

from __future__ import annotations

import io
import math
import os
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import formatters as ui

WIDTH = 1080
MARGIN = 72
Color = tuple[int, int, int]

# 官网 https://anyroadmp.com/ 的品牌色板；深色底、官方黄、暖橙，少量在线绿。
_BG_TOP: Color = (10, 10, 13)  # --ink #0A0A0D
_BG_BOTTOM: Color = (18, 18, 23)
_PANEL: Color = (19, 19, 24)  # --panel-2 #131318
_PANEL_ALT: Color = (26, 26, 32)  # --panel-3 #1A1A20
_BORDER: Color = (38, 38, 44)  # --sep #26262C
_TRACK: Color = (34, 34, 40)
_TEXT: Color = (242, 243, 247)  # --paper #F2F3F7
_MUTED: Color = (184, 184, 190)
_DIM: Color = (118, 119, 127)
_BRAND: Color = (253, 224, 67)  # --brand #FDE043
_BRAND_DEEP: Color = (252, 208, 20)  # --brand-deep #FCD014
_BRAND_ON: Color = (20, 20, 20)  # --on-brand #141414
_OK: Color = (88, 209, 88)  # --ok #58D158
_WARN: Color = (255, 179, 92)  # --warn #FFB35C
_EMBER: Color = (255, 122, 47)  # --ember #FF7A2F
_AMBER = _BRAND
_CYAN = _WARN
_MINT = _OK
_BLUE = _EMBER
_JAM: Color = (255, 90, 82)  # 官网事件红，用于车辆最密集的示意点
_SPARSE: Color = (102, 201, 223)  # 官网 AI 交通青，用于疏朗点位

# 路况卡的欧洲示意图。范围与 scripts/build_map_asset.py 保持一致。
_MAP_LEFT, _MAP_TOP, _MAP_WIDTH, _MAP_HEIGHT = MARGIN, 342, 936, 520
_MAP_RIGHT, _MAP_BOTTOM = _MAP_LEFT + _MAP_WIDTH, _MAP_TOP + _MAP_HEIGHT
_MAP_WEST, _MAP_EAST, _MAP_SOUTH, _MAP_NORTH = -25.0, 45.0, 34.0, 72.0
_MERC_RADIUS = 6370997.0
_MERC_WORLD = _MERC_RADIUS * math.pi / 180.0
_MERC_Y = math.log(math.cos(37 * math.pi / 180) / math.cos(65 * math.pi / 180)) / math.log(
    math.tan(math.pi / 4 - 37 * math.pi / 360) / math.tan(math.pi / 4 - 65 * math.pi / 360)
)
_MERC_Q = math.cos(37 * math.pi / 180) / (_MERC_Y * math.tan(math.pi / 4 - 37 * math.pi / 360) ** _MERC_Y)
_MERC_B = _MERC_RADIUS * _MERC_Q * math.tan(math.pi / 4 - 50 * math.pi / 360) ** _MERC_Y
_MERC_X_RATE, _MERC_Y_RATE = -0.000171570875, 0.0001729241463


class CardRenderError(RuntimeError):
    """当前环境缺少字体或数据不足以绘制卡片；调用方应回退到文字。"""


def _mix(first: Color, second: Color, amount: float) -> Color:
    amount = min(1.0, max(0.0, amount))
    return tuple(round(a + (b - a) * amount) for a, b in zip(first, second, strict=True))  # type: ignore[return-value]


def _font_candidates(bold: bool) -> tuple[Path, ...]:
    override = os.environ.get("ANYROADMP_CARD_FONT_BOLD" if bold else "ANYROADMP_CARD_FONT_REGULAR", "").strip()
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    if bold:
        candidates.extend(
            [
                windows / "msyhbd.ttc",
                Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
                Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc"),
                Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                Path("/System/Library/Fonts/PingFang.ttc"),
                Path("/System/Library/Fonts/STHeiti Medium.ttc"),
            ]
        )
    else:
        candidates.extend(
            [
                windows / "msyh.ttc",
                Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
                Path("/System/Library/Fonts/PingFang.ttc"),
                Path("/System/Library/Fonts/STHeiti Light.ttc"),
            ]
        )
    # 粗体缺失时先用常规字重，最后再尝试其它常见中文字体。
    candidates.extend(
        [
            windows / "msyh.ttc",
            windows / "simhei.ttf",
            windows / "simsun.ttc",
            Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
            Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        ]
    )
    return tuple(dict.fromkeys(candidates))


@lru_cache(maxsize=64)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in _font_candidates(bold):
        if not path.is_file():
            continue
        try:
            return ImageFont.truetype(str(path), size=size)
        except OSError:
            continue
    raise CardRenderError("没有找到可用的中文字体，请安装微软雅黑或 Noto Sans CJK")


def _fit(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    shortened = text
    while shortened and draw.textlength(shortened + "…", font=font) > max_width:
        shortened = shortened[:-1]
    return shortened.rstrip() + "…"


def _fit_font(
    draw: ImageDraw.ImageDraw, text: str, max_width: int, *, start: int, minimum: int, bold: bool = True
) -> ImageFont.FreeTypeFont:
    for size in range(start, minimum - 1, -2):
        font = _font(size, bold)
        if draw.textlength(text, font=font) <= max_width:
            return font
    return _font(minimum, bold)


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    center_x: float,
    center_y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Color,
    *,
    horizontal: str = "center",
) -> tuple[int, int, int, int]:
    """按字形实际边界放置文字，使胶囊内的文字在视觉上水平、垂直居中。

    Pillow 的 ``mm`` / ``lm`` 锚点按字体度量中线定位；微软雅黑等字体的中文
    字形在基线上方占位不同，直接用锚点会让胶囊文字偏低。这里先取紧贴
    字形的边界，再按边界的几何中心反推绘制位置；返回最终像素边界便于测试。
    """

    left, top, right, bottom = draw.textbbox((0, 0), text, font=font, anchor="lt")
    if horizontal == "left":
        offset_x = -left
    elif horizontal == "right":
        offset_x = -right
    elif horizontal == "center":
        offset_x = -(left + right) / 2
    else:
        raise ValueError(f"unknown horizontal alignment: {horizontal}")
    x = round(center_x + offset_x)
    y = round(center_y - (top + bottom) / 2)
    draw.text((x, y), text, font=font, fill=fill, anchor="lt")
    return x + left, y + top, x + right, y + bottom


def _panel(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    *,
    fill: Color = _PANEL,
    outline: Color = _BORDER,
    radius: int = 34,
    width: int = 2,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


@lru_cache(maxsize=8)
def _brand_asset(filename: str, height: int) -> Image.Image:
    """加载随插件分发的官方透明品牌图，并按目标高度等比缩放。"""

    path = Path(__file__).with_name("assets") / filename
    try:
        with Image.open(path) as source:
            logo = source.convert("RGBA")
    except OSError as exc:
        raise CardRenderError("缺少官方品牌素材，请重新安装完整的插件包") from exc
    width = max(1, round(logo.width * height / logo.height))
    return logo.resize((width, height), Image.Resampling.LANCZOS)


def _new_card(height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (WIDTH, height), _BG_TOP)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        draw.line((0, y, WIDTH, y), fill=_mix(_BG_TOP, _BG_BOTTOM, t))
    return image, ImageDraw.Draw(image)


def _draw_header(image: Image.Image, draw: ImageDraw.ImageDraw, pill_label: str, pill_color: Color) -> None:
    """统一顶栏：左侧仅保留官网原始字标，右侧状态胶囊按实际字形居中。"""

    logo = _brand_asset("armp-horizontal.png", 82)
    logo_left = MARGIN - 8
    image.paste(logo, (logo_left, 61), logo)

    label_font = _font(26, True)
    label_box = draw.textbbox((0, 0), pill_label, font=label_font, anchor="lt")
    label_width = label_box[2] - label_box[0]
    dot_size, gap, padding, pill_height = 12, 12, 22, 52
    pill_width = padding * 2 + dot_size + gap + label_width
    center_y = 61 + logo.height // 2
    left, right = WIDTH - MARGIN - pill_width, WIDTH - MARGIN
    top, bottom = center_y - pill_height // 2, center_y + pill_height // 2
    draw.rounded_rectangle(
        (left, top, right, bottom),
        radius=pill_height // 2,
        fill=_mix(_PANEL, pill_color, 0.13),
        outline=_mix(_PANEL, pill_color, 0.42),
        width=2,
    )
    dot_left = left + padding
    draw.ellipse(
        (dot_left, center_y - dot_size // 2, dot_left + dot_size, center_y + dot_size // 2),
        fill=pill_color,
    )
    _draw_centered_text(
        draw,
        dot_left + dot_size + gap,
        center_y,
        pill_label,
        label_font,
        _mix(pill_color, _TEXT, 0.6),
        horizontal="left",
    )


def _draw_titles(draw: ImageDraw.ImageDraw, title: str, subtitle: str) -> None:
    draw.text((MARGIN, 174), title, font=_font(65, True), fill=_TEXT)
    draw.rounded_rectangle((MARGIN + 2, 258, MARGIN + 82, 261), radius=1, fill=_BRAND)
    draw.text((MARGIN + 1, 267), subtitle, font=_font(30), fill=_MUTED)


def _timestamp(timestamp_ms: float | None) -> str:
    if timestamp_ms is None or timestamp_ms <= 0:
        return "时间待定"
    try:
        return datetime.fromtimestamp(timestamp_ms / 1000, tz=ui.UTC8).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "时间未知"


def _age_label(now_ms: float | int | None, sampled_ms: float | None) -> tuple[str, Color]:
    if sampled_ms is None:
        return "—", _DIM
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    age = max(0.0, (now - sampled_ms) / 1000)
    if age < 1:
        return "刚刚", _MINT
    if age < 60:
        return f"约 {int(age)} 秒前", _MINT if age < 30 else _AMBER
    if age < 3600:
        return f"约 {int(age // 60)} 分钟前", _AMBER
    if age < 86400:
        return f"约 {int(age // 3600)} 小时前", _DIM
    return f"约 {int(age // 86400)} 天前", _DIM


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=6)
    data = buffer.getvalue()
    if not data:
        raise CardRenderError("PNG 编码结果为空")
    return data


# --------------------------------------------------------------------------- servers
def render_servers_card(payload: Mapping[str, Any]) -> bytes:
    """节点状态卡：总在线司机、在线节点数与每个公开节点。"""

    raw_servers = payload.get("servers") if isinstance(payload, Mapping) else None
    servers = [item for item in raw_servers if isinstance(item, Mapping)] if isinstance(raw_servers, list) else []
    if not servers:
        raise CardRenderError("没有可展示的服务器")

    shown = servers[:10]
    hidden = len(servers) - len(shown)
    rows_top, row_height, gap = 712, 132, 18
    rows_bottom = rows_top + len(shown) * row_height + max(0, len(shown) - 1) * gap
    overflow_height = 48 if hidden else 0
    image, draw = _new_card(rows_bottom + overflow_height + 70)

    online = [item for item in servers if item.get("online")]
    total_drivers = ui._int(payload.get("total"), sum(ui._int(item.get("drivers")) for item in online))
    pill_color = _MINT if online else _DIM
    _draw_header(image, draw, "状态在线" if online else "全部离线", pill_color)
    _draw_titles(draw, "服务器在线状态", "查看当前公开节点与在线司机")

    _panel(draw, (MARGIN, 342, WIDTH - MARGIN, 606), radius=36)
    draw.text((116, 377), "当前在线司机", font=_font(30), fill=_MUTED)
    count_text = ui.fmt_int(total_drivers)
    count_font = _fit_font(draw, count_text, 365, start=108, minimum=64)
    count_text = _fit(draw, count_text, count_font, 365)
    draw.text((111, 405), count_text, font=count_font, fill=_TEXT)
    unit_x = 112 + int(draw.textlength(count_text, font=count_font)) + 16
    draw.text((unit_x, 470), "人", font=_font(42, True), fill=_AMBER)
    draw.text((116, 557), "所有公开节点合计", font=_font(25), fill=_DIM)

    divider_x = 620
    draw.line((divider_x, 384, divider_x, 566), fill=_BORDER, width=2)
    right_x = 658
    draw.text((right_x, 377), "在线节点", font=_font(30), fill=_MUTED)
    draw.text((right_x - 1, 433), f"{len(online)} / {len(servers)}", font=_font(72, True), fill=pill_color)
    if online == servers:
        caption = "全部节点运行正常"
    elif online:
        caption = "部分节点当前离线"
    else:
        caption = "当前没有在线节点"
    draw.text((right_x + 2, 529), caption, font=_font(28), fill=_mix(pill_color, _MUTED, 0.35))

    draw.text((MARGIN, 642), "节点列表", font=_font(36, True), fill=_TEXT)
    summary = f"共 {len(servers)} 个节点"
    draw.text((WIDTH - MARGIN, 651), summary, font=_font(28), fill=_DIM, anchor="ra")
    tags_font = _font(23, True)
    for index, item in enumerate(shown):
        top = rows_top + index * (row_height + gap)
        bottom = top + row_height
        is_online = bool(item.get("online"))
        accent = _MINT if is_online else _DIM
        _panel(draw, (MARGIN, top, WIDTH - MARGIN, bottom), fill=_PANEL, radius=28)

        center_y = top + row_height // 2
        draw.ellipse((100, center_y - 21, 142, center_y + 21), fill=_mix(_PANEL, accent, 0.24))
        dot_radius = 10 if is_online else 8
        draw.ellipse(
            (121 - dot_radius, center_y - dot_radius, 121 + dot_radius, center_y + dot_radius),
            fill=accent,
        )

        name = ui._cut(item.get("name"), 25, "未命名服务器")
        draw.text((164, top + 19), _fit(draw, name, _font(40, True), 633), font=_font(40, True), fill=_TEXT)

        server_id = ui._cut(item.get("id"), 34, "未公开节点 ID")
        id_font = _font(27)
        id_position = (164, top + 81)
        draw.text(id_position, server_id, font=id_font, fill=_MUTED)
        id_bounds = draw.textbbox(id_position, server_id, font=id_font)
        id_center_y = (id_bounds[1] + id_bounds[3]) / 2
        chip_x = 164 + int(draw.textlength(server_id, font=id_font)) + 22
        tags: list[tuple[str, Color]] = []
        if item.get("recommended"):
            tags.append(("推荐", _AMBER))
        region = ui.REGION_LABELS.get(str(item.get("region")), str(item.get("region") or ""))
        if region:
            tags.append((ui._cut(region, 8, ""), _CYAN))
        # 胶囊以实际绘制的节点 ID 字形中心为基准；不同系统的字体度量不同，固定偏移不够稳。
        tag_top = round(id_center_y - 16.5)
        tag_bottom = round(2 * id_center_y) - tag_top
        for label, color in tags:
            label_width = int(draw.textlength(label, font=tags_font))
            chip_width = label_width + 26
            if chip_x + chip_width > 830:
                break
            draw.rounded_rectangle(
                (chip_x, tag_top, chip_x + chip_width, tag_bottom),
                radius=17,
                fill=_mix(_PANEL, color, 0.17),
            )
            _draw_centered_text(
                draw,
                chip_x + chip_width / 2,
                (tag_top + tag_bottom) / 2,
                label,
                tags_font,
                _mix(color, _TEXT, 0.38),
            )
            chip_x += chip_width + 10

        if is_online:
            drivers = ui.fmt_int(item.get("drivers"), "—")
            draw.text((970, top + 20), drivers, font=_font(53, True), fill=_MINT, anchor="ra")
            draw.text((970, top + 85), "人在线", font=_font(25), fill=_MUTED, anchor="ra")
        else:
            draw.text((970, top + 47), "离线", font=_font(38, True), fill=_mix(_DIM, _TEXT, 0.35), anchor="ra")

    if hidden:
        draw.text(
            (MARGIN, rows_bottom + 24),
            f"另有 {hidden} 个节点未在图中展开",
            font=_font(28),
            fill=_DIM,
        )
    return _png(image)


# --------------------------------------------------------------------------- traffic
def _traffic_counts(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]]
) -> tuple[list[Mapping[str, Any]], dict[int, int], str, int, float | None]:
    """把每辆公开车辆归到最近的有坐标城市；只用于位置分布估算。"""

    trucks = live.get("trucks") if isinstance(live, Mapping) else None
    if not isinstance(trucks, list) or not trucks:
        raise CardRenderError("当前没有在线车辆可供绘图")
    usable = [
        city
        for city in cities
        if isinstance(city, Mapping) and ui._num(city.get("x")) is not None and ui._num(city.get("z")) is not None
    ]
    if not usable:
        raise CardRenderError("城市定位目录不可用")
    counts: dict[int, int] = {}
    for truck in trucks:
        if not isinstance(truck, Sequence) or isinstance(truck, (str, bytes)) or len(truck) < 3:
            continue
        x, z = ui._num(truck[1]), ui._num(truck[2])
        if x is None or z is None:
            continue
        nearest = min(
            range(len(usable)),
            key=lambda i: (ui._n(usable[i].get("x")) - x) ** 2 + (ui._n(usable[i].get("z")) - z) ** 2,
        )
        counts[nearest] = counts.get(nearest, 0) + 1
    server = str(live.get("server") or "当前服务器")
    return usable, counts, server, len(trucks), ui._num(live.get("ts"))


def _traffic_snapshot(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]], limit: int
) -> tuple[str, int, list[tuple[str, int]], float | None]:
    usable, counts, server, total, sampled = _traffic_counts(live, cities)
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[: max(1, limit)]
    if not ranked:
        raise CardRenderError("在线车辆缺少有效坐标")
    rows = [
        (ui._cut(usable[city_index].get("name") or usable[city_index].get("nameEn"), 18, "未知城市"), count)
        for city_index, count in ranked
    ]
    return server, total, rows, sampled


def _game_to_geo(x: float, z: float) -> tuple[float, float] | None:
    """将公开车辆/城市的游戏平面坐标投影为经纬度（官网地图同款换算）。

    该公式只做坐标换算，不补全、不推测任何游戏未公开的路线信息。
    """

    dx, dz = x - 16660.0, z - 4150.0
    cell_x, cell_z = math.floor(x / 4000.0), math.floor(z / 4000.0)
    if -25 <= cell_x <= -8 and -14 <= cell_z <= -2 and (cell_x, cell_z) != (-8, -2):
        dx = (dx - 31100.0 / 2.0) * 0.75
        dz = (dz - 5500.0 / 2.0) * 0.75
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


def _traffic_hotspots(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]]
) -> list[tuple[str, int, float, float]]:
    """返回落在欧洲示意图范围内的玩家热区：(城市, 估算车辆数, 经度, 纬度)。"""

    usable, counts, _, _, _ = _traffic_counts(live, cities)
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    hotspots: list[tuple[str, int, float, float]] = []
    for city_index, count in ranked:
        city = usable[city_index]
        position = _game_to_geo(ui._n(city.get("x")), ui._n(city.get("z")))
        if position is None:
            continue
        longitude, latitude = position
        if not (_MAP_WEST <= longitude <= _MAP_EAST and _MAP_SOUTH <= latitude <= _MAP_NORTH):
            continue
        name = ui._cut(city.get("name") or city.get("nameEn"), 18, "未知城市")
        hotspots.append((name, count, longitude, latitude))
    return hotspots


def _map_xy(longitude: float, latitude: float) -> tuple[float, float]:
    x = _MAP_LEFT + (longitude - _MAP_WEST) / (_MAP_EAST - _MAP_WEST) * _MAP_WIDTH
    y = _MAP_TOP + (_MAP_NORTH - latitude) / (_MAP_NORTH - _MAP_SOUTH) * _MAP_HEIGHT
    return x, y


@lru_cache(maxsize=1)
def _europe_map_asset() -> Image.Image:
    path = Path(__file__).with_name("assets") / "europe-map.png"
    try:
        with Image.open(path) as source:
            return source.convert("RGBA")
    except OSError as exc:
        raise CardRenderError("缺少欧洲底图素材，请重新安装完整的插件包") from exc


def _hotspot_style(count: int, peak: int) -> tuple[Color, int, int]:
    """车辆密度层级：颜色、实心点半径、外圈光晕半径。"""

    if count >= max(8, math.ceil(peak * 0.5)):
        return _JAM, 16, 43
    if count >= max(4, math.ceil(peak * 0.08)):
        return _EMBER, 11, 31
    if count >= 2:
        return _BRAND, 8, 23
    return _SPARSE, 4, 15


def _overlaps(first: tuple[int, int, int, int], second: tuple[int, int, int, int], gap: int = 0) -> bool:
    return not (
        first[2] + gap <= second[0]
        or second[2] + gap <= first[0]
        or first[3] + gap <= second[1]
        or second[3] + gap <= first[1]
    )


@lru_cache(maxsize=1)
def _label_offsets() -> tuple[tuple[int, int], ...]:
    """候选标签中心相对热区点的偏移，按距离从近到远排列。"""

    offsets = [(dx, dy) for dx in range(-420, 421, 6) for dy in range(-300, 301, 6)]
    offsets.sort(key=lambda item: (item[0] * item[0] + item[1] * item[1], abs(item[0]), abs(item[1])))
    return tuple(offsets)


def _draw_europe_hotspots(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    hotspots: Sequence[tuple[str, int, float, float]],
    vehicle_count: int,
) -> None:
    """在路况卡内绘制欧洲示意底图、车辆密度点、前三热区标签和在线车辆 HUD。"""

    map_image = _europe_map_asset()
    if map_image.size != (_MAP_WIDTH, _MAP_HEIGHT):
        raise CardRenderError("欧洲底图尺寸不匹配，请重新生成素材")
    image.paste(map_image, (_MAP_LEFT, _MAP_TOP), map_image)
    draw.rounded_rectangle(
        (_MAP_LEFT, _MAP_TOP, _MAP_RIGHT, _MAP_BOTTOM),
        radius=36,
        outline=_mix(_BORDER, _TEXT, 0.07),
        width=2,
    )

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    glow = ImageDraw.Draw(overlay, "RGBA")
    peak = max((count for _, count, _, _ in hotspots), default=1)
    points: list[tuple[str, int, float, float, Color, int]] = []
    for name, count, longitude, latitude in hotspots:
        x, y = _map_xy(longitude, latitude)
        color, radius, halo = _hotspot_style(count, peak)
        points.append((name, count, x, y, color, radius))
        glow.ellipse((x - halo, y - halo, x + halo, y + halo), fill=(*color, 25))
        glow.ellipse((x - radius - 7, y - radius - 7, x + radius + 7, y + radius + 7), fill=(*color, 46))

    left_hud = (96, 366, 383, 426)
    right_hud = (626, 366, 984, 426)
    for box in (left_hud, right_hud):
        glow.rounded_rectangle(box, radius=20, fill=(9, 12, 19, 233), outline=(255, 255, 255, 30), width=2)

    label_font = _font(24, True)
    bounds = (_MAP_LEFT + 16, _MAP_TOP + 16, _MAP_RIGHT - 16, _MAP_BOTTOM - 16)
    occupied: list[tuple[int, int, int, int]] = [left_hud, right_hud]
    blockers = [
        (round(x - radius - 4), round(y - radius - 4), round(x + radius + 4), round(y + radius + 4))
        for _, _, x, y, _, radius in points
    ]
    labels: list[tuple[tuple[int, int, int, int], int, str, int, str, Color]] = []
    for index in sorted(range(len(points)), key=lambda i: (-points[i][1], i))[:3]:
        name, count, x, y, color, radius = points[index]
        count_label = f"{ui.fmt_int(count)} 辆"
        name_width = int(draw.textlength(name, font=label_font))
        count_width = int(draw.textlength(count_label, font=label_font))
        label_width, label_height = name_width + count_width + 42, 46
        chosen = None
        for dx, dy in _label_offsets():
            left, top = round(x + dx - label_width / 2), round(y + dy - label_height / 2)
            box = (left, top, left + label_width, top + label_height)
            if not (box[0] >= bounds[0] and box[1] >= bounds[1] and box[2] <= bounds[2] and box[3] <= bounds[3]):
                continue
            if any(_overlaps(box, other, gap=7) for other in occupied):
                continue
            if any(
                _overlaps(box, blocker, gap=5) for marker_index, blocker in enumerate(blockers) if marker_index != index
            ):
                continue
            nearest_x, nearest_y = min(max(x, left), left + label_width), min(max(y, top), top + label_height)
            if math.hypot(nearest_x - x, nearest_y - y) < radius + 7:
                continue
            chosen = box
            break
        if chosen is None:
            continue
        occupied.append(chosen)
        labels.append((chosen, index, name, count, count_label, color))
        glow.rounded_rectangle(
            chosen,
            radius=15,
            fill=(9, 12, 19, 242),
            outline=(*color, 180),
            width=2,
        )

    if not points:
        empty_box = (WIDTH // 2 - 188, _MAP_BOTTOM - 60, WIDTH // 2 + 188, _MAP_BOTTOM - 22)
        glow.rounded_rectangle(empty_box, radius=19, fill=(9, 12, 19, 225), outline=(255, 255, 255, 24), width=2)

    image.paste(Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB"), (0, 0))
    crisp = ImageDraw.Draw(image)
    hud_y = (left_hud[1] + left_hud[3]) / 2
    hud_font = _font(24)
    _draw_centered_text(crisp, 120, hud_y, "在线车辆", hud_font, _mix(_MUTED, _TEXT, 0.15), horizontal="left")
    traffic_count = f"{ui.fmt_int(vehicle_count)} 辆"
    count_font = _fit_font(crisp, traffic_count, 140, start=32, minimum=22)
    _draw_centered_text(crisp, 363, hud_y, traffic_count, count_font, _BRAND, horizontal="right")

    legend_font = _font(22)
    legend = (("密集", _JAM), ("较多", _EMBER), ("一般", _BRAND), ("其他", _SPARSE))
    item_widths = [18 + crisp.textbbox((0, 0), label, font=legend_font, anchor="lt")[2] for label, _ in legend]
    spacing = max(12.0, (306 - sum(item_widths)) / (len(legend) - 1))
    group_width = sum(item_widths) + spacing * (len(legend) - 1)
    cursor = (right_hud[0] + right_hud[2]) / 2 - group_width / 2
    for (label, color), item_width in zip(legend, item_widths, strict=True):
        dot_left = round(cursor)
        crisp.ellipse((dot_left, round(hud_y) - 5, dot_left + 10, round(hud_y) + 5), fill=color)
        _draw_centered_text(crisp, cursor + 18, hud_y, label, legend_font, _mix(color, _TEXT, 0.42), horizontal="left")
        cursor += item_width + spacing

    for box, index, _, _, _, color in labels:
        _, _, x, y, _, radius = points[index]
        nearest_x, nearest_y = min(max(x, box[0]), box[2]), min(max(y, box[1]), box[3])
        distance = math.hypot(nearest_x - x, nearest_y - y)
        if distance <= radius + 10:
            continue
        unit_x, unit_y = (nearest_x - x) / distance, (nearest_y - y) / distance
        crisp.line(
            (
                round(x + unit_x * (radius + 2)),
                round(y + unit_y * (radius + 2)),
                round(nearest_x - unit_x * 2),
                round(nearest_y - unit_y * 2),
            ),
            fill=_mix(color, _BG_TOP, 0.12),
            width=2,
        )

    for _, _, x, y, color, radius in sorted(points, key=lambda item: item[1]):
        crisp.ellipse(
            (round(x - radius - 3), round(y - radius - 3), round(x + radius + 3), round(y + radius + 3)),
            fill=(7, 10, 16),
        )
        crisp.ellipse((round(x - radius), round(y - radius), round(x + radius), round(y + radius)), fill=color)
        if radius >= 11:
            shine = max(2, radius // 4)
            crisp.ellipse(
                (round(x - shine), round(y - shine), round(x + shine), round(y + shine)), fill=_mix(color, _TEXT, 0.5)
            )

    for box, _, name, _, count_label, color in labels:
        text_y = (box[1] + box[3]) / 2
        _draw_centered_text(crisp, box[0] + 16, text_y, name, label_font, _TEXT, horizontal="left")
        _draw_centered_text(
            crisp,
            box[2] - 16,
            text_y,
            count_label,
            label_font,
            _mix(color, _TEXT, 0.24),
            horizontal="right",
        )

    if not points:
        _draw_centered_text(
            crisp,
            WIDTH // 2,
            (empty_box[1] + empty_box[3]) / 2,
            "当前图示范围内暂无已映射车辆",
            _font(24),
            _MUTED,
        )


def render_traffic_card(
    live: Mapping[str, Any],
    cities: Sequence[Mapping[str, Any]],
    *,
    limit: int = 6,
    now_ms: int | None = None,
) -> bytes:
    """路况简报卡：欧洲底图叠加玩家车辆热区，并展示最近城市估算排行。"""

    server, vehicle_count, rows, sampled = _traffic_snapshot(live, cities, limit)
    hotspots = _traffic_hotspots(live, cities)
    row_height, list_top = 106, 968
    list_bottom = list_top + 52 + len(rows) * row_height
    sample_y = list_bottom + 30
    notice_top = list_bottom + 92
    notice_bottom = notice_top + 68
    height = notice_bottom + 64
    image, draw = _new_card(height)
    _draw_header(image, draw, "实时更新", _MINT)
    _draw_titles(draw, "路况简报", f"当前服务器 · {ui._cut(server, 30, '当前服务器')} · 车辆分布估算")

    _draw_europe_hotspots(image, draw, hotspots, vehicle_count)
    draw.text((MARGIN, 900), "热门城市排行", font=_font(35, True), fill=_TEXT)
    draw.text((WIDTH - MARGIN, 910), "按最近城市估算", font=_font(27), fill=_DIM, anchor="ra")
    _panel(draw, (MARGIN, list_top, WIDTH - MARGIN, list_bottom), radius=32, fill=_PANEL)

    top_count = max(count for _, count in rows)
    rows_start = list_top + 28
    bar_left, bar_right = 194, 968
    for index, (city, count) in enumerate(rows):
        top = rows_start + index * row_height
        if index == 0:
            bar_color: Color = _AMBER
            badge_fill: Color = _AMBER
            badge_text: Color = _BRAND_ON
        else:
            fraction = (index - 1) / max(1, len(rows) - 2)
            bar_color = _mix(_CYAN, _BLUE, fraction)
            badge_fill = _mix(_TRACK, bar_color, 0.24)
            badge_text = _mix(bar_color, _TEXT, 0.55)
        badge_center = (134, top + 43)
        draw.ellipse(
            (badge_center[0] - 26, badge_center[1] - 26, badge_center[0] + 26, badge_center[1] + 26),
            fill=badge_fill,
        )
        draw.text(badge_center, str(index + 1), font=_font(28, True), fill=badge_text, anchor="mm")

        count_label = f"{ui.fmt_int(count)} 辆"
        count_font = _font(36, True)
        draw.text((bar_right, top + 8), count_label, font=count_font, fill=bar_color, anchor="ra")
        reserved = int(draw.textlength(count_label, font=count_font)) + 28
        city_font = _font(38, True)
        draw.text(
            (bar_left - 1, top + 8),
            _fit(draw, city, city_font, bar_right - bar_left - reserved),
            font=city_font,
            fill=_TEXT,
        )
        bar_top, bar_bottom = top + 66, top + 84
        draw.rounded_rectangle((bar_left, bar_top, bar_right, bar_bottom), radius=9, fill=_TRACK)
        width = max(26, round((bar_right - bar_left) * count / top_count))
        draw.rounded_rectangle((bar_left, bar_top, bar_left + width, bar_bottom), radius=9, fill=bar_color)
        if width > 36:
            draw.ellipse(
                (bar_left + width - 24, bar_top + 3, bar_left + width - 6, bar_top + 15),
                fill=_mix(bar_color, _TEXT, 0.55),
            )

    age_text, _ = _age_label(now_ms, sampled)
    sample_text = f"采样于 {_timestamp(sampled)} · {age_text}"
    draw.ellipse((80, sample_y + 12, 94, sample_y + 26), fill=_AMBER)
    draw.text((110, sample_y), _fit(draw, sample_text, _font(29), 895), font=_font(29), fill=_MUTED)

    _panel(
        draw,
        (MARGIN, notice_top, WIDTH - MARGIN, notice_bottom),
        radius=24,
        fill=_mix(_PANEL_ALT, _BRAND, 0.06),
        outline=_mix(_BORDER, _BRAND, 0.22),
    )
    notice_text = "这是玩家位置分布，不代表道路拥堵或事故情况。"
    notice_font = _font(28)
    notice_width = draw.textbbox((0, 0), notice_text, font=notice_font, anchor="lt")[2]
    bar_width, bar_gap = 7, 20
    group_width = bar_width + bar_gap + notice_width
    group_left = round((WIDTH - group_width) / 2)
    notice_y = (notice_top + notice_bottom) / 2
    draw.rounded_rectangle(
        (group_left, round(notice_y) - 12, group_left + bar_width, round(notice_y) + 12),
        radius=3,
        fill=_BRAND_DEEP,
    )
    _draw_centered_text(
        draw,
        group_left + bar_width + bar_gap,
        notice_y,
        notice_text,
        notice_font,
        _mix(_MUTED, _TEXT, 0.25),
        horizontal="left",
    )
    return _png(image)


# --------------------------------------------------------------------------- location
def _find_truck(live: Mapping[str, Any], driver_id: int) -> Sequence[Any] | None:
    trucks = live.get("trucks") if isinstance(live, Mapping) else None
    if not isinstance(trucks, list):
        raise CardRenderError("在线车辆列表不可用")
    for truck in trucks:
        if isinstance(truck, Sequence) and not isinstance(truck, (str, bytes)) and len(truck) >= 4:
            if ui._int(truck[0], -1) == int(driver_id):
                return truck
    return None


def _display_name(name: str | None, driver_id: int) -> tuple[str, str]:
    clean = str(name or "").strip()
    if not clean:
        return f"司机 #{driver_id}", "驾"
    initial = next((char.upper() for char in clean if char.isalnum()), "驾")
    return clean, initial


def _identity_panel(draw: ImageDraw.ImageDraw, driver_id: int, name: str | None, *, online: bool) -> None:
    accent = _BRAND if online else _DIM
    _panel(draw, (MARGIN, 342, WIDTH - MARGIN, 544), radius=35)
    center_x, center_y, radius = 151, 443, 58
    draw.ellipse(
        (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
        fill=_mix(_PANEL, accent, 0.15),
        outline=_mix(_PANEL, accent, 0.45),
        width=3,
    )
    inner = radius - 12
    draw.ellipse(
        (center_x - inner, center_y - inner, center_x + inner, center_y + inner),
        fill=_mix(_PANEL_ALT, accent, 0.14),
    )
    display_name, initial = _display_name(name, driver_id)
    draw.text(
        (center_x, center_y - 2),
        initial,
        font=_font(50, True),
        fill=_mix(accent, _TEXT, 0.55),
        anchor="mm",
    )
    draw.text(
        (239, 370),
        _fit(draw, display_name, _font(50, True), 600),
        font=_font(50, True),
        fill=_TEXT if online else _mix(_TEXT, _MUTED, 0.32),
    )
    draw.text((241, 442), f"司机编号 #{int(driver_id)}", font=_font(31), fill=_MUTED)
    if online:
        draw.ellipse((875, 428, 891, 444), fill=_MINT)
        draw.text((905, 422), "正在公开", font=_font(29, True), fill=_mix(_MINT, _TEXT, 0.25))
    else:
        draw.text((WIDTH - 112, 422), "暂未公开", font=_font(29), fill=_DIM, anchor="ra")


def _draw_locator(draw: ImageDraw.ImageDraw, heading: float | None) -> None:
    left, top, right, bottom = 112, 612, 492, 992
    map_fill: Color = (13, 13, 16)  # --panel #0D0D10
    _panel(draw, (left, top, right, bottom), fill=map_fill, outline=_mix(_BORDER, _BRAND, 0.16), radius=30)
    center_x, center_y = (left + right) // 2, (top + bottom) // 2
    for delta in range(-152, 153, 38):
        draw.line((center_x + delta, top + 26, center_x + delta, bottom - 26), fill=(29, 29, 35), width=1)
        draw.line((left + 26, center_y + delta, right - 26, center_y + delta), fill=(29, 29, 35), width=1)

    # 呼应官方标识里的黄色公路：深灰路基配低亮度品牌黄中线，中央准星才代表公开坐标。
    roads = (
        (((left + 9, top + 112), (left + 70, top + 148), (left + 132, top + 128), (left + 195, top + 176)), 10),
        (
            (
                (right - 7, bottom - 94),
                (right - 68, bottom - 126),
                (right - 128, bottom - 104),
                (right - 203, bottom - 153),
            ),
            10,
        ),
        (((left + 65, bottom - 17), (left + 95, bottom - 70), (left + 123, bottom - 94)), 9),
    )
    for points, road_width in roads:
        draw.line(points, fill=(48, 48, 53), width=road_width, joint="curve")
        draw.line(points, fill=_mix(map_fill, _BRAND, 0.28), width=2, joint="curve")

    for radius in (137, 91):
        ring = _mix(map_fill, _BRAND, 0.25)
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius), outline=ring, width=2
        )
    crosshair = _mix(map_fill, _BRAND, 0.34)
    draw.line((center_x - 145, center_y, center_x + 145, center_y), fill=crosshair, width=2)
    draw.line((center_x, center_y - 145, center_x, center_y + 145), fill=crosshair, width=2)

    if heading is not None and math.isfinite(heading):
        direction_x, direction_y = math.cos(heading), math.sin(heading)
        length = 83.0
        end_x, end_y = center_x + direction_x * length, center_y + direction_y * length
        base_x, base_y = center_x + direction_x * (length - 24), center_y + direction_y * (length - 24)
        perp_x, perp_y = -direction_y, direction_x
        draw.polygon(
            [
                (end_x, end_y),
                (base_x + perp_x * 13, base_y + perp_y * 13),
                (base_x - perp_x * 13, base_y - perp_y * 13),
            ],
            fill=_AMBER,
        )
        draw.line((center_x, center_y, base_x + direction_x * 3, base_y + direction_y * 3), fill=_AMBER, width=6)
        draw.ellipse((center_x - 13, center_y - 13, center_x + 13, center_y + 13), fill=_AMBER)

    draw.ellipse((center_x - 25, center_y - 25, center_x + 25, center_y + 25), fill=_mix(map_fill, _AMBER, 0.22))
    draw.ellipse((center_x - 11, center_y - 11, center_x + 11, center_y + 11), fill=_mix(_AMBER, _TEXT, 0.3))
    draw.text((center_x, 1012), "位置示意图 · 非实景地图", font=_font(26), fill=_DIM, anchor="ma")


def _location_footer(draw: ImageDraw.ImageDraw, top: int) -> None:
    _panel(
        draw,
        (MARGIN, top, WIDTH - MARGIN, top + 74),
        radius=24,
        fill=_mix(_PANEL_ALT, _BRAND, 0.06),
        outline=_mix(_BORDER, _BRAND, 0.22),
    )
    _draw_centered_text(
        draw,
        WIDTH // 2,
        (top + top + 74) / 2,
        "位置来自公开在线车辆列表，仅代表查询瞬间。",
        _font(28),
        _mix(_MUTED, _TEXT, 0.25),
    )


def _render_location_missing(server: str, driver_id: int, name: str | None, pill_color: Color) -> bytes:
    image, draw = _new_card(1134)
    _draw_header(image, draw, "当前离线", pill_color)
    _draw_titles(draw, "司机实时位置", f"当前公开节点 · {ui._cut(server, 30, '当前服务器')}")
    _identity_panel(draw, driver_id, name, online=False)

    _panel(draw, (MARGIN, 574, WIDTH - MARGIN, 968), radius=34)
    center_x, center_y = WIDTH // 2, 654
    draw.ellipse(
        (center_x - 45, center_y - 45, center_x + 45, center_y + 45), fill=_PANEL_ALT, outline=_BORDER, width=3
    )
    draw.ellipse((center_x - 20, center_y - 20, center_x + 20, center_y + 20), outline=_DIM, width=3)
    draw.line((center_x - 9, center_y + 9, center_x + 9, center_y - 9), fill=_DIM, width=4)
    draw.text((center_x, 738), "未出现在当前公开车辆列表中", font=_font(42, True), fill=_TEXT, anchor="ma")
    draw.text((center_x, 815), "司机可能当前离线、位于其他节点，", font=_font(31), fill=_MUTED, anchor="ma")
    draw.text((center_x, 860), "或尚未公开实时位置。", font=_font(31), fill=_MUTED, anchor="ma")
    _location_footer(draw, 1022)
    return _png(image)


def render_location_card(
    live: Mapping[str, Any],
    driver_id: int,
    *,
    name: str | None = None,
    now_ms: int | None = None,
) -> bytes:
    """司机定位卡；未出现在公开列表中时仍给出明确的离线状态图片。"""

    server = str(live.get("server") or "当前服务器")
    truck = _find_truck(live, driver_id)
    if truck is None:
        return _render_location_missing(server, driver_id, name, _DIM)

    image, draw = _new_card(1420)
    _draw_header(image, draw, "位置已公开", _MINT)
    _draw_titles(draw, "司机实时位置", f"公开节点 · {ui._cut(server, 30, '当前服务器')}")
    _identity_panel(draw, driver_id, name, online=True)

    x_value, z_value, heading = ui._num(truck[1]), ui._num(truck[2]), ui._num(truck[3])
    _panel(draw, (MARGIN, 574, WIDTH - MARGIN, 1064), radius=34, fill=_PANEL_ALT)
    _draw_locator(draw, heading)
    right_x = 548
    draw.text((right_x, 614), "X 坐标", font=_font(28), fill=_MUTED)
    draw.text((right_x - 2, 646), ui.fmt_amount(x_value, 0), font=_font(62, True), fill=_TEXT)
    draw.text((right_x, 742), "Z 坐标", font=_font(28), fill=_MUTED)
    draw.text((right_x - 2, 774), ui.fmt_amount(z_value, 0), font=_font(62, True), fill=_TEXT)
    draw.text((right_x, 877), "朝向角", font=_font(28), fill=_MUTED)
    heading_text = f"{ui.fmt_amount(heading, 2)} rad" if heading is not None else "—"
    draw.text((right_x - 1, 909), heading_text, font=_font(45, True), fill=_AMBER)

    sampled = ui._num(live.get("ts"))
    age_text, age_color = _age_label(now_ms, sampled)
    _panel(draw, (MARGIN, 1088, WIDTH - MARGIN, 1256), radius=32)
    draw.text((112, 1113), "采样时间 · 北京时间", font=_font(29), fill=_MUTED)
    draw.text((112, 1156), _timestamp(sampled), font=_font(42, True), fill=_TEXT)
    draw.text((WIDTH - 112, 1113), "数据新鲜度", font=_font(29), fill=_MUTED, anchor="ra")
    draw.text((WIDTH - 112, 1150), age_text, font=_font(45, True), fill=age_color, anchor="ra")
    _location_footer(draw, 1284)
    return _png(image)


__all__ = ["CardRenderError", "render_location_card", "render_servers_card", "render_traffic_card"]
