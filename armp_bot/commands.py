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

# 排行榜参数的唯一词表。解析器与业务层共用，避免“能识别入口、却拆不对参数”。
RANKING_PERIODS: dict[str, str] = {
    "周": "week",
    "本周": "week",
    "week": "week",
    "w": "week",
    "月": "month",
    "本月": "month",
    "month": "month",
    "m": "month",
    "总": "all",
    "总榜": "all",
    "all": "all",
    "total": "all",
    "生涯": "all",
}
RANKING_METRICS: dict[str, str] = {
    "里程": "km",
    "km": "km",
    "公里": "km",
    "distance": "km",
    "趟数": "jobs",
    "趟": "jobs",
    "交付": "jobs",
    "任务": "jobs",
    "jobs": "jobs",
    "job": "jobs",
    "积分": "points",
    "分": "points",
    "points": "points",
    "point": "points",
    "pts": "points",
}
RESCUE_PERIODS: dict[str, str] = {key: value for key, value in RANKING_PERIODS.items() if value in {"week", "month"}}

_ALIASES_BY_LENGTH: tuple[str, ...] = tuple(sorted(ALIASES, key=lambda name: (-len(name), name)))
_RANKING_TOKENS: tuple[str, ...] = tuple(
    sorted({*RANKING_PERIODS, *RANKING_METRICS}, key=lambda token: (-len(token), token))
)
_RESCUE_TOKENS: tuple[str, ...] = tuple(sorted(RESCUE_PERIODS, key=lambda token: (-len(token), token)))

_DRIVER_COMMANDS = frozenset({"bind", "profile", "location"})
_NO_ARGUMENT_COMMANDS = frozenset(
    {"help", "version", "unbind", "whoami", "servers", "traffic", "clock", "streams", "roles"}
)

# 紧凑参数的格式与业务层使用同一套规则。解析器先严格验形，避免把普通聊天
# （如“查询一下”“公告栏”）误当成命令；带空格的历史写法仍由业务层给出用法提示。
_COMPACT_DRIVER_RE = re.compile(r"^#?\d{1,10}$")
_COMPACT_EVENT_ID_RE = re.compile(r"^(?:\d+|[A-Za-z0-9_-]{4,80})$")
_COMPACT_POST_RE = re.compile(r"^(?:\d+|[a-z0-9][a-z0-9-]{1,96})$", re.IGNORECASE)
_COMPACT_SERVER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$", re.IGNORECASE)
_COMPACT_TAG_RE = re.compile(r"^#?[A-Za-z0-9_-]{1,16}$")


def _compact_rank_args(text: str, vocabulary: tuple[str, ...]) -> tuple[str, ...] | None:
    """把 ``周里程1`` 拆成 ``("周", "里程", "1")``；无法完整拆分时返回 None。

    排行榜的周期、指标与页码可以任意省略或换序，因此按已知词汇做最长前缀
    匹配（兼顾 ``本月``/``月``、``points``/``point`` 等前缀重叠）。英文词汇
    不区分大小写；其他字符不做模糊猜测。
    """

    tokens: list[str] = []
    position = 0
    folded = text.casefold()
    while position < len(text):
        if text[position].isdigit():
            end = position + 1
            while end < len(text) and text[end].isdigit():
                end += 1
            tokens.append(text[position:end])
            position = end
            continue
        matched = next(
            (token for token in vocabulary if folded.startswith(token, position)),
            None,
        )
        if matched is None:
            return None
        tokens.append(text[position : position + len(matched)])
        position += len(matched)
    return tuple(tokens)


def is_standard_command_entry(raw: str) -> bool:
    """消息是否也会命中 AstrBot 的标准命令过滤器（有空格/整词、已唤醒）。

    该判断仅用于适配层去重：命中标准入口时交给 ``handle_command``；紧凑写法
    即使随 ``@`` 一起发送，也只由正则入口处理，确保同一条消息只回复一次。
    """

    if not isinstance(raw, str):
        return False
    text = re.sub(r"\s+", " ", raw.strip())
    names = DIRECT_COMMAND_NAMES | INVOCATION_NAMES
    return any(text == name or text.startswith(f"{name} ") for name in names)


def build_command_entry_pattern() -> str:
    """构造群聊免 ``@`` 入口正则；命令与参数之间可有空格，也可紧贴。

    无参数命令只接受整词（避免把“公告栏”当公告），司机/位置允许紧跟
    ``7021`` 或 ``#7021``，榜单允许紧跟周期/指标/页码词，其余带参命令按
    各自参数格式放行。半角/全角斜杠可选，英文别名不区分大小写。
    正则只决定是否交给插件入口，最终语义仍由 :func:`parse_command` 校验。
    """

    def rank_boundary(tokens: tuple[str, ...]) -> str:
        words = "|".join(re.escape(token) for token in tokens)
        # 齿轮式组合：周期/指标/页码可任意省略或换序；整个后缀必须能拆完，
        # 这样“排行周飞1”不会因为首字碰巧是“周”就被误当成命令。
        return rf"(?=$|\s|(?i:(?:{words}|\d+)+(?=$|\s)))"

    suffixes: dict[str, str] = {}
    for command in set(ALIASES.values()):
        if command in _DRIVER_COMMANDS:
            suffix = r"(?=$|\s|#?\d{1,10}(?=$|\s))"
        elif command in {"ranking", "vtc_ranking"}:
            suffix = rank_boundary(_RANKING_TOKENS)
        elif command == "rescue":
            suffix = rank_boundary(_RESCUE_TOKENS)
        elif command == "events":
            suffix = r"(?=$|\s|(?i:\d+|[A-Za-z0-9_-]{4,80})(?=$|\s))"
        elif command == "posts":
            suffix = r"(?=$|\s|(?i:\d+|[a-z0-9][a-z0-9-]{1,96})(?=$|\s))"
        elif command == "tasks":
            suffix = r"(?=$|\s|(?i:[a-z0-9][a-z0-9-]{0,39})(?=$|\s))"
        elif command == "vtc_tag":
            suffix = r"(?=$|\s|#?[A-Za-z0-9_-]{1,16}(?=$|\s))"
        elif command in {"find_driver", "find_vtc"}:
            suffix = r"(?=$|\s|[^\s])"
        elif command in _NO_ARGUMENT_COMMANDS:
            suffix = r"(?=$|\s)"
        else:  # 新增命令时必须显式选择边界，防止悄悄误拦普通聊天。
            raise ValueError(f"missing compact-command boundary for {command}")
        suffixes[command] = suffix

    entries = sorted(ALIASES, key=lambda name: (-len(name), name))
    direct = "|".join(
        rf"(?i:{re.escape(alias)}){suffixes[ALIASES[alias]]}"
        for alias in entries
        # 英文 ``help`` 留给 AstrBot 内置帮助；中文“帮助/菜单”等无参数
        # 别名仍可在未唤醒时直接唤起本插件菜单。
        if alias != "help"
    )
    invocations = sorted(INVOCATION_NAMES, key=lambda name: (-len(name), name))
    legacy = "|".join(re.escape(name) for name in invocations)
    command_initials = sorted({alias[0].casefold() for alias in ALIASES if alias})
    initial_class = "".join(re.escape(char) for char in command_initials)
    # 旧前缀仅在整词或显式斜杠时放行紧凑写法；单独 “armp” 仍直接返回帮助。
    return (
        rf"^(?:[ \t]*[/／]?[ \t]*(?:{direct})"
        rf"|[ \t]*[/／][ \t]*(?i:{legacy})(?=$|\s|[/／]|(?i:[{initial_class}]))"
        rf"|[ \t]*(?i:{legacy})(?=$|\s))"
    )


COMMAND_ENTRY_PATTERN = build_command_entry_pattern()


def parse_command(raw: str) -> CommandInput | None:
    """把 ``排行 周 里程 2`` 或 ``排行周里程2`` 解析为规范命令。

    非本插件命令、以及与命令名连在一起但并非合法紧凑参数的文字返回 None。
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
    folded = text.casefold()
    alias = next((name for name in _ALIASES_BY_LENGTH if folded.startswith(name)), None)
    if alias is None:
        return None
    command = ALIASES[alias]
    remainder = text[len(alias) :]
    if not remainder:
        return CommandInput(command=command, args=())
    if remainder[0].isspace():
        return CommandInput(command=command, args=tuple(remainder.split()))

    # 以下只处理命令与参数紧贴的写法；支持范围与入口正则保持一致。
    if command in _DRIVER_COMMANDS:
        return CommandInput(command=command, args=(remainder,)) if _COMPACT_DRIVER_RE.fullmatch(remainder) else None
    if command in {"ranking", "vtc_ranking"}:
        tokens = _compact_rank_args(remainder, _RANKING_TOKENS)
        return CommandInput(command=command, args=tokens) if tokens is not None else None
    if command == "rescue":
        tokens = _compact_rank_args(remainder, _RESCUE_TOKENS)
        return CommandInput(command=command, args=tokens) if tokens is not None else None
    if command == "events":
        return CommandInput(command=command, args=(remainder,)) if _COMPACT_EVENT_ID_RE.fullmatch(remainder) else None
    if command == "posts":
        return CommandInput(command=command, args=(remainder,)) if _COMPACT_POST_RE.fullmatch(remainder) else None
    if command == "tasks":
        return CommandInput(command=command, args=(remainder,)) if _COMPACT_SERVER_RE.fullmatch(remainder) else None
    if command == "vtc_tag":
        return CommandInput(command=command, args=(remainder,)) if _COMPACT_TAG_RE.fullmatch(remainder) else None
    if command in {"find_driver", "find_vtc"}:
        return CommandInput(command=command, args=tuple(remainder.split()))
    if command in _NO_ARGUMENT_COMMANDS:
        return None
    raise ValueError(f"missing compact-command parser for {command}")


def strip_invocation(raw: str, *, names: frozenset[str] = INVOCATION_NAMES) -> str | None:
    """兼容旧版 ``/armp <子命令> ...``（含 ``/armp查询7021``）写法，返回尾部文本。

    AstrBot 的命令过滤器不会改写 ``event.message_str``，因此
    旧入口 ``/armp 查询 8393`` 需要在这里去掉第一段 ``armp``。单独的
    ``armp``（以及 ``/ar`` 等别名）等同于请求帮助。新写法 ``查询 8393``
    不经过这段逻辑，直接交给 :func:`parse_command`。
    """

    if not isinstance(raw, str):
        return None
    text = raw.strip()
    explicit_slash = text[:1] in {"/", "／"}
    while text[:1] in {"/", "／"}:
        text = text[1:].lstrip()
    if not text:
        return None
    folded = text.casefold()
    name = next((item for item in sorted(names, key=len, reverse=True) if folded.startswith(item.casefold())), None)
    if name is None:
        return None
    tail = text[len(name) :]
    if not tail:
        return "帮助"
    if tail[0].isspace():
        return " ".join(tail.split()) or "帮助"
    # 不带空格的旧前缀只认显式斜杠，避免把 armpfoo 之类的普通英文词当命令。
    if not explicit_slash:
        return None
    tail = tail.lstrip("/／ \t")
    return tail if tail and parse_command(tail) is not None else None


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
