"""路况、司机位置与服务器状态的图片卡片。

路况卡以随包分发的金黄色欧洲路网为底图，用校准后的平面变换叠加车辆分布、
城市排行与采样时间；城市由公开车辆坐标按最近城市估算。Pillow 与中文字体仅在
真正渲染时加载，缺依赖或缺字体时由业务层自动退回同内容的文字卡片。
"""

from __future__ import annotations

import io
import json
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
from . import geo as _geo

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
_AMBER = _BRAND
_CYAN = _WARN
_MINT = _OK
_JAM: Color = (255, 111, 104)
_EMBER: Color = (255, 157, 92)
_CORAL: Color = (255, 139, 103)
_SPARSE: Color = (112, 196, 255)

# 路况卡底图：984 × 1093 的完整路网图。底图由 AnyRoadMP 公开矢量瓦片中的
# 道路整理为一套单色暖金路线，不含渡轮横杠、橙色路况或第三方标注。
# 状态栏放在地图上方，地图内部只叠放城市名称与实时分布。
_MAP_LEFT, _MAP_TOP, _MAP_WIDTH, _MAP_HEIGHT = 48, 436, 984, 1093
_MAP_RIGHT, _MAP_BOTTOM = _MAP_LEFT + _MAP_WIDTH, _MAP_TOP + _MAP_HEIGHT
_MAP_LON_MIN, _MAP_LON_MAX = -27.5, 35.0
_MAP_LAT_MIN, _MAP_LAT_MAX = 34.2, 72.1
_MAP_EDGE_INSET = 6.0
# 底图保留 984 × 1093 的原始校准画幅，绘制时等比缩小到面板中央。
# 左右各留 29 / 30、上下各留 33 像素的深蓝内边距，热点与路网
# 共用缩放后的矩形，避免只缩图片却把城市环留在旧坐标上。
_MAP_RENDER_SCALE = 0.94
_MAP_RENDER_WIDTH = round(_MAP_WIDTH * _MAP_RENDER_SCALE)
_MAP_RENDER_HEIGHT = round(_MAP_HEIGHT * _MAP_RENDER_SCALE)
_MAP_RENDER_LEFT = _MAP_LEFT + (_MAP_WIDTH - _MAP_RENDER_WIDTH) // 2
_MAP_RENDER_TOP = _MAP_TOP + (_MAP_HEIGHT - _MAP_RENDER_HEIGHT) // 2
_MAP_RENDER_RIGHT = _MAP_RENDER_LEFT + _MAP_RENDER_WIDTH
_MAP_RENDER_BOTTOM = _MAP_RENDER_TOP + _MAP_RENDER_HEIGHT
# 位置卡把全欧路网放在身份面板下方，沿用路况卡的同一套缩放底图与投影，
# 只把整幅地图下移，避免为了画玩家标记再维护第二套经纬度校准。
_LOCATION_MAP_SHIFT = 138
_LOCATION_MAP_TOP = _MAP_TOP + _LOCATION_MAP_SHIFT
_LOCATION_MAP_BOTTOM = _MAP_BOTTOM + _LOCATION_MAP_SHIFT
_LOCATION_MAP_RENDER_TOP = _MAP_RENDER_TOP + _LOCATION_MAP_SHIFT
_LOCATION_MAP_RENDER_BOTTOM = _MAP_RENDER_BOTTOM + _LOCATION_MAP_SHIFT
_LOCATION_CARD_HEIGHT = 2380
_LOCATION_MARKER_RADIUS = 27
# 可选完整地名图层的离线排版规格。较小字号把腾出的空间真正还给道路；
# 外框和文字都用同一套规格，避免求解时按一种框宽、绘制时又按另一种。
_CITY_LABEL_FONT_PX = 11
_CITY_LABEL_LINE_HEIGHT = 17
# 在线热点胶囊的几何规格：车辆数不再贴右缘，而是放进独立、居中的数量徽标。
_HOTSPOT_PILL_HEIGHT = 38
_HOTSPOT_PILL_PAD_LEFT = 15
_HOTSPOT_PILL_PAD_RIGHT = 10
_HOTSPOT_PILL_GAP = 10
_HOTSPOT_COUNT_PAD_X = 10
_HOTSPOT_COUNT_HEIGHT = 28


def _mercator_n(latitude: float) -> float:
    """Web Mercator 的南北向坐标；底图与城市点共用这一投影。"""

    return math.log(math.tan(math.pi / 4.0 + math.radians(latitude) / 2.0))


_MAP_MERC_NORTH = _mercator_n(_MAP_LAT_MAX)
_MAP_MERC_SOUTH = _mercator_n(_MAP_LAT_MIN)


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


def _ink_text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    """返回实际字形宽度（不含字体左右留白），供胶囊列宽与对齐计算。"""

    left, _top, right, _bottom = draw.textbbox((0, 0), text, font=font, anchor="lt")
    return right - left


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


def _draw_ink_centered_text(
    draw: ImageDraw.ImageDraw,
    center_x: float,
    center_y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Color,
    *,
    horizontal: str = "center",
) -> tuple[int, int, int, int]:
    """按最终栅格墨迹居中，返回含首尾像素的可见边界。

    ``textbbox`` 会带上行尾标点与字形留白；对于小字号状态文字和整行说明，
    这点差异足以让整组看起来偏左。这里与提示底栏一样读取字体掩码的真实
    边界，再按闭区间像素中心对齐。圆点等伴随图形可直接复用返回的边界。
    """

    mask_left, mask_top, mask_right, mask_bottom = font.getmask(text, mode="L").getbbox()
    ink_width, ink_height = mask_right - mask_left, mask_bottom - mask_top
    if horizontal == "left":
        ink_left = math.floor(center_x + 0.5)
    elif horizontal == "right":
        ink_left = math.floor(center_x - ink_width + 0.5)
    elif horizontal == "center":
        ink_left = math.floor(center_x - (ink_width - 1) / 2 + 0.5)
    else:
        raise ValueError(f"unknown horizontal alignment: {horizontal}")
    ink_top = math.floor(center_y - (ink_height - 1) / 2 + 0.5)
    draw.text((ink_left - mask_left, ink_top - mask_top), text, font=font, fill=fill, anchor="lt")
    return ink_left, ink_top, ink_left + ink_width - 1, ink_top + ink_height - 1


def _draw_notice_footer(
    draw: ImageDraw.ImageDraw,
    panel_box: tuple[int, int, int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    *,
    fill: Color,
    accent: Color,
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """在提示底栏内水平、垂直居中「竖条 + 文字」整组，返回两者的像素边界。

    不使用字体 advance width 或 ``textbbox`` 的排版外框：行尾句号的 advance
    远宽于实际墨迹，照外框居中会让整行肉眼偏左。这里从字体栅格掩码取真实
    墨迹大小，再把整组墨迹放进底栏中心的对称范围。返回值均为含首尾像素的
    闭区间，便于用实际渲染结果复核。
    """

    mask_left, mask_top, mask_right, mask_bottom = font.getmask(text, mode="L").getbbox()
    ink_width = mask_right - mask_left
    ink_height = mask_bottom - mask_top
    bar_width, bar_height, gap = 7, 19, 19
    group_width = bar_width + gap + ink_width
    center_x = (panel_box[0] + panel_box[2]) / 2
    center_y = (panel_box[1] + panel_box[3]) / 2

    # 闭区间 [left, left + width - 1] 的像素中心应与底栏中心重合，允许半像素取整。
    group_left = math.floor(center_x - (group_width - 1) / 2 + 0.5)
    bar_top = math.floor(center_y - (bar_height - 1) / 2 + 0.5)
    bar_box = (group_left, bar_top, group_left + bar_width - 1, bar_top + bar_height - 1)
    draw.rounded_rectangle(bar_box, radius=3, fill=accent)

    ink_left = group_left + bar_width + gap
    ink_top = math.floor(center_y - (ink_height - 1) / 2 + 0.5)
    draw.text((ink_left - mask_left, ink_top - mask_top), text, font=font, fill=fill, anchor="lt")
    text_box = (ink_left, ink_top, ink_left + ink_width - 1, ink_top + ink_height - 1)
    return bar_box, text_box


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
    """加载随插件分发的透明品牌图，并按目标高度等比缩放。"""

    path = Path(__file__).with_name("assets") / filename
    try:
        with Image.open(path) as source:
            logo = source.convert("RGBA")
    except OSError as exc:
        raise CardRenderError("缺少官方品牌素材，请重新安装完整的插件包") from exc
    width = max(1, round(logo.width * height / logo.height))
    return logo.resize((width, height), Image.Resampling.LANCZOS)


def _new_card(height: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = _card_background(height).copy()
    return image, ImageDraw.Draw(image)


@lru_cache(maxsize=4)
def _card_background(height: int) -> Image.Image:
    """同一高度的渐变底板只生成一次；每次绘制拿到独立副本，便于直接作画。"""

    image = Image.new("RGB", (WIDTH, height), _BG_TOP)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        draw.line((0, y, WIDTH, y), fill=_mix(_BG_TOP, _BG_BOTTOM, t))
    return image


def _draw_header(image: Image.Image, draw: ImageDraw.ImageDraw, pill_label: str, pill_color: Color) -> None:
    """统一顶栏：左侧为原品牌图标与直立字标，右侧状态胶囊按实际字形居中。"""

    logo = _brand_asset("armp-horizontal-upright.png", 82)
    logo_left = MARGIN - 8
    image.paste(logo, (logo_left, 61), logo)

    label_font = _font(25)
    mask_left, _mask_top, mask_right, _mask_bottom = label_font.getmask(pill_label, mode="L").getbbox()
    label_width = mask_right - mask_left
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
    _draw_ink_centered_text(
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
    # 2–3 级与 6 级的体积很接近，却省掉约五分之一的无损压缩耗时。
    image.save(buffer, format="PNG", compress_level=3)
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
_NON_CITY_IDS = frozenset({"anyroadmp"})  # 公开目录夹带的总部条目不是城市。


def _traffic_counts(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]]
) -> tuple[list[Mapping[str, Any]], dict[int, int]]:
    """把每辆公开车辆归到最近的有坐标城市；只用于决定展示哪些真实城市名。"""

    trucks = live.get("trucks") if isinstance(live, Mapping) else None
    if not isinstance(trucks, list) or not trucks:
        raise CardRenderError("当前没有在线车辆可供绘图")
    usable = [
        city
        for city in cities
        if isinstance(city, Mapping)
        # 目录同时收录了 Grand Utopia 等模组地图的同名空间；它们不属于
        # 标准欧洲图。若不排除，现实玩家的坐标会被错误归到几十万公里外的模组城市。
        and not city.get("map")
        and str(city.get("id") or "").strip().lower() not in _NON_CITY_IDS
        and ui._num(city.get("x")) is not None
        and ui._num(city.get("z")) is not None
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
    return usable, counts


_game_plane_offset = _geo.game_plane_offset
_game_to_geo = _geo.game_to_geo


def _traffic_hotspots(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]]
) -> list[tuple[str, int, float, float]]:
    """返回全欧图上可定位的城市：(城市, 估算车辆数, 卡面 x, 卡面 y)。

    有在线车辆的城市排在最前，其余城市保留零车辆并排在后面。默认绘制层只使用
    有人城市；完整地名层另行给零车辆城市绘制暖金小点与小字。
    """

    usable, counts = _traffic_counts(live, cities)
    if not usable:
        raise CardRenderError("城市列表缺少可用坐标")
    if not counts:
        raise CardRenderError("在线车辆缺少有效坐标")
    ranked = sorted(range(len(usable)), key=lambda index: (-counts.get(index, 0), index))
    hotspots: list[tuple[str, int, float, float]] = []
    for city_index in ranked:
        city = usable[city_index]
        count = counts.get(city_index, 0)
        position = _map_xy(ui._n(city.get("x")), ui._n(city.get("z")))
        if position is None:
            continue
        x, y = position
        if not (
            _MAP_RENDER_LEFT + _MAP_EDGE_INSET <= x <= _MAP_RENDER_RIGHT - _MAP_EDGE_INSET
            and _MAP_RENDER_TOP + _MAP_EDGE_INSET <= y <= _MAP_RENDER_BOTTOM - _MAP_EDGE_INSET
        ):
            continue
        name = ui._cut(city.get("name") or city.get("nameEn"), 18, "未知城市")
        hotspots.append((name, count, x, y))
    return hotspots


def _map_xy(x: float, z: float) -> tuple[float, float] | None:
    """把游戏坐标投影为与全欧道路底图一致的 Web Mercator 像素坐标。"""

    if not (isinstance(x, (int, float)) and isinstance(z, (int, float))):
        return None
    x, z = float(x), float(z)
    if not (math.isfinite(x) and math.isfinite(z)):
        return None
    geo = _game_to_geo(x, z)
    if geo is None:
        return None
    longitude, latitude = geo
    try:
        north = _mercator_n(latitude)
    except (OverflowError, ValueError):
        return None
    pixel_x = _MAP_RENDER_LEFT + (longitude - _MAP_LON_MIN) / (_MAP_LON_MAX - _MAP_LON_MIN) * _MAP_RENDER_WIDTH
    pixel_y = _MAP_RENDER_TOP + (_MAP_MERC_NORTH - north) / (_MAP_MERC_NORTH - _MAP_MERC_SOUTH) * _MAP_RENDER_HEIGHT
    if not (math.isfinite(pixel_x) and math.isfinite(pixel_y)):
        return None
    return pixel_x, pixel_y


def _location_map_point(x: float, z: float) -> tuple[float, float] | None:
    """返回司机在位置卡地图上的像素锚点；不在全欧画幅内时不钳到边缘冒充位置。"""

    projected = _map_xy(x, z)
    if projected is None:
        return None
    pixel_x, pixel_y = projected[0], projected[1] + _LOCATION_MAP_SHIFT
    margin = _LOCATION_MARKER_RADIUS
    if not (
        _MAP_RENDER_LEFT + margin <= pixel_x <= _MAP_RENDER_RIGHT - margin
        and _LOCATION_MAP_RENDER_TOP + margin <= pixel_y <= _LOCATION_MAP_RENDER_BOTTOM - margin
    ):
        return None
    return pixel_x, pixel_y


@lru_cache(maxsize=1)
def _europe_map_asset() -> Image.Image:
    path = Path(__file__).with_name("assets") / "europe-map.png"
    try:
        with Image.open(path) as source:
            return source.convert("RGBA")
    except OSError as exc:
        raise CardRenderError("缺少欧洲底图素材，请重新安装完整的插件包") from exc


@lru_cache(maxsize=1)
def _europe_map_for_card() -> Image.Image:
    """返回缩小后的透明底图；原始素材保持不变，便于独立校准和复用。"""

    return _europe_map_asset().resize((_MAP_RENDER_WIDTH, _MAP_RENDER_HEIGHT), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _city_label_layout() -> dict[str, tuple[int, int, int, int]]:
    """返回离线求解的全部城市小字坐标，键为城市名，值为避让后的文字外框。

    386 个地名同时出现在缩小后的 880×1027 路网上，逐个就近贪心会让后放置的
    名字被先放置的名字推远或叠在一起。素材由独立的退火排布实验求出：11 号
    小字的常规在线分布下标签两两不重叠、标签避开在线热点，同时尽量贴近各自
    锚点；外框按该字形的真实宽度留出 4 像素余量，线高 17 像素。
    运行时不依赖求解器；官网若增加新城市，绘制函数会为它单独留出兜底位置。
    """

    path = Path(__file__).with_name("assets") / "city-label-layout.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        boxes = {
            str(name): (int(box[0]), int(box[1]), int(box[2]), int(box[3])) for name, box in payload["boxes"].items()
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return boxes


def _overlaps(first: tuple[int, int, int, int], second: tuple[int, int, int, int], gap: int = 0) -> bool:
    return not (
        first[2] + gap <= second[0]
        or second[2] + gap <= first[0]
        or first[3] + gap <= second[1]
        or second[3] + gap <= first[1]
    )


@lru_cache(maxsize=1)
def _label_offsets() -> tuple[tuple[int, int], ...]:
    """城市标签相对热点的候选位置，从最近处向四周展开，尽量贴近对应定位环。"""

    # 4 px 网格能在缩图后的伊比利亚等密集区找到足够空隙；6 px 网格会让
    # 最末尾的两个标签失去合法位置。步长再小反而会因贪心碎片化而失败。
    offsets = [(dx, dy) for dx in range(-444, 445, 4) for dy in range(-360, 361, 4)]
    offsets.sort(key=lambda item: (item[0] * item[0] + item[1] * item[1], abs(item[0]), abs(item[1]), item[1]))
    return tuple(offsets)


def _hotspot_style(count: int, peak: int) -> tuple[Color, int, int]:
    """按估算车辆数返回（颜色，定位环半径，外圈光晕半径）。阈值只用于图片分级。"""

    peak = max(1, peak)
    if count >= max(8, math.ceil(peak * 0.5)):
        return _JAM, 16, 43
    if count >= max(4, math.ceil(peak * 0.08)):
        return _EMBER, 11, 31
    if count >= 2:
        return _BRAND, 8, 23
    return _SPARSE, 4, 15


def _draw_europe_hud(draw: ImageDraw.ImageDraw, vehicle_count: int) -> None:
    """地图上方的两块状态栏：左侧车辆总数，右侧四级密度图例。"""

    left_hud = (96, 365, 383, 425)
    right_hud = (626, 365, 984, 425)
    for hud in (left_hud, right_hud):
        draw.rounded_rectangle(hud, radius=20, fill=(10, 15, 24), outline=(48, 59, 73), width=2)
    hud_center_y = (left_hud[1] + left_hud[3]) / 2
    _draw_centered_text(draw, 122, hud_center_y, "在线车辆", _font(24), _mix(_MUTED, _TEXT, 0.18), horizontal="left")
    count_text = f"{ui.fmt_int(vehicle_count)} 辆"
    count_font = _fit_font(draw, count_text, 142, start=34, minimum=22)
    count_text = _fit(draw, count_text, count_font, 142)
    _draw_centered_text(draw, 360, hud_center_y, count_text, count_font, _BRAND, horizontal="right")

    legend_font = _font(22)
    legend = (("密集", _JAM), ("较多", _EMBER), ("一般", _BRAND), ("其他", _SPARSE))
    widths = [18 + math.ceil(draw.textlength(label, font=legend_font)) for label, _ in legend]
    spacing = max(10, (306 - sum(widths)) / (len(legend) - 1))
    cursor = (right_hud[0] + right_hud[2]) / 2 - (sum(widths) + spacing * (len(legend) - 1)) / 2
    for (label, color), item_width in zip(legend, widths, strict=True):
        draw.ellipse((round(cursor), round(hud_center_y - 6), round(cursor + 12), round(hud_center_y + 6)), fill=color)
        _draw_centered_text(
            draw,
            cursor + 19,
            hud_center_y,
            label,
            legend_font,
            _mix(color, _TEXT, 0.46),
            horizontal="left",
        )
        cursor += item_width + spacing


def _place_hotspot_pills(
    markers: Sequence[tuple[str, int, float, float, Color, int]],
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
) -> list[tuple[str, int, float, float, Color, int, int, int, int]]:
    """为有人城市就近放置胶囊；编号、边框和文字均避开其他热点与已放标签。"""

    margin = 12
    left_bound, top_bound = _MAP_RENDER_LEFT + margin, _MAP_RENDER_TOP + margin
    right_bound, bottom_bound = _MAP_RENDER_RIGHT - margin, _MAP_RENDER_BOTTOM - margin
    blockers = [
        (
            round(x - radius - 6),
            round(y - radius - 6),
            round(x + radius + 6),
            round(y + radius + 6),
        )
        for _name, _count, x, y, _color, radius in markers
    ]
    placed: list[tuple[int, int, int, int]] = []
    result: list[tuple[str, int, float, float, Color, int, int, int, int]] = []
    for name, count, x, y, color, radius in sorted(markers, key=lambda item: (-item[1], item[0])):
        count_text = f"{count} 辆"
        name_width = _ink_text_width(draw, name, font)
        count_width = _ink_text_width(draw, count_text, font)
        badge_width = count_width + _HOTSPOT_COUNT_PAD_X * 2
        width = max(
            92,
            _HOTSPOT_PILL_PAD_LEFT + name_width + _HOTSPOT_PILL_GAP + badge_width + _HOTSPOT_PILL_PAD_RIGHT,
        )
        height = _HOTSPOT_PILL_HEIGHT
        chosen: tuple[int, int, int, int] | None = None
        for dx, dy in _label_offsets():
            left = round(x + dx - width / 2)
            top = round(y + dy - height / 2)
            box = (left, top, left + width, top + height)
            if left < left_bound or top < top_bound or box[2] > right_bound or box[3] > bottom_bound:
                continue
            if any(_overlaps(box, other, 4) for other in placed):
                continue
            if any(_overlaps(box, other, 1) for other in blockers):
                continue
            chosen = box
            break
        if chosen is None:
            # 极端拥挤时仍保留标签：贴右上方并钳制在面板内，后画的热点可覆盖邻接文字。
            left = min(max(round(x + radius + 12), left_bound), right_bound - width)
            top = min(max(round(y - height - radius - 8), top_bound), bottom_bound - height)
            chosen = (left, top, left + width, top + height)
        placed.append(chosen)
        result.append((name, count, x, y, color, radius, *chosen))
    return result


def _draw_europe_hotspots(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    hotspots: Sequence[tuple[str, int, float, float]],
    vehicle_count: int,
    *,
    all_labels: bool = False,
) -> None:
    """绘制全欧路网与车辆分布；默认只画在线热点，按需打开完整地名图层。"""

    panel_box = (_MAP_LEFT, _MAP_TOP, _MAP_RIGHT, _MAP_BOTTOM)
    if image.width < _MAP_RIGHT or image.height < _MAP_BOTTOM:
        raise CardRenderError("路况卡片高度不足以容纳欧洲地图")
    draw.rounded_rectangle(panel_box, radius=36, fill=(12, 19, 29), outline=_BORDER, width=2)
    basemap = _europe_map_for_card()
    image.paste(basemap, (_MAP_RENDER_LEFT, _MAP_RENDER_TOP), basemap)
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    glow = ImageDraw.Draw(overlay)
    markers: list[tuple[str, int, float, float, Color, int]] = []
    peak = max((count for _, count, _, _ in hotspots), default=1)
    for name, count, x, y in hotspots:
        if count <= 0:
            continue
        color, radius, halo = _hotspot_style(count, peak)
        # 先画以真实坐标为中心的同心光晕，后续再用准星环标出同一个锚点。
        center_x, center_y = round(x), round(y)
        glow.ellipse(
            (center_x - halo, center_y - halo, center_x + halo, center_y + halo),
            fill=(*color, 25),
        )
        glow.ellipse(
            (center_x - radius - 10, center_y - radius - 10, center_x + radius + 10, center_y + radius + 10),
            fill=(*color, 46),
        )
        markers.append((name, count, x, y, color, radius))

    image.paste(Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB"), (0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(panel_box, radius=36, outline=_BORDER, width=2)

    bounds_left, bounds_right = _MAP_LEFT + 10, _MAP_RIGHT - 10
    # 状态栏移到了地图外；地图内每一处都留给底图和标注。
    crisp = draw
    # 定位环先画、文字后画。此前用实心大圆加偏左上高光，既盖住城市所在的道路，
    # 又让高光看起来像另一个圆心，容易被误读成热点错位。现在改成同心准星：
    # 外圈只描边、不遮住路网；中央的小亮点与所有圆环共用同一个真实坐标圆心。
    for _, _count, x, y, color, radius in sorted(markers, key=lambda item: item[1]):
        center_x, center_y = round(x), round(y)
        ring_radius = max(5, radius)
        # 深色外沿把彩环与暖金道路隔开；内圈留空，让底下的道路和路口保持可见。
        crisp.ellipse(
            (
                center_x - ring_radius - 2,
                center_y - ring_radius - 2,
                center_x + ring_radius + 2,
                center_y + ring_radius + 2,
            ),
            outline=(7, 11, 19),
            width=4,
        )
        crisp.ellipse(
            (center_x - ring_radius, center_y - ring_radius, center_x + ring_radius, center_y + ring_radius),
            outline=color,
            width=3,
        )
        # 真正的锚点：居中的小点不做任何偏移，等级较高时略大，仍不遮住整条道路。
        core_radius = 3 if radius >= 8 else 2
        crisp.ellipse(
            (
                center_x - core_radius - 1,
                center_y - core_radius - 1,
                center_x + core_radius + 1,
                center_y + core_radius + 1,
            ),
            fill=(7, 11, 19),
        )
        crisp.ellipse(
            (center_x - core_radius, center_y - core_radius, center_x + core_radius, center_y + core_radius),
            fill=_mix(color, _TEXT, 0.78),
        )

    # 默认视图：只画有人城市的定位环和「名称 + 车辆数」胶囊，保留底图与必要引导线；
    # 胶囊按真实字宽就近避让，不叠加全图小字。
    if not all_labels:
        pill_font = _font(23)
        pills = _place_hotspot_pills(markers, draw, pill_font)
        # 先画引线、再画胶囊，让最靠后的字始终压在底图和道路上方。
        for _name, _count, x, y, color, _radius, left, top, right, bottom, *_ in pills:
            end_x = min(max(x, left), right)
            end_y = min(max(y, top), bottom)
            line_color = _mix((12, 19, 29), color, 0.54)
            draw.line((round(x), round(y), round(end_x), round(end_y)), fill=line_color, width=2)
        for name, count, _x, _y, color, _radius, left, top, right, bottom in pills:
            pill_box = (left, top, right, bottom)
            draw.rounded_rectangle(
                pill_box,
                radius=19,
                fill=_mix((12, 19, 29), color, 0.10),
                outline=_mix((30, 42, 57), color, 0.62),
                width=2,
            )
            center_y = (top + bottom) / 2
            # 城市名从左侧墨迹边缘起排；车辆数放进单独的圆角徽标，整组
            # 在徽标内水平、垂直居中。此前数量贴外框右缘对齐，视觉上像
            # 被推到胶囊右侧；独立徽标同时提供清楚的“名称—数量”层次。
            _draw_centered_text(
                draw,
                left + _HOTSPOT_PILL_PAD_LEFT,
                center_y,
                name,
                pill_font,
                _TEXT,
                horizontal="left",
            )
            count_text = f"{count} 辆"
            badge_width = _ink_text_width(draw, count_text, pill_font) + _HOTSPOT_COUNT_PAD_X * 2
            badge_right = right - _HOTSPOT_PILL_PAD_RIGHT
            badge_left = badge_right - badge_width
            badge_box = (badge_left, top + 5, badge_right, bottom - 5)
            draw.rounded_rectangle(
                badge_box,
                radius=14,
                # 实色徽标在手机缩略尺寸下仍能看清边界，深色数字与四档底色
                # 的对比度最低约 6.87:1；不让数量看上去仍是浮在外框右缘的文字。
                fill=color,
                outline=_mix(color, _TEXT, 0.28),
                width=1,
            )
            _draw_centered_text(
                draw,
                (badge_left + badge_right) / 2,
                center_y,
                count_text,
                pill_font,
                _mix(_BG_TOP, color, 0.06),
                horizontal="center",
            )
        _draw_europe_hud(crisp, vehicle_count)
        return

    # 可选的完整地名视图：使用离线求解的静态坐标，386 个地名在常规在线分布下
    # 互不重叠。由于本图城市密集，引线可能较长，适合在大屏放大查看。
    small_font = _font(_CITY_LABEL_FONT_PX)
    layout = _city_label_layout()
    active_colors = {name: color for name, _count, _x, _y, color, _radius in markers}
    labels: list[tuple[str, int, int, int, int, int, int, Color]] = []
    for name, _count, x, y in hotspots:
        box = layout.get(name)
        if box is None:
            # 官网若新增了尚未收录到版本内的城市：仍要标出来，贴在城市右侧的空位。
            left = int(min(max(round(x + 8), bounds_left), bounds_right - 24))
            top = round(y - _CITY_LABEL_LINE_HEIGHT / 2)
            box = (
                left,
                top,
                left + math.ceil(draw.textlength(name, font=small_font)) + 4,
                top + _CITY_LABEL_LINE_HEIGHT,
            )
        left, top, right, bottom = box
        color = active_colors.get(name)
        fill = _mix(color, _TEXT, 0.42) if color is not None else (202, 211, 223)
        labels.append((name, x, y, left, top, right, bottom, fill))

    # 细引线连接锚点与文字框；使用低对比蓝灰，像地图注记而不抢路网与热点。
    for _name, x, y, left, top, right, bottom, _fill in labels:
        if left - 2 <= x <= right + 2 and top - 2 <= y <= bottom + 2:
            continue
        end_x = min(max(x, left), right)
        end_y = min(max(y, top), bottom)
        draw.line((round(x), round(y), round(end_x), round(end_y)), fill=(91, 111, 137), width=1)

    # 无人城市用暖金小实心点；有人城市已画好热度定位环。文字统一为深色描边的小字。
    for _name, count, x, y in hotspots:
        if count <= 0:
            draw.ellipse((round(x - 2.2), round(y - 2.2), round(x + 2.2), round(y + 2.2)), fill=(245, 205, 112))
    for name, _x, _y, left, top, _right, bottom, fill in labels:
        draw.text(
            (left + 2, (top + bottom) // 2),
            name,
            font=small_font,
            fill=fill,
            anchor="lm",
            stroke_width=2,
            stroke_fill=(8, 13, 22),
        )
    _draw_europe_hud(crisp, vehicle_count)


def _traffic_snapshot(
    live: Mapping[str, Any], cities: Sequence[Mapping[str, Any]], limit: int
) -> tuple[str, int, list[tuple[str, int]], float | None]:
    """整理排行所需的服务器名、全部车辆数、前 N 个城市与采样时间。"""

    usable, counts = _traffic_counts(live, cities)
    if not counts:
        raise CardRenderError("在线车辆缺少有效坐标")
    trucks = live.get("trucks")
    total = len(trucks) if isinstance(trucks, list) else 0
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    rows = [
        (ui._cut(usable[index].get("name") or usable[index].get("nameEn"), 18, "未知城市"), count)
        for index, count in ranked[: max(1, limit)]
    ]
    server = ui._cut(live.get("server"), 30, "当前服务器")
    return server, total, rows, ui._num(live.get("ts"))


def _draw_traffic_rankings(
    draw: ImageDraw.ImageDraw, rows: Sequence[tuple[str, int]], panel_top: int, slots: int = 6
) -> int:
    """绘制渐变色条排行面板，返回面板底边；固定槽位让少量城市时底部仍整齐。"""

    row_height, padding = 106, 16
    panel_bottom = panel_top + padding * 2 + max(len(rows), slots) * row_height - 2
    _panel(draw, (MARGIN, panel_top, WIDTH - MARGIN, panel_bottom), radius=32)
    if not rows:
        _draw_centered_text(draw, WIDTH // 2, (panel_top + panel_bottom) / 2, "暂无城市排行", _font(30), _MUTED)
        return panel_bottom

    top_count = max(1, rows[0][1])
    bar_left, bar_right = 194, 968
    for index, (name, count) in enumerate(rows):
        top = panel_top + padding + index * row_height
        badge_y = top + 40
        row_color: Color = _AMBER if index == 0 else _mix(_WARN, _CORAL, (index - 1) / max(1, len(rows) - 2))
        badge_fill = _BRAND if index == 0 else _mix(_TRACK, row_color, 0.24)
        badge_text = _BRAND_ON if index == 0 else _mix(row_color, _TEXT, 0.55)
        draw.ellipse((108, badge_y - 26, 160, badge_y + 26), fill=badge_fill)
        _draw_centered_text(draw, 134, badge_y, str(index + 1), _font(28, True), badge_text)

        count_label = f"{ui.fmt_int(count)} 辆"
        count_font = _font(36, True)
        count_width = math.ceil(draw.textlength(count_label, font=count_font))
        draw.text((bar_right, top + 8), count_label, font=count_font, fill=_mix(row_color, _TEXT, 0.3), anchor="ra")
        name_font = _font(38, True)
        city_width = max(80, bar_right - bar_left - count_width - 28)
        draw.text((bar_left, top + 8), _fit(draw, name, name_font, city_width), font=name_font, fill=_TEXT)

        bar_top, bar_bottom = top + 64, top + 82
        draw.rounded_rectangle((bar_left, bar_top, bar_right, bar_bottom), radius=9, fill=_TRACK)
        fill_width = max(26, round((bar_right - bar_left) * count / top_count))
        draw.rounded_rectangle((bar_left, bar_top, bar_left + fill_width, bar_bottom), radius=9, fill=row_color)
        if fill_width > 38:
            draw.rounded_rectangle(
                (bar_left + 10, bar_top + 3, bar_left + fill_width - 10, bar_top + 6),
                radius=2,
                fill=_mix(row_color, _TEXT, 0.36),
            )
    return panel_bottom


_TRAFFIC_CARD_HEIGHT = 2547
_TRAFFIC_RANK_PANEL_TOP = 1688


def render_traffic_card(
    live: Mapping[str, Any],
    cities: Sequence[Mapping[str, Any]],
    *,
    limit: int = 6,
    now_ms: int | None = None,
    all_labels: bool = False,
) -> bytes:
    """返回完整路况卡：实时车辆分布、城市排行、采样时间与口径提示。

    ``all_labels=False`` 时只标注有在线车辆的城市；设为真时叠加完整城市地名层。
    """

    row_limit = min(max(1, limit), 6)
    server, vehicle_count, rows, sampled = _traffic_snapshot(live, cities, row_limit)
    hotspots = _traffic_hotspots(live, cities)
    map_image = _europe_map_asset()
    if map_image.size != (_MAP_WIDTH, _MAP_HEIGHT):
        raise CardRenderError("欧洲底图尺寸不匹配，请重新生成素材")

    image, draw = _new_card(_TRAFFIC_CARD_HEIGHT)
    _draw_header(image, draw, "实时更新", _MINT)
    _draw_titles(draw, "路况简报", f"当前服务器 · {server} · 车辆分布估算")
    _draw_europe_hotspots(image, draw, hotspots, vehicle_count, all_labels=all_labels)

    # 地图下方恢复完整榜单、采样行与口径提示；整体高度固定，便于各客户端缓存预览。
    draw = ImageDraw.Draw(image)
    draw.text((MARGIN, 1620), "热门城市排行", font=_font(36, True), fill=_TEXT)
    draw.text((WIDTH - MARGIN, 1629), "按最近城市估算", font=_font(27), fill=_DIM, anchor="ra")
    panel_bottom = _draw_traffic_rankings(draw, rows, _TRAFFIC_RANK_PANEL_TOP, slots=row_limit)

    sample_y = panel_bottom + 22
    age_text, _ = _age_label(now_ms if now_ms is not None else time.time() * 1000, sampled)
    sample_text = f"采样于 {_timestamp(sampled)} · {age_text}"
    draw.ellipse((82, sample_y + 11, 94, sample_y + 23), fill=_AMBER)
    draw.text((110, sample_y), _fit(draw, sample_text, _font(29), 888), font=_font(29), fill=_MUTED)

    notice_top = max(sample_y + 48, _TRAFFIC_CARD_HEIGHT - 132)
    notice_bottom = notice_top + 58
    _panel(
        draw,
        (MARGIN, notice_top, WIDTH - MARGIN, notice_bottom),
        fill=_mix(_PANEL_ALT, _BRAND, 0.055),
        outline=_mix(_BORDER, _BRAND, 0.24),
        radius=24,
    )
    notice = "这是玩家位置分布，不代表道路拥堵或事故情况。"
    _draw_notice_footer(
        draw,
        (MARGIN, notice_top, WIDTH - MARGIN, notice_bottom),
        notice,
        _font(28),
        fill=_mix(_MUTED, _TEXT, 0.28),
        accent=_BRAND_DEEP,
    )
    return _png(image)


def _display_name(name: str | None, driver_id: int) -> tuple[str, str]:
    clean = str(name or "").strip()
    if not clean:
        return f"司机 #{driver_id}", "驾"
    initial = next((char.upper() for char in clean if char.isalnum()), "驾")
    return clean, initial


def _identity_panel(
    draw: ImageDraw.ImageDraw,
    driver_id: int,
    name: str | None,
    *,
    online: bool | None,
    driver_number: int | None = None,
) -> None:
    is_online = online is True
    accent = _MINT if is_online else (_AMBER if online is None else _DIM)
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
        fill=_TEXT if is_online else _mix(_TEXT, _MUTED, 0.32),
    )
    shown_number = int(driver_id if driver_number is None else driver_number)
    draw.text((241, 442), f"司机编号 #{shown_number}", font=_font(31), fill=_MUTED)
    if online is None:
        status_label, status_color = "状态待确认", _mix(_AMBER, _MUTED, 0.3)
    elif is_online:
        status_label, status_color = "当前在线", _mix(_MINT, _TEXT, 0.25)
    else:
        status_label, status_color = "当前离线", _DIM
    status_x = WIDTH - MARGIN - 38
    # 状态是辅助信息，统一用常规字重；在线圆点与文字共用同一个栅格中线。
    status_font = _font(29)
    status_box = _draw_ink_centered_text(
        draw,
        status_x,
        center_y,
        status_label,
        status_font,
        status_color,
        horizontal="right",
    )
    if is_online:
        dot_x = status_box[0] - 13 - 8
        draw.ellipse((dot_x - 8, center_y - 8, dot_x + 8, center_y + 8), fill=_MINT)


def _location_subtitle(view: Mapping[str, Any]) -> str:
    server = str(view.get("server") or "").strip()
    return f"官方开放接口 · {ui._cut(server, 28, '实时状态')}" if server else "官方开放接口 · 实时公开位置"


def _draw_location_map(image: Image.Image, x: float, z: float) -> tuple[int, int] | None:
    """把司机坐标画在全欧路网上的真实投影点；标记、光晕与矩阵共用同一锚点。"""

    panel_box = (_MAP_LEFT, _LOCATION_MAP_TOP, _MAP_RIGHT, _LOCATION_MAP_BOTTOM)
    if image.width < _MAP_RIGHT or image.height < _LOCATION_MAP_RENDER_BOTTOM:
        raise CardRenderError("位置卡片高度不足以容纳欧洲地图")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(panel_box, radius=36, fill=(12, 19, 29), outline=_BORDER, width=2)
    basemap = _europe_map_for_card()
    image.paste(basemap, (_MAP_RENDER_LEFT, _LOCATION_MAP_RENDER_TOP), basemap)

    point = _location_map_point(x, z)
    if point is None:
        warning = "坐标超出全欧底图显示范围"
        font = _font(29, True)
        text_width = _ink_text_width(draw, warning, font)
        notice_width = text_width + 64
        left = (WIDTH - notice_width) // 2
        top = _LOCATION_MAP_TOP + 68
        draw.rounded_rectangle(
            (left, top, left + notice_width, top + 54),
            radius=27,
            fill=_mix((19, 19, 24), _WARN, 0.12),
            outline=_mix(_BORDER, _WARN, 0.6),
            width=2,
        )
        _draw_centered_text(draw, WIDTH / 2, top + 27, warning, font, _mix(_WARN, _TEXT, 0.45))
        draw.rounded_rectangle(panel_box, radius=36, outline=_BORDER, width=2)
        return None

    center_x, center_y = round(point[0]), round(point[1])
    # 光晕用半透明叠加，不替换底图像素；同心圆与下方实心定位点都以同一锚点为圆心。
    # 只混合标记附近的小块区域，避免每张卡都转换整幅 1080×2380 图像。
    glow_radius = 64
    overlay_size = glow_radius * 2 + 1
    overlay = Image.new("RGBA", (overlay_size, overlay_size), (0, 0, 0, 0))
    glow = ImageDraw.Draw(overlay)
    local_x = local_y = glow_radius
    for radius, alpha in ((64, 18), (48, 26), (34, 44), (25, 72)):
        glow.ellipse(
            (local_x - radius, local_y - radius, local_x + radius, local_y + radius),
            fill=(*_SPARSE, alpha),
        )
    glow_left, glow_top = center_x - glow_radius, center_y - glow_radius
    patch = image.crop((glow_left, glow_top, glow_left + overlay_size, glow_top + overlay_size)).convert("RGBA")
    image.paste(Image.alpha_composite(patch, overlay).convert("RGB"), (glow_left, glow_top))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(panel_box, radius=36, outline=_BORDER, width=2)

    # 深色外沿、亮蓝目标环与白芯让标记在暖金路网上仍一眼可见；白芯中心即真实投影点。
    for radius, color in ((27, (5, 11, 20)), (24, _SPARSE), (17, (234, 248, 255)), (12, _SPARSE), (6, (255, 255, 255))):
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
            fill=color,
        )

    label = "司机位置"
    label_font = _font(29, True)
    label_width = _ink_text_width(draw, label, label_font) + 40
    label_height = 48
    gap = 39
    if center_x + gap + label_width <= _MAP_RENDER_RIGHT - 12:
        left = center_x + gap
    else:
        left = center_x - gap - label_width
    top = min(max(center_y - label_height // 2, _LOCATION_MAP_TOP + 24), _LOCATION_MAP_BOTTOM - label_height - 24)
    right = left + label_width
    bottom = top + label_height
    pill_center_y = (top + bottom) // 2
    if left >= center_x:
        start_x, end_x = center_x + _LOCATION_MARKER_RADIUS, left
    else:
        start_x, end_x = center_x - _LOCATION_MARKER_RADIUS, right
    draw.line((start_x, center_y, end_x, pill_center_y), fill=(5, 11, 20), width=8)
    draw.line((start_x, center_y, end_x, pill_center_y), fill=_mix(_SPARSE, _TEXT, 0.22), width=3)
    draw.rounded_rectangle(
        (left, top, right, bottom),
        radius=24,
        fill=(11, 25, 41),
        outline=_mix(_SPARSE, _TEXT, 0.16),
        width=2,
    )
    _draw_centered_text(draw, (left + right) / 2, (top + bottom) / 2, label, label_font, (241, 250, 255))
    return center_x, center_y


def _draw_location_panel(draw: ImageDraw.ImageDraw, nearby: Sequence[_geo.NearbyCity]) -> None:
    """在地图下把坐标换成可读摘要：最近城市置顶，其下并列三座参考城市。"""

    left, top, right, bottom = MARGIN, 1691, WIDTH - MARGIN, 2072
    inner_left, inner_right = 112, WIDTH - 112
    _panel(draw, (left, top, right, bottom), radius=34, fill=_PANEL_ALT)
    draw.text((inner_left, 1718), "最近城市 · 坐标估算", font=_font(28), fill=_MUTED)
    nearest = nearby[0] if nearby else None
    if nearest is None:
        draw.text((inner_left, 1776), "附近城市暂不可用", font=_font(52, True), fill=_TEXT)
        draw.text((inner_left, 1865), "城市坐标目录尚未就绪，稍后再试即可。", font=_font(30), fill=_MUTED)
        return

    draw.text(
        (inner_left, 1755),
        _fit(draw, nearest.name, _font(60, True), 556),
        font=_font(60, True),
        fill=_TEXT,
    )
    draw.text((inner_right, 1718), "距市中心直线", font=_font(28), fill=_MUTED, anchor="ra")
    draw.text(
        (inner_right, 1756),
        _geo.distance_label(nearest.distance_km, approximate=True),
        font=_font(46, True),
        fill=_BRAND,
        anchor="ra",
    )
    if nearest.direction == "附近":
        summary = "司机就在这座城市附近"
    else:
        summary = f"司机位于该市{nearest.driver_side}侧"
    draw.text((inner_left, 1854), summary, font=_font(31), fill=_mix(_MUTED, _TEXT, 0.2))

    draw.line((inner_left, 1916, inner_right, 1916), fill=_BORDER, width=2)
    draw.text((inner_left, 1928), "附近城市", font=_font(28), fill=_MUTED)
    draw.text((inner_right, 1931), "方位以司机位置为参照", font=_font(24), fill=_DIM, anchor="ra")
    others = nearby[1:]
    if not others:
        draw.text((inner_left, 1982), "暂无其他可比较的城市", font=_font(32), fill=_DIM)
        return
    column_width = (inner_right - inner_left) // 3
    for index, city in enumerate(others[:3]):
        column_left = inner_left + index * column_width
        city_font = _font(31, index == 0)
        if index:
            draw.line((column_left - 11, 1978, column_left - 11, 2044), fill=_mix(_BORDER, _PANEL_ALT, 0.28), width=1)
        draw.text(
            (column_left, 1980),
            _fit(draw, city.name, city_font, column_width - 22),
            font=city_font,
            fill=_TEXT if index == 0 else _mix(_TEXT, _MUTED, 0.22),
        )
        detail = f"{city.direction} · {_geo.distance_label(city.distance_km, approximate=True)}"
        draw.text(
            (column_left, 2018),
            _fit(draw, detail, _font(25), column_width - 22),
            font=_font(25),
            fill=_mix(_MUTED, _TEXT, 0.12) if index == 0 else _MUTED,
        )


def _location_footer(draw: ImageDraw.ImageDraw, top: int) -> None:
    _panel(
        draw,
        (MARGIN, top, WIDTH - MARGIN, top + 74),
        radius=24,
        fill=_mix(_PANEL_ALT, _BRAND, 0.06),
        outline=_mix(_BORDER, _BRAND, 0.22),
    )
    _draw_ink_centered_text(
        draw,
        WIDTH // 2,
        (top + top + 74) / 2,
        "官方开放 API · 地图位置与城市均为坐标估算。",
        _font(28),
        _mix(_MUTED, _TEXT, 0.25),
    )


def _render_location_status(
    view: Mapping[str, Any], driver_id: int, name: str | None, *, driver_number: int | None = None
) -> bytes:
    """离线、在线但无坐标、状态未知三种情况共用的状态卡。"""

    online = view.get("online")
    if online is False:
        pill_label, pill_color, headline = "当前离线", _DIM, "官方接口报告当前离线"
        detail = ("该司机当前未在线，", "离线期间不提供实时位置。")
        footer_top = 1022
    elif online is True:
        pill_label, pill_color, headline = "当前在线", _MINT, "官方接口已确认在线"
        detail = ("本次响应没有返回坐标。", "当前只能确认在线状态。")
        footer_top = 1022
    else:
        pill_label, pill_color, headline = "状态待确认", _AMBER, "在线状态暂未确认"
        detail = ("接口已返回，但缺少", "可识别的在线状态字段。")
        footer_top = 1022
    image, draw = _new_card(1134)
    _draw_header(image, draw, pill_label, pill_color)
    _draw_titles(draw, "司机在线状态", _location_subtitle(view))
    _identity_panel(
        draw,
        driver_id,
        name,
        online=online if isinstance(online, bool) else None,
        driver_number=driver_number,
    )

    _panel(draw, (MARGIN, 574, WIDTH - MARGIN, 968), radius=34)
    center_x, center_y = WIDTH // 2, 654
    draw.ellipse(
        (center_x - 45, center_y - 45, center_x + 45, center_y + 45),
        fill=_mix(_PANEL_ALT, pill_color, 0.12),
        outline=_mix(_BORDER, pill_color, 0.34),
        width=3,
    )
    if online is True:
        draw.line(
            ((center_x - 19, center_y + 1), (center_x - 4, center_y + 16), (center_x + 22, center_y - 14)),
            fill=pill_color,
            width=7,
            joint="curve",
        )
    elif online is False:
        draw.ellipse((center_x - 20, center_y - 20, center_x + 20, center_y + 20), outline=_DIM, width=3)
        draw.line((center_x - 11, center_y + 11, center_x + 11, center_y - 11), fill=_DIM, width=4)
    else:
        draw.text((center_x, center_y - 1), "?", font=_font(48, True), fill=_mix(pill_color, _TEXT, 0.3), anchor="mm")
    draw.text((center_x, 738), headline, font=_font(42, True), fill=_TEXT, anchor="ma")
    draw.text((center_x, 815), detail[0], font=_font(31), fill=_MUTED, anchor="ma")
    draw.text((center_x, 860), detail[1], font=_font(31), fill=_MUTED, anchor="ma")
    _location_footer(draw, footer_top)
    return _png(image)


def render_location_card(
    payload: Mapping[str, Any],
    driver_id: int,
    *,
    name: str | None = None,
    driver_number: int | None = None,
    now_ms: int | None = None,
    cities: _geo.CitySource = None,
) -> bytes:
    """官方定位卡：在线时把坐标画到全欧路网并匹配附近城市；缺少坐标时不推断。"""

    view = ui.normalize_official_live(payload, driver_id=int(driver_id))
    shown_number = int(driver_id if driver_number is None else driver_number)
    x_value, z_value = ui._num(view.get("x")), ui._num(view.get("z"))
    if view.get("online") is not True or x_value is None or z_value is None:
        return _render_location_status(view, int(driver_id), name, driver_number=shown_number)
    nearby = _geo.nearby_cities(x_value, z_value, cities, limit=4)

    image, draw = _new_card(_LOCATION_CARD_HEIGHT)
    _draw_header(image, draw, "在线位置", _MINT)
    _draw_titles(draw, "司机实时位置", _location_subtitle(view))
    _identity_panel(draw, driver_id, name, online=True, driver_number=shown_number)
    _draw_location_map(image, x_value, z_value)
    draw = ImageDraw.Draw(image)
    _draw_location_panel(draw, nearby)

    sampled = ui._num(view.get("ts"))
    age_text, age_color = _age_label(now_ms, sampled)
    _panel(draw, (MARGIN, 2098, WIDTH - MARGIN, 2246), radius=32)
    draw.text((112, 2120), "采样时间 · 北京时间", font=_font(29), fill=_MUTED)
    draw.text((112, 2158), _timestamp(sampled), font=_font(42, True), fill=_TEXT)
    draw.text((WIDTH - 112, 2120), "数据新鲜度", font=_font(29), fill=_MUTED, anchor="ra")
    draw.text((WIDTH - 112, 2156), age_text, font=_font(45, True), fill=age_color, anchor="ra")
    _location_footer(draw, 2272)
    return _png(image)


__all__ = ["CardRenderError", "render_location_card", "render_servers_card", "render_traffic_card"]
