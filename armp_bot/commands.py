"""聊天命令解析：与 AstrBot 解耦，方便单测。"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 旧版统一入口，仅用于向后兼容；帮助和新版入口都直接使用下面的子命令名。
INVOCATION_NAMES: frozenset[str] = frozenset({"armp", "ar", "anyroadmp"})


@dataclass(frozen=True, slots=True)
class CommandInput:
    command: str
    args: tuple[str, ...]


# 别名 -> 规范命令名。大小写不敏感。
ALIASES: dict[str, str] = {
    "帮助": "help",
    "help": "help",
    "菜单": "help",
    "指令": "help",
    "命令": "help",
    "版本": "version",
    "version": "version",
    "关于": "version",
    "绑定": "bind",
    "bind": "bind",
    "解绑": "unbind",
    "unbind": "unbind",
    "我的绑定": "whoami",
    "绑定信息": "whoami",
    "我的司机": "whoami",
    "查询": "profile",
    "查": "profile",
    "档案": "profile",
    "查司机": "profile",
    "司机": "profile",
    "玩家": "profile",
    "profile": "profile",
    "query": "profile",
    "位置": "location",
    "定位": "location",
    "在哪里": "location",
    "where": "location",
    "locate": "location",
    "排行": "ranking",
    "排行榜": "ranking",
    "rank": "ranking",
    "leaderboard": "ranking",
    "司机排行": "ranking",
    "车队榜": "vtc_ranking",
    "车队排行": "vtc_ranking",
    "车队排行榜": "vtc_ranking",
    "vtc排行": "vtc_ranking",
    "vtc榜": "vtc_ranking",
    "vtcrank": "vtc_ranking",
    "救援榜": "rescue",
    "救援排行": "rescue",
    "rescue": "rescue",
    "服务器": "servers",
    "服务器状态": "servers",
    "状态": "servers",
    "servers": "servers",
    "路况": "traffic",
    "在线分布": "traffic",
    "traffic": "traffic",
    "时间": "clock",
    "游戏时间": "clock",
    "时钟": "clock",
    "clock": "clock",
    "活动": "events",
    "活动列表": "events",
    "events": "events",
    "公告": "posts",
    "通知": "posts",
    "动态": "posts",
    "公告列表": "posts",
    "新闻": "posts",
    "posts": "posts",
    "任务": "tasks",
    "赏金任务": "tasks",
    "tasks": "tasks",
    "主播": "streams",
    "直播": "streams",
    "主播列表": "streams",
    "streams": "streams",
    "机构": "roles",
    "职务": "roles",
    "官方机构": "roles",
    "roles": "roles",
    "找司机": "find_driver",
    "搜司机": "find_driver",
    "搜索司机": "find_driver",
    "找玩家": "find_driver",
    "find": "find_driver",
    "找车队": "find_vtc",
    "搜车队": "find_vtc",
    "搜索车队": "find_vtc",
    "车队搜索": "find_vtc",
    "车队": "vtc_tag",
    "查车队": "vtc_tag",
    "vtc": "vtc_tag",
}

# 直接发送的命令名，与 main.py 的 @filter.command("查询", alias=...) 保持一致。
# ``help`` 是 AstrBot 内置指令，不占用；中文「帮助」仍然可用。
DIRECT_COMMAND_NAMES: frozenset[str] = frozenset(ALIASES) - {"help"}


def build_command_entry_pattern() -> str:
    """构造群聊免 ``@`` 入口的正则，匹配条件与 AstrBot 命令过滤器一致。

    只认消息开头的完整命令词，后面必须是空白或消息结束。因此
    ``查询 7021``、``帮助``、``/armp 查询 7021`` 会命中，而
    ``我想查询 7021``、``查询一下`` 和 ``公告栏`` 不会命中。
    半角/全角斜杠可选，英文别名不区分大小写；真正的解析仍交给
    :func:`normalize_command_text` 与 :func:`parse_command`。
    """

    names = sorted(
        DIRECT_COMMAND_NAMES | INVOCATION_NAMES,
        key=lambda name: (-len(name), name),
    )
    alternatives = "|".join(re.escape(name) for name in names)
    return rf"^[ \t]*[/／]?[ \t]*(?i:{alternatives})(?=$|\s)"


COMMAND_ENTRY_PATTERN = build_command_entry_pattern()


def parse_command(raw: str) -> CommandInput | None:
    """把 ``排行 周 里程 2`` 解析为规范命令；非本插件命令返回 None。

    为兼容唤醒前缀，开头的半角或全角斜杠可有可无。
    """

    if not isinstance(raw, str):
        return None
    text = raw.strip()
    # 兼容可能出现的斜杠前缀与全角斜杠；不处理 @ 提及，交给 AstrBot 的唤醒流程。
    while text[:1] in {"/", "／"}:
        text = text[1:].lstrip()
    if not text:
        return None
    parts = text.split()
    command = ALIASES.get(parts[0].casefold())
    if command is None:
        return None
    return CommandInput(command=command, args=tuple(parts[1:]))


def strip_invocation(raw: str, *, names: frozenset[str] = INVOCATION_NAMES) -> str | None:
    """兼容旧版 ``/armp <子命令> ...`` 写法，返回尾部文本。

    AstrBot 的命令过滤器不会改写 ``event.message_str``，因此
    旧入口 ``/armp 查询 8393`` 需要在这里去掉第一段 ``armp``。单独的
    ``armp``（以及 ``/ar`` 等别名）等同于请求帮助。新写法 ``查询 8393``
    不经过这段逻辑，直接交给 :func:`parse_command`。
    """

    if not isinstance(raw, str):
        return None
    text = raw.strip()
    while text[:1] in {"/", "／"}:
        text = text[1:].lstrip()
    if not text:
        return None
    parts = text.split()
    if parts[0].casefold() not in names:
        return None
    tail = " ".join(parts[1:])
    return tail or "帮助"


def normalize_command_text(raw: str) -> str | None:
    """返回可交给 :func:`parse_command` 的文本，新旧入口均可。

    普通聊天保持原样交给解析器判断（随后返回 None）；旧版 ``armp`` 入口
    去掉前缀，新版的直接指令则原样保留。
    """

    if not isinstance(raw, str):
        return None
    tail = strip_invocation(raw)
    return raw if tail is None else tail


def parse_invocation(raw: str) -> CommandInput | None:
    """解析新版直接指令或旧版 ``armp <子命令> ...``，适合测试或 CLI 复用。"""

    text = normalize_command_text(raw)
    return parse_command(text) if text is not None else None
