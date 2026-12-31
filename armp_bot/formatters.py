"""把 AnyRoadMP 数据渲染成适合聊天窗口的纯文本卡片。

本模块全部是纯函数，不触网、不读配置，方便快照测试与复用。
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from . import __version__
from . import geo as _geo

UTC8 = timezone(timedelta(hours=8), name="UTC+8")

PERIOD_LABELS = {"week": "本周", "month": "本月", "all": "总榜"}
METRIC_LABELS = {"km": "里程", "jobs": "交付趟数", "points": "积分"}
REGION_LABELS = {"ASIA": "亚洲", "EUROPE": "欧洲", "NA": "北美", "AUTO": "自动"}
TIER_LABELS = {
    "standard": "标准",
    "express": "快捷",
    "precision": "精运",
    "elite": "精英",
}
POST_KIND_LABELS = {"notice": "公告", "devlog": "开发日志", "event": "活动"}


# --------------------------------------------------------------------------- helpers
def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _int(value: Any, default: int = 0) -> int:
    number = _num(value)
    return int(number) if number is not None else default


def _text(value: Any, default: str = "—") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _cut(text: Any, limit: int, default: str = "—") -> str:
    value = _text(text, default)
    return value if len(value) <= limit else value[: max(1, limit - 1)].rstrip() + "…"


def _get(mapping: Any, *keys: str, default: Any = None) -> Any:
    current = mapping
    for key in keys:
        if not isinstance(current, Mapping) or key not in current:
            return default
        current = current[key]
    return current


def _sum(mapping: Any, key: str) -> float:
    return _num(mapping.get(key)) if isinstance(mapping, Mapping) else 0.0 or 0.0


def _n(value: Any, default: float = 0.0) -> float:
    number = _num(value)
    return number if number is not None else default


def fmt_int(value: Any, default: str = "—") -> str:
    number = _num(value)
    return f"{int(number):,}" if number is not None else default


def fmt_amount(value: Any, digits: int = 1, default: str = "—") -> str:
    number = _num(value)
    return f"{number:,.{digits}f}" if number is not None else default


def fmt_trimmed(value: Any, default: str = "—") -> str:
    """整数不带小数点；有小数时最多保留两位，适合分数等紧凑字段。"""
    number = _num(value)
    if number is None:
        return default
    return f"{int(number):,}" if number.is_integer() else fmt_amount(number, 2)


def fmt_km(value: Any, default: str = "—") -> str:
    return f"{fmt_amount(value, 1, default)} km"


def fmt_hours(value: Any, default: str = "—") -> str:
    return f"{fmt_amount(value, 1, default)} 小时"


def fmt_ms(timestamp_ms: Any) -> str:
    number = _num(timestamp_ms)
    if number is None or number <= 0:
        return "时间待定"
    try:
        return datetime.fromtimestamp(number / 1000, tz=UTC8).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "时间未知"


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(UTC8)


def fmt_iso(value: Any) -> str:
    parsed = _parse_iso(value)
    return parsed.strftime("%Y-%m-%d %H:%M") if parsed else "时间待定"


def _clock_hint() -> str:
    return "时间为北京时间（UTC+8）"


def _plain_markdown(source: Any, limit: int = 520) -> str:
    """去掉聊天窗口里无法渲染的 Markdown 标记，保留段落文本。"""

    text = str(source or "")
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|`)", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text or "（暂无更多文字说明）"


def _medal(rank: int) -> str:
    return {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, f"{rank:>2}.")


# --------------------------------------------------------------------------- static
def format_help(prefix: str = "") -> str:
    # 手机聊天窗口会压缩连续空格，命令与说明各自成行，不依赖多列对齐。
    # prefix 保留给旧调用方；默认直接发送指令，无需前缀。
    p = prefix
    return "\n".join(
        [
            "🚛 AnyRoadMP 驾驶助手",
            "查司机、路况、榜单和动态",
            "直接发送，空格可省略",
            "",
            "👤 我的资料",
            f"{p}查询 [司机号] · 看档案与信誉",
            f"{p}绑定 <司机号> · 绑定当前账号",
            f"{p}我的绑定 · 查看当前绑定",
            f"{p}解绑 · 解除当前绑定",
            "",
            "🏆 排行榜",
            f"{p}排行 [周期] [指标] [页码]",
            f"{p}车队榜 [周期] [指标] [页码]",
            f"{p}救援榜 [周期] [页码]",
            "周期：周 / 月 / 总",
            "指标：里程 / 趟数 / 积分",
            "",
            "🌐 在线状态",
            f"{p}服务器 · 状态与在线人数",
            f"{p}路况 · 实时热门城市",
            f"{p}时间 · 当前游戏时间",
            "",
            "📣 社区与任务",
            f"{p}活动 [序号/ID] · 查看详情",
            f"{p}公告 [序号/slug] · 查看正文",
            f"{p}任务 [服务器ID] · 赏金任务",
            f"{p}主播 · 推荐主播列表",
            f"{p}机构 · 官方机构与招募",
            "",
            "🔎 官方开放接口",
            f"{p}位置 [司机号] · 官方实时位置",
            f"{p}找司机 <关键词> · 按昵称搜",
            f"{p}找车队 <关键词> · 按名称搜",
            f"{p}车队 <标签> · 查看车队详情",
            "（需管理员配置API）",
        ]
    )


def format_version() -> str:
    return "\n".join(
        [
            f"🚛 AnyRoadMP 驾驶助手 v{__version__}",
            "AstrBot 社区插件 · 非官方项目 · 禁止商用",
            "AnyRoadMP 官方面向玩家服务须经作者授权",
            "官网：https://anyroadmp.com/",
            "接口文档：https://anyroadmp.com/developers/api",
        ]
    )


def format_bind_success(number: int, name: str, updated: bool = False) -> str:
    action = "已更新绑定" if updated else "绑定成功"
    return f"✅ {action}\n司机：{_text(name, '未公开昵称')}（#{number}）\n现在可以直接发送「查询」或「位置」。"


def format_unbind(existed: bool) -> str:
    return "✅ 已解除你的司机绑定。" if existed else "你还没有绑定司机。"


def format_whoami(binding: Any) -> str:
    if binding is None:
        return "你还没有绑定司机。\n发送「绑定 <司机号>」即可完成绑定。"
    return "\n".join(
        [
            "👤 当前绑定",
            f"司机　{_text(binding.name, '未公开昵称')}（#{binding.number}）",
            f"绑定于 {fmt_ms(binding.bound_at * 1000)}",
        ]
    )


# --------------------------------------------------------------------------- driver
def _standing_line(standing: Mapping[str, Any] | None) -> str:
    data = standing if isinstance(standing, Mapping) else {}
    status = _text(data.get("status"), "")
    window = _int(data.get("windowDays"), 30)
    labels = {
        "clean": f"🟢 良好（近 {window} 天无公开违规）",
        "warning": "🟡 有公开警示记录",
        "warned": "🟡 有公开警示记录",
        "banned": "🔴 存在公开封禁记录",
    }
    if status in labels:
        return labels[status]
    if status:
        return status
    return "暂无可公开的信誉状态"


def _licence_line(licence: Mapping[str, Any] | None) -> str:
    data = _get(licence, "licence", default=None)
    if not isinstance(data, Mapping):
        return "暂无公开数据"
    label = _text(data.get("statusLabel") or data.get("status"), "状态未知")
    points, max_points = _num(data.get("points")), _num(data.get("maxPoints"))
    if points is not None and max_points is not None:
        return f"{label} · {fmt_trimmed(points)} / {fmt_trimmed(max_points)} 分"
    if points is not None:
        return f"{label} · {fmt_trimmed(points)} 分"
    return label


def format_profile(
    account: Mapping[str, Any],
    career: Mapping[str, Any] | None = None,
    licence: Mapping[str, Any] | None = None,
    standing: Mapping[str, Any] | None = None,
) -> str:
    acc = account if isinstance(account, Mapping) else {}
    total = _get(career, "total", default={}) or {}
    week = _get(career, "week", default={}) or {}
    lines: list[str] = [
        "🚛 AnyRoadMP 驾驶档案",
        f"司机　{_text(acc.get('name'), '未公开昵称')}（#{_text(acc.get('number'), '—')}）",
        f"信誉　{_standing_line(standing)}",
        f"驾照　{_licence_line(licence)}",
    ]
    if acc.get("since"):
        lines.append(f"加入　{_text(acc.get('since'))}")
    if isinstance(total, Mapping) and total:
        lines.extend(
            [
                "",
                "📊 生涯累计",
                f"  里程　{fmt_km(total.get('km'))}｜认证 {fmt_km(total.get('verifiedKm'))}",
                f"  交付　{fmt_int(total.get('delivered'))} 趟｜认证 {fmt_int(total.get('verified'))} 趟",
                f"  时长　{fmt_hours(total.get('hours'))}｜积分 {fmt_int(total.get('points'))}",
            ]
        )
        avg_damage = _num(total.get("avgDamage"))
        if avg_damage is not None:
            lines.append(f"  货损　平均 {fmt_amount(avg_damage * 100, 2)}%")
        if isinstance(week, Mapping) and week:
            lines.extend(
                [
                    "",
                    "📈 本周",
                    f"  {fmt_km(week.get('km'))}｜{fmt_int(week.get('delivered'))} 趟｜{fmt_hours(week.get('hours'))}",
                ]
            )
        recent = career.get("recent") if isinstance(career, Mapping) else None
        if isinstance(recent, Sequence) and recent and not isinstance(recent, (str, bytes)):
            lines.extend(["", "🛣 最近行程"])
            for index, item in enumerate(recent[:3], 1):
                if not isinstance(item, Mapping):
                    continue
                outcome = {"delivered": "已交付", "cancelled": "已取消"}.get(
                    str(item.get("outcome")), _text(item.get("outcome"), "已完成")
                )
                verified = " · 已认证" if item.get("verified") else ""
                lines.append(f"  {index}. {_cut(item.get('cargo'), 18)}")
                lines.append(f"     {_cut(item.get('from'), 20)} → {_cut(item.get('to'), 20)}")
                lines.append(f"     {fmt_km(item.get('serverKm', item.get('gameKm')))} · {outcome}{verified}")
    else:
        lines.extend(["", "📊 生涯累计", "  暂未公开生涯统计。"])
    return "\n".join(lines)


# --------------------------------------------------------------------------- rankings
def format_driver_ranking(
    payload: Mapping[str, Any],
    *,
    period: str,
    metric: str,
    page: int,
    page_size: int,
) -> str:
    rows = payload.get("rows") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list) or not rows:
        return f"🏁 司机{PERIOD_LABELS.get(period, period)}{METRIC_LABELS.get(metric, metric)}榜\n\n当前没有榜单数据。"
    start = (page - 1) * page_size
    sliced = rows[start : start + page_size]
    if not sliced:
        total_pages = max(1, math.ceil(len(rows) / page_size))
        return f"这一页没有数据。当前榜单共 {len(rows)} 位，可查看第 1–{total_pages} 页。"
    title = f"🏁 司机{PERIOD_LABELS.get(period, period)}{METRIC_LABELS.get(metric, metric)}榜"
    lines = [title, f"第 {page} 页"]
    for item in sliced:
        if not isinstance(item, Mapping):
            continue
        rank = _int(item.get("rank"), start + 1)
        name = _cut(item.get("name"), 18, "未公开昵称")
        number = _text(item.get("number"))
        if metric == "jobs":
            # “趟数榜”只公开认证趟数，不虚构累计交付字段。
            primary = f"{fmt_int(item.get('verified'))} 趟已认证"
            detail = f"{fmt_km(item.get('km'))} · {fmt_hours(item.get('hours'))}"
        elif metric == "points":
            primary = f"{fmt_int(item.get('points'))} 分"
            detail = f"{fmt_km(item.get('km'))} · {fmt_int(item.get('verified'))} 趟已认证"
        else:
            primary = fmt_km(item.get("km"))
            detail = f"认证 {fmt_km(item.get('verifiedKm'))} · {fmt_hours(item.get('hours'))}"
        lines.append(f"{_medal(rank)} {name} #{number}")
        lines.append(f"    {primary}｜{detail}")
    total_pages = max(1, math.ceil(len(rows) / page_size))
    if page < total_pages:
        lines.append(
            f"共 {len(rows)} 位 · 第 {page}/{total_pages} 页 · "
            f"输入「排行 {PERIOD_LABELS.get(period, period)} {METRIC_LABELS.get(metric, metric)} {page + 1}」翻页"
        )
    else:
        lines.append(f"共 {len(rows)} 位 · 第 {page}/{total_pages} 页 · 已到末页")
    return "\n".join(lines)


def format_vtc_ranking(
    payload: Mapping[str, Any],
    *,
    period: str,
    metric: str,
    page: int,
    page_size: int,
) -> str:
    rows = payload.get("rankings") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list) or not rows:
        return "当前没有车队榜单数据。"
    start = (page - 1) * page_size
    sliced = rows[start : start + page_size]
    if not sliced:
        total_pages = max(1, math.ceil(len(rows) / page_size))
        return f"这一页没有数据。当前车队榜共 {len(rows)} 支，可查看第 1–{total_pages} 页。"
    title = f"🏁 车队{PERIOD_LABELS.get(period, period)}{METRIC_LABELS.get(metric, metric)}榜"
    lines = [title, f"第 {page} 页"]
    for item in sliced:
        if not isinstance(item, Mapping):
            continue
        rank = _int(item.get("rank"), start + 1)
        tag = _text(item.get("tag"), "无标签")
        name = _cut(item.get("name"), 22, "未命名车队")
        if metric == "jobs":
            primary = f"{fmt_int(item.get('jobs'))} 趟"
            detail = f"{fmt_km(item.get('km'))} · {fmt_int(item.get('points'))} 分"
        elif metric == "points":
            primary = f"{fmt_int(item.get('points'))} 分"
            detail = f"{fmt_km(item.get('km'))} · {fmt_int(item.get('jobs'))} 趟"
        else:
            primary = fmt_km(item.get("km"))
            detail = f"{fmt_int(item.get('jobs'))} 趟 · {fmt_int(item.get('points'))} 分"
        lines.append(f"{_medal(rank)} [{tag}] {name} · {fmt_int(item.get('members'))} 人")
        lines.append(f"    {primary}｜{detail}")
    total_pages = max(1, math.ceil(len(rows) / page_size))
    if page < total_pages:
        lines.append(
            f"共 {len(rows)} 支 · 第 {page}/{total_pages} 页 · "
            f"输入「车队榜 {PERIOD_LABELS.get(period, period)} {METRIC_LABELS.get(metric, metric)} {page + 1}」翻页"
        )
    else:
        lines.append(f"共 {len(rows)} 支 · 第 {page}/{total_pages} 页 · 已到末页")
    return "\n".join(lines)


def format_rescue_ranking(payload: Mapping[str, Any], *, period: str, page: int, page_size: int) -> str:
    rows = payload.get("rows") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list) or not rows:
        return "当前没有道路救援榜单数据。"
    start = (page - 1) * page_size
    sliced = rows[start : start + page_size]
    if not sliced:
        total_pages = max(1, math.ceil(len(rows) / page_size))
        return f"这一页没有数据。当前救援榜共 {len(rows)} 位，可查看第 1–{total_pages} 页。"
    lines = [
        f"🛟 道路救援热心榜 · {PERIOD_LABELS.get(period, period)}",
        f"第 {page} 页 · 每一次伸出援手都值得被记住",
    ]
    for item in sliced:
        if not isinstance(item, Mapping):
            continue
        rank = _int(item.get("rank"), start + 1)
        lines.append(f"{_medal(rank)} {_cut(item.get('name'), 18, '未公开昵称')} #{_text(item.get('number'))}")
        lines.append(
            f"    完成 {fmt_int(item.get('completed'))} 次｜拖救 {fmt_int(item.get('tows'))} · 现场援助 {fmt_int(item.get('assists'))}"
        )
    total_pages = max(1, math.ceil(len(rows) / page_size))
    if page < total_pages:
        lines.append(
            f"共 {len(rows)} 位 · 第 {page}/{total_pages} 页 · "
            f"输入「救援榜 {PERIOD_LABELS.get(period, period)} {page + 1}」翻页"
        )
    else:
        lines.append(f"共 {len(rows)} 位 · 第 {page}/{total_pages} 页 · 已到末页")
    return "\n".join(lines)


# --------------------------------------------------------------------------- online
def format_servers(payload: Mapping[str, Any]) -> str:
    raw_servers = payload.get("servers") if isinstance(payload, Mapping) else None
    servers = [s for s in raw_servers if isinstance(s, Mapping)] if isinstance(raw_servers, list) else []
    if not servers:
        return "🚛 AnyRoadMP 服务器\n\n当前没有可查询的服务器。"
    online = [s for s in servers if s.get("online")]
    total_drivers = payload.get("total", sum(_int(s.get("drivers")) for s in online))
    lines = [
        "🚛 AnyRoadMP 服务器",
        f"在线司机　{fmt_int(total_drivers)} 人",
        f"在线状态　{len(online)} / {len(servers)} 个节点",
        "",
    ]
    for item in servers:
        is_online = bool(item.get("online"))
        dot = "🟢" if is_online else "⚫"
        name = _cut(item.get("name"), 24, "未命名服务器")
        tags: list[str] = []
        if item.get("recommended"):
            tags.append("推荐")
        region = REGION_LABELS.get(str(item.get("region")), str(item.get("region") or ""))
        if region:
            tags.append(region)
        suffix = f" · {' · '.join(tags)}" if tags else ""
        lines.append(f"{dot} {name}{suffix}")
        detail = f"    {_text(item.get('id'))}"
        if is_online:
            detail += f" · {fmt_int(item.get('drivers'))} 人在线"
        else:
            detail += " · 当前离线"
        lines.append(detail)
    return "\n".join(lines)


def format_game_time(live: Mapping[str, Any], *, now_ms: int | None = None) -> str:
    clock = _get(live, "clock", default=None)
    sampled = _num(live.get("ts")) if isinstance(live, Mapping) else None
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    minute, rate = (
        (_num(_get(clock, "minute", default=None)), _num(_get(clock, "rate", default=None)))
        if isinstance(clock, Mapping)
        else (None, None)
    )
    if minute is None or rate is None:
        return "⏰ 暂时没有取到游戏时钟，请稍后再试。"
    elapsed = max(0.0, now - sampled) if sampled is not None else 0.0
    game_minutes = (minute + rate * elapsed / 60000.0) % 1440.0
    hh = int(game_minutes // 60)
    mm = int(game_minutes % 60)
    server = _text(live.get("server"), "当前服务器")
    return "\n".join(
        [
            "⏰ AnyRoadMP 游戏时间",
            f"游戏内　{hh:02d}:{mm:02d}",
            f"流速　　{fmt_amount(rate, 0)} 游戏分钟 / 真实分钟",
            f"节点　　{server}",
            "",
            f"采样于 {fmt_ms(sampled)}（{_clock_hint()}）",
            "时钟会随服务器状态更新，仅供安排行程参考。",
        ]
    )


def format_traffic(
    live: Mapping[str, Any],
    cities: Sequence[Mapping[str, Any]],
    *,
    limit: int = 6,
    now_ms: int | None = None,
) -> str:
    trucks = live.get("trucks") if isinstance(live, Mapping) else None
    if not isinstance(trucks, list):
        return "🛣 暂时没有取到在线车辆数据，请稍后再试。"
    if not trucks:
        return "🛣 AnyRoadMP 路况简报\n\n当前服务器没有在线车辆。"
    usable = [
        city
        for city in cities
        if isinstance(city, Mapping) and _num(city.get("x")) is not None and _num(city.get("z")) is not None
    ]
    if not usable:
        return "🛣 在线车辆数据已取到，但城市定位目录暂时不可用。"
    counts: dict[int, int] = {}
    for truck in trucks:
        if not isinstance(truck, Sequence) or isinstance(truck, (str, bytes)) or len(truck) < 3:
            continue
        x, z = _num(truck[1]), _num(truck[2])
        if x is None or z is None:
            continue
        nearest = min(
            range(len(usable)),
            key=lambda i: (_n(usable[i].get("x")) - x) ** 2 + (_n(usable[i].get("z")) - z) ** 2,
        )
        counts[nearest] = counts.get(nearest, 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[: max(1, limit)]
    sampled = _num(live.get("ts"))
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    lines = [
        f"🛣 AnyRoadMP 路况简报 · {_text(live.get('server'), '当前服务器')}",
        f"在线车辆　{len(trucks)} 辆",
        "热门城市　按车辆最近的城市估算",
        "",
    ]
    top_count = max(count for _, count in ranked)
    for index, (city_index, count) in enumerate(ranked, 1):
        city_name = _cut(usable[city_index].get("name") or usable[city_index].get("nameEn"), 16, "未知城市")
        bars = max(1, min(5, (5 * count + top_count - 1) // top_count))
        lines.append(f"{index}. {city_name}　{count} 辆　{'▰' * bars}{'▱' * (5 - bars)}")
    if sampled is not None:
        age = max(0.0, now - sampled) / 1000.0
        lines.extend(["", f"采样于 {fmt_ms(sampled)}（约 {int(age)} 秒前）"])
    lines.append("这是玩家位置分布，不代表道路拥堵或事故情况。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- community
def ordered_events(payload: Any, *, now_ms: int | None = None) -> list[tuple[Mapping[str, Any], str]]:
    """返回 ``(活动, 状态)``；进行中优先，其次是最近将开始的，最后是最近结束的。"""

    raw = payload.get("events") if isinstance(payload, Mapping) else payload
    events = [e for e in raw if isinstance(e, Mapping)] if isinstance(raw, list) else []
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    states: list[tuple[Mapping[str, Any], str, float]] = []
    for event in events:
        start, end = _parse_iso(event.get("startAt")), _parse_iso(event.get("endAt"))
        start_ms = start.timestamp() * 1000 if start else float("inf")
        end_ms = end.timestamp() * 1000 if end else start_ms
        if start and now < start_ms:
            state, key = "即将开始", (1, start_ms)
        elif start and now <= end_ms:
            state, key = "进行中", (0, start_ms)
        elif start:
            state, key = "已结束", (2, -end_ms)
        else:
            state, key = "时间待定", (3, 0.0)
        states.append((event, state, key))  # type: ignore[arg-type]
    states.sort(key=lambda row: row[2])
    return [(event, state) for event, state, _ in states]


def format_events(payload: Any, *, limit: int, now_ms: int | None = None) -> str:
    ordered = ordered_events(payload, now_ms=now_ms)
    if not ordered:
        return "📅 AnyRoadMP 活动\n\n当前没有公开的活动。"
    lines = ["📅 AnyRoadMP 活动", f"共 {len(ordered)} 场 · {_clock_hint()}"]
    for index, (event, state) in enumerate(ordered[: max(1, limit)], 1):
        icon = {"进行中": "🟢", "即将开始": "🔵", "已结束": "⚫"}.get(state, "⚪")
        lines.append(f"{index}. {icon} {_cut(event.get('title'), 32, '未命名活动')} · {state}")
        lines.append(f"   🕒 {fmt_iso(event.get('startAt'))} 开始")
        location = _text(event.get("location"), "")
        if location:
            lines.append(f"   📍 {_cut(location, 38)}")
    lines.extend(["", "发送「活动 <序号>」查看详情与路线。"])
    return "\n".join(lines)


def format_event_detail(payload: Any, *, now_ms: int | None = None) -> str:
    event = (
        payload.get("event") if isinstance(payload, Mapping) and isinstance(payload.get("event"), Mapping) else payload
    )
    if not isinstance(event, Mapping):
        return "没有找到这场活动。"
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    start, end = _parse_iso(event.get("startAt")), _parse_iso(event.get("endAt"))
    if start is None:
        state = "时间待定"
    elif now < start.timestamp() * 1000:
        state = "即将开始"
    elif end is None or now <= end.timestamp() * 1000:
        state = "进行中"
    else:
        state = "已结束"
    lines = [
        f"📅 {_cut(event.get('title'), 50, '未命名活动')}",
        f"状态：{state}",
        f"开始　{fmt_iso(event.get('startAt'))}（{_clock_hint()}）",
    ]
    if end is not None:
        lines.append(f"结束　{fmt_iso(event.get('endAt'))}")
    if event.get("server"):
        lines.append(f"服务器　{_cut(event.get('server'), 30)}")
    if event.get("location"):
        lines.append(f"地点　{_cut(event.get('location'), 100)}")
    if event.get("organizer"):
        lines.append(f"组织者　{_cut(event.get('organizer'), 40)}")
    counts = event.get("counts")
    if isinstance(counts, Mapping) and (counts.get("going") is not None or counts.get("maybe") is not None):
        lines.append(f"报名　{fmt_int(counts.get('going'))} 人参加 · {fmt_int(counts.get('maybe'))} 人感兴趣")
    route = event.get("route")
    if isinstance(route, list) and route:
        lines.extend(["", "🗺 路线"])
        for index, stop in enumerate(route, 1):
            if not isinstance(stop, Mapping):
                continue
            piece = " · ".join(filter(None, [_text(stop.get("city"), ""), _text(stop.get("place"), "")]))
            note = _text(stop.get("note"), "")
            lines.append(f"  {index}. {_cut(piece or '途经点', 28)}" + (f"（{_cut(note, 24)}）" if note else ""))
    summary = _plain_markdown(event.get("summary") or event.get("routeDescription"), 160)
    description = _plain_markdown(event.get("description"), 420)
    lines.extend(["", "📝 活动说明", summary])
    if description and description != summary and "暂无更多文字说明" not in description:
        lines.extend(["", description])
    lines.extend(["", f"活动 ID：{_text(event.get('id'))}"])
    return "\n".join(lines)


def ordered_posts(payload: Any) -> list[Mapping[str, Any]]:
    raw = payload.get("posts") if isinstance(payload, Mapping) else payload
    posts = [p for p in raw if isinstance(p, Mapping)] if isinstance(raw, list) else []
    return sorted(posts, key=lambda post: str(post.get("date") or ""), reverse=True)


def format_posts(payload: Any) -> str:
    posts = ordered_posts(payload)
    if not posts:
        return "📰 AnyRoadMP 公告\n\n当前没有公开的公告或动态。"
    lines = ["📰 AnyRoadMP 公告与动态"]
    for index, post in enumerate(posts, 1):
        kind = POST_KIND_LABELS.get(str(post.get("kind")), "动态")
        lines.append(f"{index}. [{kind}] {_cut(post.get('title'), 34, '未命名公告')}")
        lines.append(f"   {_text(post.get('date'))} · {_cut(post.get('summary'), 52, '')}".rstrip(" ·"))
    lines.extend(["", "发送「公告 <序号>」查看正文。"])
    return "\n".join(lines)


def format_post_detail(payload: Mapping[str, Any]) -> str:
    post = payload if isinstance(payload, Mapping) else {}
    kind = POST_KIND_LABELS.get(str(post.get("kind")), "动态")
    lines = [
        f"📰 {_cut(post.get('title'), 50, '未命名公告')}",
        f"{kind} · {_text(post.get('date'))}",
        _plain_markdown(post.get("body") or post.get("summary"), 1800),
        "",
        f"原文：https://anyroadmp.com/posts/{_text(post.get('slug'), '')}",
    ]
    return "\n".join(lines)


def format_tasks(payload: Mapping[str, Any], *, server: str, limit: int, now_ms: int | None = None) -> str:
    raw = payload.get("tasks") if isinstance(payload, Mapping) else None
    tasks = [t for t in raw if isinstance(t, Mapping)] if isinstance(raw, list) else []
    now = float(now_ms if now_ms is not None else time.time() * 1000)
    active = [t for t in tasks if (_num(t.get("expiresAt")) is None or _n(t.get("expiresAt")) > now)]
    bounties = sorted(
        (t for t in active if t.get("kind") == "bounty"),
        key=lambda t: (-_int(t.get("points")), _n(t.get("expiresAt"), float("inf"))),
    )
    shared = sorted(
        (t for t in active if t.get("kind") != "bounty"),
        key=lambda t: _n(t.get("expiresAt"), float("inf")),
    )
    if not active:
        return f"📋 AnyRoadMP 任务 · {_text(server)}\n\n当前没有仍可参与的公开任务。"
    lines = [
        f"📋 AnyRoadMP 任务 · {_text(server)}",
        f"赏金 {len(bounties)} 个 · 共享 {len(shared)} 个 · {_clock_hint()}",
    ]
    shown = (bounties + shared)[: max(1, limit)]
    bounty_count = 0
    for index, task in enumerate(shown, 1):
        code = _text(task.get("code"), "??????")
        if task.get("kind") == "bounty":
            bounty_count += 1
            tier = _get(task, "bounty", "tier", default=None)
            tier_label = TIER_LABELS.get(str(tier), _text(tier, "赏金"))
            lines.append(f"{index}. {code} · {tier_label} · {fmt_int(task.get('points'))} 分")
        else:
            lines.append(f"{index}. {code} · 共享任务 · {_cut(task.get('ownerNick'), 16, '匿名司机')}")
        cargo = _cut(task.get("cargo"), 18, "未注明货物")
        route_text = f"{_cut(task.get('srcCity'), 14, '起点')} → {_cut(task.get('dstCity'), 16, '终点')}"
        lines.append(f"   📦 {cargo}｜{route_text}")
        requirements: list[str] = []
        min_km = task.get("minKm") or _get(task, "bounty", "minKm", default=None) or task.get("plannedKm")
        if min_km is not None:
            requirements.append(f"里程约 {fmt_amount(min_km, 0)} km")
        if _get(task, "bounty", "pureDrive", default=False):
            requirements.append("全程自驾")
        if requirements:
            lines.append(f"   🛣 {' · '.join(requirements)}")
        lines.append(f"   ⏳ 截止 {fmt_ms(task.get('expiresAt'))}")
    hidden = len(active) - len(shown)
    if hidden > 0:
        lines.append(f"另有 {hidden} 个任务未展示，可在插件配置里调大任务显示数量。")
    if bounties and isinstance(payload.get("nextRefreshAt"), (int, float)):
        lines.append(f"下次刷新 {fmt_ms(payload.get('nextRefreshAt'))}")
    lines.append("请在游戏内或 AnyRoadMP 官方页面完成任务；报名与结算规则以官方为准。")
    return "\n".join(lines)


def format_streams(payload: Mapping[str, Any]) -> str:
    raw = payload.get("streams") if isinstance(payload, Mapping) else None
    streams = [s for s in raw if isinstance(s, Mapping)] if isinstance(raw, list) else []
    if not streams:
        return "📺 当前没有推荐主播。"
    lines = ["📺 AnyRoadMP 推荐主播"]
    for item in streams:
        lines.append(f"• {_cut(item.get('name'), 26, '未命名主播')}（#{_text(item.get('number'))}）")
        url = _text(item.get("url"), "")
        if url:
            lines.append(f"  {url}")
    return "\n".join(lines)


def format_roles(payload: Mapping[str, Any]) -> str:
    raw = payload.get("roles") if isinstance(payload, Mapping) else None
    roles = [r for r in raw if isinstance(r, Mapping)] if isinstance(raw, list) else []
    if not roles:
        return "当前没有公开的官方机构信息。"
    lines = ["🏛 AnyRoadMP 官方机构与招募"]
    for item in roles:
        open_text = "🟢 招募中" if item.get("open") else "⚪ 暂未开放"
        capacity = f" · 在任 {fmt_int(item.get('held'))} 人" if item.get("held") is not None else ""
        if item.get("open") and item.get("quota") is not None:
            remaining = max(0, _int(item.get("quota")) - _int(item.get("held")))
            capacity += f" · 余量 {remaining} 人"
        lines.append(f"• {_cut(item.get('name'), 18, '未命名机构')}｜{open_text}{capacity}")
        caps = item.get("caps")
        if isinstance(caps, list) and caps:
            lines.append(f"  {' / '.join(_cut(cap, 16) for cap in caps[:4])}")
        if item.get("desc"):
            lines.append(f"  {_cut(item.get('desc'), 46)}")
    lines.extend(["", "招募状态与余量以 AnyRoadMP 官网实时信息为准。"])
    return "\n".join(lines)


# --------------------------------------------------------------------------- open API
def format_player_search(payload: Mapping[str, Any], *, keyword: str) -> str:
    rows = payload.get("players") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        rows = payload.get("items") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list) or not rows:
        return f"🔎 没有找到与「{_cut(keyword, 24)}」匹配的公开司机。"
    lines = [f"🔎 司机搜索 · {_cut(keyword, 24)}"]
    for index, item in enumerate(rows[:5], 1):
        if not isinstance(item, Mapping):
            continue
        name = _cut(item.get("name"), 22, "未公开昵称")
        number = item.get("number")
        lines.append(f"{index}. {name}" + (f"（#{number}）" if number is not None else ""))
        meta: list[str] = []
        if item.get("country"):
            meta.append(f"地区 {_cut(item.get('country'), 12)}")
        if item.get("km") is not None:
            meta.append(fmt_km(item.get("km")))
        if item.get("vtc") or item.get("company"):
            meta.append(f"车队 {_cut(item.get('vtc') or item.get('company'), 18)}")
        if meta:
            lines.append("   " + " · ".join(meta))
    return "\n".join(lines)


def format_vtc_search(payload: Mapping[str, Any], *, keyword: str) -> str:
    rows = payload.get("vtcs") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        rows = payload.get("items") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list) or not rows:
        return f"🔎 没有找到与「{_cut(keyword, 24)}」匹配的公开车队。"
    lines = [f"🔎 车队搜索 · {_cut(keyword, 24)}"]
    for index, item in enumerate(rows[:5], 1):
        if not isinstance(item, Mapping):
            continue
        tag = _text(item.get("tag"), "无标签")
        lines.append(f"{index}. [{tag}] {_cut(item.get('name'), 26, '未命名车队')}")
        meta: list[str] = []
        if item.get("members") is not None:
            meta.append(f"{fmt_int(item.get('members'))} 人")
        if item.get("km") is not None:
            meta.append(fmt_km(item.get("km")))
        if meta:
            lines.append("   " + " · ".join(meta))
    return "\n".join(lines)


def format_vtc_detail(payload: Mapping[str, Any]) -> str:
    item = payload.get("vtc") if isinstance(payload, Mapping) and isinstance(payload.get("vtc"), Mapping) else payload
    if not isinstance(item, Mapping):
        return "没有找到这支车队。"
    name = _cut(item.get("name"), 36, "未命名车队")
    lines = [f"🚛 [{_text(item.get('tag'), '无标签')}] {name}"]
    if item.get("id") is not None:
        lines.append(f"车队 ID　{_text(item.get('id'))}")
    if item.get("members") is not None:
        lines.append(f"成员　{fmt_int(item.get('members'))} 人")
    if item.get("km") is not None:
        lines.append(f"里程　{fmt_km(item.get('km'))}")
    if item.get("jobs") is not None:
        lines.append(f"交付　{fmt_int(item.get('jobs'))} 趟")
    if item.get("points") is not None:
        lines.append(f"积分　{fmt_int(item.get('points'))}")
    profile = item.get("description") or item.get("desc") or item.get("bio")
    if profile:
        lines.extend(["", _plain_markdown(profile, 300)])
    return "\n".join(lines)


_LIVE_WRAPPERS = (
    "data",
    "result",
    "response",
    "live",
    "player",
    "driver",
    "status",
    "current",
    "position",
    "pos",
    "location",
    "coordinates",
    "coords",
)


def _live_mappings(payload: Any) -> list[Mapping[str, Any]]:
    """收集开放接口响应里的有效对象；只沿常见数据包络下钻，不扫描任意字段。"""

    found: list[Mapping[str, Any]] = []
    seen: set[int] = set()

    def visit(value: Any, depth: int) -> None:
        if not isinstance(value, Mapping) or depth > 4 or id(value) in seen:
            return
        seen.add(id(value))
        found.append(value)
        for key in _LIVE_WRAPPERS:
            visit(value.get(key), depth + 1)

    visit(payload, 0)
    return found


def _first_live_value(mappings: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> Any:
    for mapping in mappings:
        for key in keys:
            value = mapping.get(key)
            if value is not None:
                return value
    return None


def _first_live_number(mappings: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> float | None:
    for mapping in mappings:
        for key in keys:
            value = mapping.get(key)
            if isinstance(value, bool):
                continue
            number = _num(value)
            if number is not None:
                return number
    return None


def _live_label(value: Any) -> str | None:
    if isinstance(value, Mapping):
        for key in ("name", "nameEn", "name_en", "zh", "en", "title"):
            label = value.get(key)
            if isinstance(label, str) and label.strip():
                return label.strip()
        return None
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        text = str(value).strip()
        return text or None
    return None


def _live_online(mappings: Sequence[Mapping[str, Any]]) -> bool | None:
    for mapping in mappings:
        for key in ("online", "isOnline", "is_online"):
            value = mapping.get(key)
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            if isinstance(value, str):
                folded = value.strip().casefold()
                if folded in {"true", "1", "yes", "online", "active"}:
                    return True
                if folded in {"false", "0", "no", "offline", "inactive"}:
                    return False
    for mapping in mappings:
        for key in ("status", "onlineStatus", "online_status", "state"):
            value = mapping.get(key)
            if not isinstance(value, str):
                continue
            folded = value.strip().casefold()
            if folded in {"online", "active", "connected", "playing", "in_game"}:
                return True
            if folded in {"offline", "inactive", "disconnected", "not_online", "not-playing"}:
                return False
    return None


def _live_timestamp(value: Any) -> int | float | None:
    number = _num(value)
    if number is not None:
        if number <= 0:
            return None
        # 开放接口可能返回秒或毫秒；用数量级归一为毫秒，避免把 2026 年显示成 1970 年。
        return number * 1000 if number < 10_000_000_000 else number
    if isinstance(value, str):
        parsed = _parse_iso(value)
        if parsed is not None:
            return parsed.timestamp() * 1000
    return None


def normalize_official_live(payload: Any, *, driver_id: int | None = None) -> dict[str, Any]:
    """把官方「玩家在线状态」响应归一成制卡与文字共用的小视图。

    公开接口文档尚未固定响应样例，因此这里仅兼容常见的 camelCase / snake_case
    和 data/live/player/position 包络。没有坐标不推断位置；没有状态字段也不猜在线。
    """

    mappings = _live_mappings(payload)
    x_value = _first_live_number(mappings, ("x", "posX", "pos_x", "xCoord", "x_coord"))
    z_value = _first_live_number(mappings, ("z", "posZ", "pos_z", "zCoord", "z_coord"))
    if x_value is None or z_value is None:
        for mapping in mappings:
            pair = _first_live_value((mapping,), ("position", "pos", "coordinates", "coords"))
            if isinstance(pair, Sequence) and not isinstance(pair, (str, bytes, Mapping)) and len(pair) >= 2:
                pair_x, pair_z = _num(pair[0]), _num(pair[1])
                if pair_x is not None and pair_z is not None:
                    x_value, z_value = pair_x, pair_z
                    break

    online = _live_online(mappings)
    if online is None and x_value is not None and z_value is not None:
        # 明确返回了当前位置但没有独立状态字段时，位置本身即表示在线。
        online = True
    heading = _first_live_number(mappings, ("heading", "rotation", "yaw", "direction", "angle"))
    if heading is not None and abs(heading) > 2 * math.pi + 0.01:
        # 与公开路况一致的弧度用于朝向示意；若上游给的是 0–360 度也先归一。
        heading = math.radians(heading)
    timestamp = _live_timestamp(
        _first_live_value(
            mappings,
            ("updatedAt", "updated_at", "ts", "timestamp", "sampledAt", "sampled_at", "lastSeenAt", "last_seen_at"),
        )
    )
    server = _live_label(_first_live_value(mappings, ("server", "serverName", "server_name", "serverId", "server_id")))
    city = _live_label(_first_live_value(mappings, ("cityName", "city_name", "city")))
    if city is None:
        for mapping in mappings:
            location = mapping.get("location")
            if isinstance(location, Mapping):
                city = _live_label(location)
                if city:
                    break
    location = _live_label(_first_live_value(mappings, ("locationName", "location_name", "placeName", "place_name")))
    if location is None:
        raw_location = _first_live_value(mappings, ("location", "place"))
        if isinstance(raw_location, str):
            location = raw_location.strip() or None
    return {
        "driver_id": int(driver_id) if driver_id is not None else None,
        "online": online,
        "server": server,
        "city": city,
        "location": location,
        "x": x_value,
        "y": _first_live_number(mappings, ("y", "posY", "pos_y")),
        "z": z_value,
        "heading": heading,
        "speed": _first_live_number(mappings, ("speed", "speedKmh", "speed_kmh", "truckSpeed", "truck_speed")),
        "ts": timestamp,
    }


def format_location(
    payload: Mapping[str, Any],
    *,
    name: str | None = None,
    driver_id: int | None = None,
    cities: _geo.CitySource = None,
) -> str:
    """把官方在线状态写成可读位置：最近城市、相对方位与附近城市。

    附近城市是基于公开坐标和目录的直线距离估算，不是官方行政区划或导航路线。
    """

    view = normalize_official_live(payload, driver_id=driver_id)
    prefix = f"📍 {name + ' ' if name else ''}"
    server = view.get("server")
    timestamp = view.get("ts")
    if view["online"] is False:
        lines = [prefix + "当前离线", "在线状态　离线"]
        if server:
            lines.append(f"服务器　{_cut(server, 32)}")
        if timestamp is not None:
            lines.append(f"时间　{fmt_ms(timestamp)}（{_clock_hint()}）")
        lines.extend(["", "官方开放接口报告该司机当前离线。"])
        return "\n".join(lines)
    if view["online"] is True and view.get("x") is not None and view.get("z") is not None:
        lines = [prefix + "在线位置", "在线状态　在线"]
        if server:
            lines.append(f"服务器　{_cut(server, 32)}")
        if view.get("city"):
            lines.append(f"官方城市　{_cut(view['city'], 32)}")
        if view.get("location"):
            lines.append(f"官方地点　{_cut(view['location'], 60)}")
        nearby = _geo.nearby_cities(float(view["x"]), float(view["z"]), cities, limit=4)
        if nearby:
            nearest = nearby[0]
            lines.append(f"位置　{_cut(nearest.name, 28)}附近")
            lines.append(f"距市中心　{_geo.distance_label(nearest.distance_km, approximate=True)}（直线）")
            if nearest.direction != "附近":
                lines.append(f"相对位置　司机位于该市{nearest.driver_side}侧")
            others = nearby[1:]
            if others:
                lines.append("附近城市")
                for city in others:
                    detail = _geo.distance_label(city.distance_km, approximate=True)
                    lines.append(f"  {_cut(city.name, 28)}　{city.direction} · {detail}")
        else:
            lines.append("位置　附近城市暂不可用")
        if timestamp is not None:
            lines.append(f"采样　{fmt_ms(timestamp)}（{_clock_hint()}）")
        lines.extend(["", "官方开放 API · 附近城市按公开坐标直线估算。"])
        return "\n".join(lines)
    if view["online"] is True:
        lines = [prefix + "当前在线", "在线状态　在线"]
        if server:
            lines.append(f"服务器　{_cut(server, 32)}")
        if view.get("city"):
            lines.append(f"城市　{_cut(view['city'], 32)}")
        if timestamp is not None:
            lines.append(f"更新时间　{fmt_ms(timestamp)}")
        lines.extend(["", "官方接口已确认在线，但本次响应未返回坐标。"])
        return "\n".join(lines)
    lines = [prefix + "在线状态"]
    if server:
        lines.append(f"服务器　{_cut(server, 32)}")
    if timestamp is not None:
        lines.append(f"更新时间　{fmt_ms(timestamp)}")
    lines.extend(["", "接口已返回，但响应中缺少可识别的在线状态字段。"])
    return "\n".join(lines)


def format_missing_driver() -> str:
    return "还没有指定司机。\n请先绑定：绑定 <司机号>，或在命令后加上司机号，例如：查询 8393。"
