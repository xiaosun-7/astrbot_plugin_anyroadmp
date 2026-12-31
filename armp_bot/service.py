"""命令业务层：参数校验、资料聚合、绑定与格式化。"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import formatters as ui
from .bindings import Binding, BindingStore
from .client import AnyRoadMPClient
from .commands import RANKING_METRICS, RANKING_PERIODS, RESCUE_PERIODS, CommandInput, parse_command
from .config import Settings
from .errors import AnyRoadMPError, BindingError, ConfigurationError, InputError, NotFoundError, OpenApiNotConfigured

LOGGER = logging.getLogger(__name__)
_WARMUP_CONCURRENCY = 6
_WARMUP_DRIVERS = 5
_WARMUP_POST_DETAILS = 3
# 已绑定司机的 driver_id 与昵称已在本地；基础资料只用于补充加入日期等展示字段。
# 三段档案就绪后再给基础资料至多一小段额外等待，慢请求继续在后台完成，不拖住整条回复。
_PROFILE_ACCOUNT_WAIT_SECONDS = 0.25
# 相同位置、相同展示秒级的新鲜度只编码一次。持有最近少量 PNG，内存上限清晰。
_LOCATION_RENDER_CACHE_SIZE = 24

_NUMBER_RE = re.compile(r"^#?(\d{1,10})$")
_POSITIVE_INT_RE = re.compile(r"^\d{1,4}$")
_SERVER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
_POST_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,96}$")
_TAG_RE = re.compile(r"^#?([A-Za-z0-9_-]{1,16})$")

_RANK_USAGE = "用法：排行 [周|月|总] [里程|趟数|积分] [页码]\n例如：排行 周 里程 2"
_VTC_RANK_USAGE = "用法：车队榜 [周|月|总] [里程|趟数|积分] [页码]\n例如：车队榜 月 积分 1"
_RESCUE_USAGE = "用法：救援榜 [周|月] [页码]\n例如：救援榜 周 2"
_PERIODS = RANKING_PERIODS
_METRICS = RANKING_METRICS
_RESCUE_PERIODS = RESCUE_PERIODS


@dataclass(frozen=True, slots=True)
class CommandReply:
    """一次命令回复：文字始终可用于降级，PNG 仅在图片卡片成功生成时存在。"""

    text: str
    image_png: bytes | None = None


class AnyRoadMPService:
    def __init__(
        self,
        settings: Settings,
        *,
        client: AnyRoadMPClient | None = None,
        base_dir: Path | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.client = client or AnyRoadMPClient(settings, base_dir=base_dir)
        self.bindings = BindingStore(Path(base_dir) / "bindings.json") if base_dir is not None else None
        self._clock = clock
        self._background: set[asyncio.Task[Any]] = set()
        self._location_images: OrderedDict[tuple[Any, ...], bytes] = OrderedDict()

    async def close(self) -> None:
        pending = list(self._background)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._location_images.clear()
        await self.client.close()

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    @staticmethod
    def _freshness_bucket(now_ms: int, sampled_ms: float | None) -> int | None:
        """与卡面倒计时标签同粒度；同一标签对应的字节可直接复用。"""

        if sampled_ms is None or sampled_ms <= 0:
            return None
        age = max(0.0, (now_ms - sampled_ms) / 1000)
        if age < 1:
            return 0
        if age < 60:
            return int(age)
        if age < 3600:
            return 60 + int(age // 60)
        if age < 86400:
            return 3660 + int(age // 3600)
        return 76260 + int(age // 86400)

    # ------------------------------------------------------------------ latency helpers
    def _consume_background_result(self, task: asyncio.Task[Any]) -> None:
        self._background.discard(task)
        if task.cancelled():
            return
        try:
            error = task.exception()
        except asyncio.CancelledError:
            return
        if error is not None:
            LOGGER.debug("AnyRoadMP background task failed: %s", type(error).__name__)

    def _spawn_background(self, coroutine: Any) -> asyncio.Task[Any]:
        task: asyncio.Task[Any] = asyncio.create_task(coroutine)
        self._background.add(task)
        task.add_done_callback(self._consume_background_result)
        return task

    async def _warm_profile(self, driver_id: int) -> None:
        """同时预热档案三段数据；任何一段失败都只影响该段，不抛出到主流程。"""

        try:
            await asyncio.gather(
                self.client.career(driver_id),
                self.client.licence(driver_id),
                self.client.standing(driver_id),
                return_exceptions=True,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.debug("AnyRoadMP profile warmup failed: %s", type(exc).__name__)
        self._flush_client_snapshot()

    def _flush_client_snapshot(self) -> None:
        """把刚预热的公开结果写入磁盘，避免进程被直接结束时丢失热缓存。"""

        flush = getattr(self.client, "flush_snapshot", None)
        if not callable(flush):
            return
        try:
            flush()
        except Exception as exc:
            LOGGER.debug("AnyRoadMP snapshot flush failed: %s", type(exc).__name__)

    def start_warmup(self) -> asyncio.Task[Any] | None:
        """在插件就绪后把常用查询放到后台预热，立即返回。"""

        if not self.settings.startup_warmup or self.settings.cache_ttl_seconds <= 0:
            return None
        return self._spawn_background(self.warmup())

    async def warmup(self) -> None:
        """预热常用公开页面、排行榜与最近绑定司机的档案。

        单个请求失败静默跳过；所有结果复用同一内存缓存和网络连接池。
        并发上限用于避免刚上线时把压力一次性全部推给上游站点。
        """

        if not self.settings.startup_warmup or self.settings.cache_ttl_seconds <= 0:
            return
        semaphore = asyncio.Semaphore(_WARMUP_CONCURRENCY)

        async def guarded(loader: Callable[[], Any]) -> Any:
            async with semaphore:
                try:
                    return await loader()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    LOGGER.debug("AnyRoadMP warmup skipped one endpoint: %s", type(exc).__name__)
                    return None

        # 最近绑定司机的完整档案排在最前；其中司机号到账号的基础资料也必须预热，
        # 否则首次「查询」会被这一路遗漏的冷请求拖慢。每组四项受并发信号量保护。
        jobs: list[Callable[[], Any]] = []
        try:
            if self.bindings is not None:
                for binding in await self.bindings.recent(limit=_WARMUP_DRIVERS):
                    number, driver_id = int(binding.number), int(binding.driver_id)
                    jobs.extend(
                        (
                            lambda number=number: self.client.account_by_number(number),
                            lambda driver_id=driver_id: self.client.career(driver_id),
                            lambda driver_id=driver_id: self.client.licence(driver_id),
                            lambda driver_id=driver_id: self.client.standing(driver_id),
                        )
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # 绑定文件异常留给明确的命令反馈；不阻断公共数据预热。
            LOGGER.debug("AnyRoadMP warmup skipped bindings: %s", type(exc).__name__)

        jobs.extend(
            (
                self.client.servers,
                self.client.live,
                self.client.catalog,
                self.client.events,
                self.client.posts,
                lambda: self.client.tasks(self.settings.default_server or None),
                lambda: self.client.leaderboard("week", "km"),
                lambda: self.client.vtc_rankings("week", "km"),
                lambda: self.client.rescue_rankings("week"),
                self.client.streams,
                self.client.roles,
            )
        )
        await asyncio.gather(*(guarded(job) for job in jobs))

        # 列表返回的文章不含正文；只预热最新的几篇详情，不猜测或请求全部历史文章。
        try:
            posts_payload = await guarded(self.client.posts)
            posts = ui.ordered_posts(posts_payload)[:_WARMUP_POST_DETAILS] if isinstance(posts_payload, Mapping) else []
            slugs = [str(item.get("slug") or "") for item in posts if isinstance(item, Mapping)]
            slugs = [slug for slug in slugs if _POST_SLUG_RE.fullmatch(slug)]
            await asyncio.gather(*(guarded(lambda slug=slug: self.client.post(slug)) for slug in slugs))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.debug("AnyRoadMP warmup skipped post details: %s", type(exc).__name__)
        self._flush_client_snapshot()

    # ------------------------------------------------------------------ entry
    async def handle_text(self, raw: str, binding_key: str) -> str:
        """处理一条可能的命令；非命令返回空字符串。所有业务错误变成友好提示。"""

        parsed = parse_command(raw)
        if parsed is None:
            return ""
        try:
            return (await self._run(parsed, binding_key, with_images=False)).text
        except AnyRoadMPError as exc:
            return f"⚠️ {exc}"

    async def handle_message(self, raw: str, binding_key: str) -> CommandReply:
        """同 :meth:`handle_text`；路况、位置、服务器按各自配置返回图片或文字。"""

        parsed = parse_command(raw)
        if parsed is None:
            return CommandReply("")
        try:
            return await self._run(parsed, binding_key, with_images=True)
        except AnyRoadMPError as exc:
            return CommandReply(f"⚠️ {exc}")

    async def dispatch(self, command: CommandInput, binding_key: str) -> str:
        return (await self._run(command, binding_key, with_images=True)).text

    async def _run(self, command: CommandInput, binding_key: str, *, with_images: bool) -> CommandReply:
        # 三条指令的展示方式分别生效；某个接入端只收文字时也不会触发任何绘制。
        servers_image = with_images and self.settings.display_servers == "image"
        traffic_image = with_images and self.settings.display_traffic == "image"
        location_image = with_images and self.settings.display_location == "image"
        handlers: dict[str, Callable[[CommandInput, str], Any]] = {
            "help": self._help,
            "version": self._version,
            "bind": self._bind,
            "unbind": self._unbind,
            "whoami": self._whoami,
            "profile": self._profile,
            "location": lambda item, key: self._location(item, key, with_image=location_image),
            "ranking": self._ranking,
            "vtc_ranking": self._vtc_ranking,
            "rescue": self._rescue,
            "servers": lambda item, key: self._servers(item, key, with_image=servers_image),
            "traffic": lambda item, key: self._traffic(item, key, with_image=traffic_image),
            "clock": self._clock_command,
            "events": self._events,
            "posts": self._posts,
            "tasks": self._tasks,
            "streams": self._streams,
            "roles": self._roles,
            "find_driver": self._find_driver,
            "find_vtc": self._find_vtc,
            "vtc_tag": self._vtc_tag,
        }
        handler = handlers.get(command.command)
        if handler is None:
            raise InputError("暂不支持这条命令，发送「帮助」查看可用指令。")
        result = await handler(command, binding_key)
        return result if isinstance(result, CommandReply) else CommandReply(str(result))

    @staticmethod
    async def _render_card(renderer_name: str, *args: Any, **kwargs: Any) -> bytes | None:
        """在线程中绘制 PNG；缺字体、缺 Pillow 或绘制异常都只降级图片，不影响文字。"""

        try:
            from . import cards

            renderer = getattr(cards, renderer_name)
            return await asyncio.to_thread(renderer, *args, **kwargs)
        except Exception as exc:
            LOGGER.warning("AnyRoadMP 图片卡片不可用，已回退为文字：%s", type(exc).__name__)
            return None

    # ------------------------------------------------------------------ static
    async def _help(self, command: CommandInput, key: str) -> str:
        if command.args:
            raise InputError("用法：帮助")
        return ui.format_help()

    async def _version(self, command: CommandInput, key: str) -> str:
        if command.args:
            raise InputError("用法：版本")
        return ui.format_version()

    @staticmethod
    def _no_args(args: Sequence[str], usage: str) -> None:
        if args:
            raise InputError(usage)

    @staticmethod
    def _driver_number(token: str) -> int:
        match = _NUMBER_RE.match(token.strip())
        if not match:
            raise InputError("司机号应为 1–10 位数字，例如：8393。")
        number = int(match.group(1))
        if number <= 0:
            raise InputError("司机号应为正整数。")
        return number

    def _binding_store(self) -> BindingStore:
        if self.bindings is None:
            raise BindingError("绑定存储尚未初始化，请在 AstrBot 中加载插件后再试。")
        return self.bindings

    async def _get_binding(self, key: str) -> Binding | None:
        return await self._binding_store().get(key)

    async def _resolve_driver(self, args: Sequence[str], key: str) -> tuple[int, Binding | None]:
        if len(args) > 1:
            raise InputError("一次只能查询一位司机，请只提供一个司机号。")
        if args:
            return self._driver_number(args[0]), None
        binding = await self._get_binding(key)
        if binding is None:
            raise InputError("还没有指定司机。\n请先发送「绑定 <司机号>」，或在命令后加上司机号。")
        return binding.number, binding

    # ------------------------------------------------------------------ binding
    async def _bind(self, command: CommandInput, key: str) -> str:
        if len(command.args) != 1:
            raise InputError("用法：绑定 <司机号>\n司机号是 AnyRoadMP 个人主页上的编号，不是 64 位 Steam ID。")
        number = self._driver_number(command.args[0])
        store = self._binding_store()
        previous = await store.get(key)
        account = await self.client.account_by_number(number)
        driver_id = account.get("id")
        if driver_id is None:
            # 官方资料偶尔只返回 account 嵌套对象；不因字段位置差异中断绑定。
            nested = account.get("account")
            account = nested if isinstance(nested, Mapping) else account
            driver_id = account.get("id")
        if driver_id is None:
            raise BindingError("司机资料缺少账号标识，暂时不能绑定，请稍后再试。")
        name = str(
            account.get("name") or account.get("nickname") or (previous.name if previous else "") or "未公开昵称"
        )
        binding = await store.bind(
            key,
            number=number,
            driver_id=int(driver_id),
            name=name,
            bound_at=float(self._clock()),
        )
        if self.settings.cache_ttl_seconds > 0:
            # 绑定成功后就把档案放进热缓存；用户下一条命令通常不用等三段回源。
            self._spawn_background(self._warm_profile(binding.driver_id))
        return ui.format_bind_success(binding.number, binding.name, updated=previous is not None)

    async def _unbind(self, command: CommandInput, key: str) -> str:
        self._no_args(command.args, "用法：解绑")
        existed = await self._binding_store().unbind(key)
        return ui.format_unbind(existed)

    async def _whoami(self, command: CommandInput, key: str) -> str:
        self._no_args(command.args, "用法：我的绑定")
        return ui.format_whoami(await self._get_binding(key))

    # ------------------------------------------------------------------ driver
    @staticmethod
    def _account_view(payload: Any) -> Mapping[str, Any]:
        """兼容官方接口的扁平账号和 ``{"account": {...}}`` 两种外层结构。"""

        if not isinstance(payload, Mapping):
            raise NotFoundError("这名司机的公开资料暂时不完整，请稍后再试。")
        nested = payload.get("account")
        if isinstance(nested, Mapping) and payload.get("id") is None:
            return nested
        return payload

    @classmethod
    def _account_identity(cls, payload: Any) -> tuple[int, str]:
        account = cls._account_view(payload)
        raw_id = account.get("id")
        if raw_id is None and account is payload:
            # 极少数历史响应把纯数字账号放在 account 字段里，而不是嵌套对象。
            wrapped_id = payload.get("account")
            if isinstance(wrapped_id, (int, str)):
                raw_id = wrapped_id
        if raw_id is None:
            raise NotFoundError("这名司机的公开资料暂时不完整，请稍后再试。")
        try:
            driver_id = int(raw_id)
        except (TypeError, ValueError) as exc:
            raise NotFoundError("这名司机的公开资料暂时不完整，请稍后再试。") from exc
        name = str(account.get("name") or account.get("nickname") or "")
        return driver_id, name

    async def _account_identity_by_number(self, number: int) -> tuple[int, str]:
        return self._account_identity(await self.client.account_by_number(number))

    async def _profile(self, command: CommandInput, key: str) -> str:
        number, binding = await self._resolve_driver(command.args, key)
        unavailable = False
        if binding is None:
            account = self._account_view(await self.client.account_by_number(number))
            driver_id = account.get("id", account.get("account"))
            if driver_id is None:
                raise NotFoundError("这名司机的公开资料暂时不完整，请稍后再试。")
            results = await asyncio.gather(
                self.client.career(driver_id),
                self.client.licence(driver_id),
                self.client.standing(driver_id),
                return_exceptions=True,
            )
        else:
            # 已绑定：driver_id 已在本地，把基础资料也放进同一次并发，既不用等账号查询
            # 才启动三段档案请求，也能继续取得加入日期等基础字段。
            driver_id = binding.driver_id
            account_task = self._spawn_background(self.client.account_by_number(number))
            results = await asyncio.gather(
                self.client.career(driver_id),
                self.client.licence(driver_id),
                self.client.standing(driver_id),
                return_exceptions=True,
            )
            try:
                account_result: Any = await asyncio.wait_for(
                    asyncio.shield(account_task), timeout=_PROFILE_ACCOUNT_WAIT_SECONDS
                )
                account_pending = False
            # Python 3.10 的 asyncio.wait_for 仍抛出 asyncio.TimeoutError，且它与
            # 内置 TimeoutError 不是同一个类；写成别名在两代运行时都匹配。
            except asyncio.TimeoutError:
                # 未被取消的后台任务会继续完成并写入单飞缓存，下一条查询直接命中。
                account_result = None
                account_pending = True
                unavailable = True
            except Exception as exc:
                account_result = exc
                account_pending = False
            if account_pending:
                account = {"id": driver_id, "name": binding.name, "number": binding.number}
            elif isinstance(account_result, BaseException):
                if not isinstance(account_result, AnyRoadMPError):
                    raise account_result
                account = {"id": driver_id, "name": binding.name, "number": binding.number}
                unavailable = True
            else:
                account = self._account_view(account_result)
        values: list[Any] = []
        for result in results:
            if isinstance(result, BaseException):
                if not isinstance(result, AnyRoadMPError):
                    raise result
                values.append(None)
                unavailable = True
            else:
                values.append(result)
        text = ui.format_profile(account, values[0], values[1], values[2])
        if unavailable:
            text += "\n\n注：部分公开资料暂时没有取到，以上仅展示已获取的内容。"
        return text

    async def _location(self, command: CommandInput, key: str, *, with_image: bool = True) -> CommandReply:
        number, binding = await self._resolve_driver(command.args, key)
        if not self.settings.open_api_enabled:
            raise OpenApiNotConfigured()
        if not self.settings.armp_key_id:
            raise ConfigurationError("已启用「官方开放接口」，但还没填 Key ID。")
        if not self.settings.armp_private_key_path:
            raise ConfigurationError("已启用「官方开放接口」，但还没填 Ed25519 私钥路径。")
        if binding is not None:
            driver_id, name = binding.driver_id, binding.name
        else:
            # 官方个人定位接口需要账号 ID；公开司机号先解析身份，再调官方在线状态。
            driver_id, name = await self._account_identity_by_number(number)
        # 城市目录与实时位置并行获取；目录暂时失败只降级为“附近城市暂不可用”，不拖垮官方位置。
        live_result, catalog_result = await asyncio.gather(
            self.client.open_player_live(int(driver_id)), self.client.catalog(), return_exceptions=True
        )
        if isinstance(live_result, BaseException):
            raise live_result
        live = live_result
        cities = catalog_result if isinstance(catalog_result, Mapping) else {}
        view = ui.normalize_official_live(live, driver_id=int(driver_id))
        text = ui.format_location(view, name=name, driver_id=int(driver_id), cities=cities)
        image = None
        if with_image:
            now_ms = self._now_ms()
            cache_enabled = self.settings.cache_ttl_seconds > 0
            cache_key = (
                int(driver_id),
                int(number),
                name,
                view.get("online"),
                view.get("x"),
                view.get("z"),
                view.get("server"),
                view.get("ts"),
                self._freshness_bucket(now_ms, ui._num(view.get("ts"))),
            )
            image = self._location_images.get(cache_key) if cache_enabled else None
            if image is not None:
                self._location_images.move_to_end(cache_key)
            else:
                image = await self._render_card(
                    "render_location_card",
                    view,
                    int(driver_id),
                    name=name,
                    driver_number=int(number),
                    now_ms=now_ms,
                    cities=cities,
                )
                if image is not None and cache_enabled:
                    self._location_images[cache_key] = image
                    while len(self._location_images) > _LOCATION_RENDER_CACHE_SIZE:
                        self._location_images.popitem(last=False)
        return CommandReply(text, image)

    # ------------------------------------------------------------------ rankings
    @staticmethod
    def _rank_args(
        args: Sequence[str],
        *,
        usage: str,
        periods: Mapping[str, str],
        metrics: Mapping[str, str],
        allow_metric: bool = True,
    ) -> tuple[str, str, int]:
        period, metric, page = "week", "km", 1
        seen_period = seen_metric = False
        for token in args:
            folded = token.casefold()
            if folded in periods:
                if seen_period:
                    raise InputError("周期只需提供一次。\n" + usage)
                period, seen_period = periods[folded], True
            elif allow_metric and folded in metrics:
                if seen_metric:
                    raise InputError("排行指标只需提供一次。\n" + usage)
                metric, seen_metric = metrics[folded], True
            elif _POSITIVE_INT_RE.fullmatch(folded):
                value = int(folded)
                if value < 1:
                    raise InputError("页码从 1 开始。\n" + usage)
                page = value
            else:
                raise InputError("有无法识别的参数。\n" + usage)
        return period, metric, page

    async def _ranking(self, command: CommandInput, key: str) -> str:
        period, metric, page = self._rank_args(command.args, usage=_RANK_USAGE, periods=_PERIODS, metrics=_METRICS)
        payload = await self.client.leaderboard(period, metric)
        result = ui.format_driver_ranking(
            payload, period=period, metric=metric, page=page, page_size=self.settings.leaderboard_page_size
        )
        return result

    async def _vtc_ranking(self, command: CommandInput, key: str) -> str:
        period, metric, page = self._rank_args(command.args, usage=_VTC_RANK_USAGE, periods=_PERIODS, metrics=_METRICS)
        payload = await self.client.vtc_rankings(period, metric)
        return ui.format_vtc_ranking(
            payload, period=period, metric=metric, page=page, page_size=self.settings.leaderboard_page_size
        )

    async def _rescue(self, command: CommandInput, key: str) -> str:
        period, _, page = self._rank_args(
            command.args, usage=_RESCUE_USAGE, periods=_RESCUE_PERIODS, metrics={}, allow_metric=False
        )
        payload = await self.client.rescue_rankings(period)
        return ui.format_rescue_ranking(
            payload, period=period, page=page, page_size=self.settings.leaderboard_page_size
        )

    # ------------------------------------------------------------------ online
    async def _servers(self, command: CommandInput, key: str, *, with_image: bool = True) -> CommandReply:
        self._no_args(command.args, "用法：服务器")
        payload = await self.client.servers()
        text = ui.format_servers(payload)
        image = await self._render_card("render_servers_card", payload) if with_image else None
        return CommandReply(text, image)

    async def _traffic(self, command: CommandInput, key: str, *, with_image: bool = True) -> CommandReply:
        self._no_args(command.args, "用法：路况")
        live, catalog = await asyncio.gather(self.client.live(), self.client.catalog())
        cities = catalog.get("cities") if isinstance(catalog, Mapping) else []
        city_items = cities if isinstance(cities, list) else []
        now_ms = self._now_ms()
        text = ui.format_traffic(live, city_items, limit=6, now_ms=now_ms)
        image = (
            await self._render_card(
                "render_traffic_card",
                live,
                city_items,
                limit=6,
                now_ms=now_ms,
                all_labels=self.settings.traffic_all_labels,
            )
            if with_image
            else None
        )
        return CommandReply(text, image)

    async def _clock_command(self, command: CommandInput, key: str) -> str:
        self._no_args(command.args, "用法：时间")
        return ui.format_game_time(await self.client.live(), now_ms=self._now_ms())

    # ------------------------------------------------------------------ community
    async def _events(self, command: CommandInput, key: str) -> str:
        if len(command.args) > 1:
            raise InputError("用法：活动 [序号或活动 ID]")
        payload = await self.client.events()
        now = self._now_ms()
        if not command.args:
            return ui.format_events(payload, limit=self.settings.event_limit, now_ms=now)
        token = command.args[0]
        if token.isdigit():
            index = int(token)
            ordered = ui.ordered_events(payload, now_ms=now)
            if index < 1 or index > len(ordered):
                raise InputError(f"活动序号超出范围：当前共有 {len(ordered)} 场活动。")
            return ui.format_event_detail(ordered[index - 1][0], now_ms=now)
        if not _EVENT_ID_RE.fullmatch(token):
            raise InputError("活动 ID 格式不正确，请发送「活动」查看列表后用序号查询。")
        detail = await self.client.event(token)
        return ui.format_event_detail(detail, now_ms=now)

    async def _posts(self, command: CommandInput, key: str) -> str:
        if len(command.args) > 1:
            raise InputError("用法：公告 [序号或 slug]")
        payload = await self.client.posts()
        if not command.args:
            return ui.format_posts(payload)
        token = command.args[0]
        if token.isdigit():
            index = int(token)
            posts = ui.ordered_posts(payload)
            if index < 1 or index > len(posts):
                raise InputError(f"公告序号超出范围：当前共有 {len(posts)} 篇公告与动态。")
            slug = str(posts[index - 1].get("slug") or "")
        else:
            slug = token.casefold()
        if not _POST_SLUG_RE.fullmatch(slug):
            raise InputError("公告 slug 格式不正确，请发送「公告」查看列表。")
        detail = await self.client.post(slug)
        return ui.format_post_detail(detail)

    async def _tasks(self, command: CommandInput, key: str) -> str:
        if len(command.args) > 1:
            raise InputError("用法：任务 [服务器 ID]\n例如：任务 asia-prod-1")
        requested: str | None = None
        if command.args:
            requested = command.args[0].casefold()
            if not _SERVER_RE.fullmatch(requested):
                raise InputError("服务器 ID 格式不正确，例如：asia-prod-1。")
        server = requested or self.settings.default_server or None
        payload = await self.client.tasks(server)
        servers = payload.get("servers") if isinstance(payload, Mapping) else None
        actual = server or (str(servers[0]) if isinstance(servers, list) and servers else "默认节点")
        return ui.format_tasks(payload, server=actual, limit=self.settings.task_limit, now_ms=self._now_ms())

    async def _streams(self, command: CommandInput, key: str) -> str:
        self._no_args(command.args, "用法：主播")
        return ui.format_streams(await self.client.streams())

    async def _roles(self, command: CommandInput, key: str) -> str:
        self._no_args(command.args, "用法：机构")
        return ui.format_roles(await self.client.roles())

    # ------------------------------------------------------------------ official open API
    async def _find_driver(self, command: CommandInput, key: str) -> str:
        if not command.args:
            raise InputError("用法：找司机 <昵称关键词>\n这是「官方开放接口」功能，由管理员开启后可用。")
        keyword = " ".join(command.args).strip()
        if len(keyword) > 50:
            raise InputError("搜索关键词请控制在 50 个字符以内。")
        payload = await self.client.open_search_players(keyword, limit=5)
        return ui.format_player_search(payload, keyword=keyword)

    async def _find_vtc(self, command: CommandInput, key: str) -> str:
        if not command.args:
            raise InputError("用法：找车队 <名称关键词>\n这是「官方开放接口」功能，由管理员开启后可用。")
        keyword = " ".join(command.args).strip()
        if len(keyword) > 50:
            raise InputError("搜索关键词请控制在 50 个字符以内。")
        payload = await self.client.open_search_vtcs(keyword, limit=5)
        return ui.format_vtc_search(payload, keyword=keyword)

    async def _vtc_tag(self, command: CommandInput, key: str) -> str:
        if len(command.args) != 1:
            raise InputError("用法：车队 <标签>\n例如：车队 CITG")
        match = _TAG_RE.fullmatch(command.args[0])
        if not match:
            raise InputError("车队标签应为 1–16 位字母、数字、下划线或连字符。")
        payload = await self.client.open_vtc_by_tag(match.group(1))
        return ui.format_vtc_detail(payload)
