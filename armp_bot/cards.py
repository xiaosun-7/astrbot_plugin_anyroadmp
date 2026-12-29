"""路况、司机位置与服务器状态的图片卡片。

这里只做数据展示：不绘制真实地图，也不推断游戏未公开的信息。Pillow 与中文字体
仅在真正渲染时加载；桌面端缺依赖或缺字体时由业务层自动退回同内容的文字卡片。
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

_BG_TOP: Color = (8, 15, 28)
_BG_BOTTOM: Color = (15, 28, 45)
_PANEL: Color = (19, 33, 54)
_PANEL_ALT: Color = (24, 41, 65)
_BORDER: Color = (40, 62, 92)
_TRACK: Color = (28, 45, 68)
_TEXT: Color = (242, 247, 252)
_MUTED: Color = (153, 173, 196)
_DIM: Color = (102, 125, 151)
_AMBER: Color = (255, 183, 88)
_CYAN: Color = (91, 210, 235)
_MINT: Color = (93, 223, 174)
_BLUE: Color = (137, 161, 255)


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


def _new_card(height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (WIDTH, height), _BG_TOP)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        draw.line((0, y, WIDTH, y), fill=_mix(_BG_TOP, _BG_BOTTOM, t))

    # 低对比度的暖色与冷色环境光，让深色背景有层次但不会干扰正文。
    overlay = Image.new("RGBA", (WIDTH, height), (0, 0, 0, 0))
    glow = ImageDraw.Draw(overlay)
    glow.ellipse((-330, -340, 520, 390), fill=(255, 166, 74, 30))
    glow.ellipse((WIDTH - 450, -420, WIDTH + 300, 390), fill=(69, 191, 225, 24))
    for row in range(4):
        for column in range(7):
            x = WIDTH - 318 + column * 27
            y = 176 + row * 27
            glow.ellipse((x, y, x + 4, y + 4), fill=(151, 190, 219, 44))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    return image, ImageDraw.Draw(image)


def _draw_header(draw: ImageDraw.ImageDraw, pill_label: str, pill_color: Color) -> None:
    """统一顶栏：路线标志、品牌与右侧状态胶囊。"""

    x, y, size = MARGIN, 66, 72
    draw.rounded_rectangle((x, y, x + size, y + size), radius=22, fill=_AMBER)
    dark = _BG_TOP
    draw.line(
        ((x + 19, y + 54), (x + 30, y + 38), (x + 41, y + 38), (x + 53, y + 18)), fill=dark, width=8, joint="curve"
    )
    draw.line(((x + 28, y + 51), (x + 36, y + 42)), fill=_AMBER, width=4, joint="curve")

    brand_x = MARGIN + size + 23
    brand_font = _font(34, True)
    draw.text((brand_x, 77), "AnyRoadMP", font=brand_font, fill=_TEXT)
    brand_width = draw.textlength("AnyRoadMP", font=brand_font)
    draw.text((brand_x + brand_width + 22, 84), "驾驶助手", font=_font(25), fill=_DIM)

    label_font = _font(26, True)
    label_width = draw.textlength(pill_label, font=label_font)
    pill_width = int(label_width + 66)
    left, top, right, bottom = WIDTH - MARGIN - pill_width, 69, WIDTH - MARGIN, 121
    draw.rounded_rectangle(
        (left, top, right, bottom),
        radius=26,
        fill=_mix(_PANEL, pill_color, 0.13),
        outline=_mix(_PANEL, pill_color, 0.42),
        width=2,
    )
    draw.ellipse((left + 24, 89, left + 36, 101), fill=pill_color)
    draw.text((left + 48, 83), pill_label, font=label_font, fill=_mix(pill_color, _TEXT, 0.6))


def _draw_titles(draw: ImageDraw.ImageDraw, title: str, subtitle: str) -> None:
    draw.text((MARGIN, 174), title, font=_font(65, True), fill=_TEXT)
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
    _draw_header(draw, "状态在线" if online else "全部离线", pill_color)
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
        draw.text((164, top + 81), server_id, font=id_font, fill=_MUTED)
        chip_x = 164 + int(draw.textlength(server_id, font=id_font)) + 22
        tags: list[tuple[str, Color]] = []
        if item.get("recommended"):
            tags.append(("推荐", _AMBER))
        region = ui.REGION_LABELS.get(str(item.get("region")), str(item.get("region") or ""))
        if region:
            tags.append((ui._cut(region, 8, ""), _CYAN))
        for label, color in tags:
            label_width = int(draw.textlength(label, font=tags_font))
            chip_width = label_width + 26
            if chip_x + chip_width > 830:
                break
            draw.rounded_rectangle(
                (chip_x, top + 78, chip_x + chip_width, top + 111),
                radius=17,
                fill=_mix(_PANEL, color, 0.17),
            )
            draw.text((chip_x + 13, top + 82), label, font=tags_font, fill=_mix(color, _TEXT, 0.38))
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
def _traffic_snapshot(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]], limit: int
) -> tuple[str, int, list[tuple[str, int]], float | None]:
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
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[: max(1, limit)]
    if not ranked:
        raise CardRenderError("在线车辆缺少有效坐标")
    rows = [
        (ui._cut(usable[city_index].get("name") or usable[city_index].get("nameEn"), 18, "未知城市"), count)
        for city_index, count in ranked
    ]
    return str(live.get("server") or "当前服务器"), len(trucks), rows, ui._num(live.get("ts"))


def render_traffic_card(
    live: Mapping[str, Any],
    cities: Sequence[Mapping[str, Any]],
    *,
    limit: int = 6,
    now_ms: int | None = None,
) -> bytes:
    """路况简报卡：严格展示车辆到最近城市的估算分布，不伪造拥堵数据。"""

    server, vehicle_count, rows, sampled = _traffic_snapshot(live, cities, limit)
    row_height, list_top = 106, 704
    list_bottom = list_top + 52 + len(rows) * row_height
    sample_y = list_bottom + 30
    notice_top = list_bottom + 92
    notice_bottom = notice_top + 68
    height = notice_bottom + 64
    image, draw = _new_card(height)
    _draw_header(draw, "实时更新", _MINT)
    _draw_titles(draw, "路况简报", f"当前服务器 · {ui._cut(server, 30, '当前服务器')} · 车辆分布估算")

    _panel(draw, (MARGIN, 342, WIDTH - MARGIN, 602), radius=36)
    draw.text((116, 377), "在线车辆", font=_font(30), fill=_MUTED)
    count_text = ui.fmt_int(vehicle_count)
    count_font = _fit_font(draw, count_text, 365, start=108, minimum=64)
    count_text = _fit(draw, count_text, count_font, 365)
    draw.text((111, 405), count_text, font=count_font, fill=_TEXT)
    unit_x = 112 + int(draw.textlength(count_text, font=count_font)) + 16
    draw.text((unit_x, 470), "辆", font=_font(42, True), fill=_AMBER)
    draw.text((116, 555), "正在公开节点行驶", font=_font(25), fill=_DIM)

    divider_x = 620
    draw.line((divider_x, 384, divider_x, 562), fill=_BORDER, width=2)
    right_x = 654
    draw.text((right_x, 377), "最热城市", font=_font(30), fill=_MUTED)
    top_city, top_count = rows[0]
    city_font = _font(46, True)
    draw.text((right_x - 1, 433), _fit(draw, top_city, city_font, 310), font=city_font, fill=_AMBER)
    draw.text((right_x + 1, 502), f"附近约 {top_count} 辆车", font=_font(29), fill=_mix(_MUTED, _TEXT, 0.25))

    draw.text((MARGIN, 640), "热门城市排行", font=_font(35, True), fill=_TEXT)
    draw.text((WIDTH - MARGIN, 650), "按最近城市估算", font=_font(27), fill=_DIM, anchor="ra")
    _panel(draw, (MARGIN, list_top, WIDTH - MARGIN, list_bottom), radius=32, fill=_PANEL)

    top_count = max(count for _, count in rows)
    rows_start = list_top + 28
    bar_left, bar_right = 194, 968
    for index, (city, count) in enumerate(rows):
        top = rows_start + index * row_height
        if index == 0:
            bar_color: Color = _AMBER
            badge_fill: Color = _AMBER
            badge_text: Color = (32, 35, 37)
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
        draw, (MARGIN, notice_top, WIDTH - MARGIN, notice_bottom), radius=24, fill=(16, 31, 50), outline=(32, 54, 81)
    )
    draw.rounded_rectangle((100, notice_top + 22, 107, notice_bottom - 22), radius=3, fill=_AMBER)
    draw.text(
        (130, notice_top + 19),
        "这是玩家位置分布，不代表道路拥堵或事故情况。",
        font=_font(28),
        fill=_mix(_MUTED, _TEXT, 0.25),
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
    accent = _CYAN if online else _DIM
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
    map_fill: Color = (10, 22, 39)
    _panel(draw, (left, top, right, bottom), fill=map_fill, outline=(35, 60, 91), radius=30)
    center_x, center_y = (left + right) // 2, (top + bottom) // 2
    for delta in range(-152, 153, 38):
        draw.line((center_x + delta, top + 26, center_x + delta, bottom - 26), fill=(18, 36, 58), width=1)
        draw.line((left + 26, center_y + delta, right - 26, center_y + delta), fill=(18, 36, 58), width=1)

    # 两条低对比度的装饰性道路曲线；中央准星与数值才代表公开坐标。
    draw.line(
        ((left + 9, top + 112), (left + 70, top + 148), (left + 132, top + 128), (left + 195, top + 176)),
        fill=(20, 42, 65),
        width=8,
        joint="curve",
    )
    draw.line(
        (
            (right - 7, bottom - 94),
            (right - 68, bottom - 126),
            (right - 128, bottom - 104),
            (right - 203, bottom - 153),
        ),
        fill=(20, 42, 65),
        width=8,
        joint="curve",
    )
    draw.line(
        ((left + 65, bottom - 17), (left + 95, bottom - 70), (left + 123, bottom - 94)),
        fill=(20, 42, 65),
        width=7,
        joint="curve",
    )

    for radius in (137, 91):
        ring = _mix(map_fill, _CYAN, 0.23)
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius), outline=ring, width=2
        )
    crosshair = _mix(map_fill, _CYAN, 0.32)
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
    _panel(draw, (MARGIN, top, WIDTH - MARGIN, top + 74), radius=24, fill=(16, 31, 50), outline=(32, 54, 81))
    draw.text(
        (WIDTH // 2, top + 36),
        "位置来自公开在线车辆列表，仅代表查询瞬间。",
        font=_font(28),
        fill=_mix(_MUTED, _TEXT, 0.25),
        anchor="mm",
    )


def _render_location_missing(server: str, driver_id: int, name: str | None, pill_color: Color) -> bytes:
    image, draw = _new_card(1134)
    _draw_header(draw, "当前离线", pill_color)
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
    _draw_header(draw, "位置已公开", _MINT)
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
