from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from nonebot import get_plugin_config, logger, on_command
from nonebot.adapters import Bot, Event, Message
from nonebot.adapters.onebot.v11.exception import ApiNotAvailable, NetworkError
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from . import consts
from .config import Config
from .game.amount import AmountError
from .game.engine import GameEngine, GameError, GameState, QuoteStats, get_engine
from .models import Order, OrderKind, OrderStatus, Side
from .services.openmeteo import get_client
from .services.provinces import Province, province_names, resolve_province
from .services.regions import resolve_province_or_city
from .services.weather import build_weather_report, format_weather_report
from .transport import chart_message, event_account, send_host_menu, supported_message

CHART_SEND_ATTEMPTS = 2
CHART_SEND_RETRY_DELAY = 0.8
_RETRYABLE_SEND_ERRORS: tuple[type[BaseException], ...] = (
    NetworkError,
    ApiNotAvailable,
    asyncio.TimeoutError,
    TimeoutError,
    ConnectionError,
)

_legacy_commands = get_plugin_config(Config).weather_fighter_legacy_commands
COMMAND_TRIGGERS: dict[str, tuple[str, ...]] = {}

_BOUND_ALIASES = {
    "帮助": "help",
    "help": "help",
    "?": "help",
    "菜单": "help",
    "menu": "help",
    "菜单帮助": "help",
    "行情": "quote",
    "天气": "quote",
    "大盘": "quote",
    "k线": "quote",
    "查天气": "quote",
    "气温": "quote",
    "天气查询": "quote",
    "买入": "buy",
    "卖出": "sell",
    "平仓": "close",
    "到价": "order",
    "挂单": "order",
    "挂": "order",
    "撤单": "cancel",
    "取消挂单": "cancel",
    "倍数": "leverage",
    "杠杆": "leverage",
    "倍率": "leverage",
}

__all__ = [
    "run_bound_command",
    "help_cmd",
    "weather_cmd",
    "long_cmd",
    "short_cmd",
    "close_cmd",
    "order_cmd",
    "cancel_cmd",
    "leverage_cmd",
]

LONG_WORDS = {"买入"}
SHORT_WORDS = {"卖出"}
CLOSE_WORDS = {"平", "平仓"}
LEVERAGE_WORDS = {"倍数", "杠杆", "倍率"}
LEVERAGE_PATTERN = re.compile(r"([0-9]+(?:\.[0-9]+)?)(?:倍|[xX])")


@dataclass(frozen=True)
class _Reply:
    text: str
    png: bytes | None = None


def _command(name: str, legacy: set[str], *aliases: str) -> type[Matcher]:
    triggers = (*aliases, *sorted(legacy)) if _legacy_commands else aliases
    COMMAND_TRIGGERS[name] = tuple(dict.fromkeys((name, *triggers)))
    command_aliases: set[str | tuple[str, ...]] = set(triggers)
    return on_command(
        name,
        aliases=command_aliases,
        rule=supported_message,
        priority=10,
        block=True,
    )


help_cmd = _command("天气战士", {consts.CMD_HELP, "help", "?"}, "天气战士帮助")
weather_cmd = _command(
    "天气战士行情",
    {consts.CMD_WEATHER, "行情", "大盘", "K线", "k线", "查天气", "气温", "天气查询"},
    "天气战士天气",
    "天气战士大盘",
    "天气战士K线",
)
long_cmd = _command("天气战士买入", {consts.CMD_LONG})
short_cmd = _command("天气战士卖出", {consts.CMD_SHORT})
close_cmd = _command("天气战士平仓", {consts.CMD_CLOSE})
order_cmd = _command("天气战士到价", {consts.CMD_ORDER, "挂单", "挂"}, "天气战士挂单")
cancel_cmd = _command("天气战士撤单", {consts.CMD_CANCEL, "取消挂单"})
leverage_cmd = _command("天气战士倍数", {consts.CMD_LEVERAGE, "杠杆", "倍率"}, "天气战士杠杆")


def _bound_name(name: str) -> str | None:
    value = str(name or "").strip()
    if value.startswith("/"):
        value = value[1:].strip()
    value = value.removeprefix("天气战士").strip()
    if not value:
        return "help"
    return _BOUND_ALIASES.get(value.casefold())


def _bound_id(value: str, label: str) -> str:
    raw = str(value or "").strip()
    if not raw or not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"{label} 必须是已核验的纯数字 QQ 或群号")
    return raw


def _bound_group(group_id: str | None) -> str | None:
    if group_id is None:
        return None
    raw = str(group_id).strip()
    if not raw:
        return None
    return _bound_id(raw, "group_id")


def _province_list() -> str:
    return "、".join(province_names())


def _split_leverage(rest: list[str]) -> tuple[float | None, list[str]]:
    leverage: float | None = None
    remaining: list[str] = []
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in LEVERAGE_WORDS:
            if index + 1 >= len(rest):
                raise AmountError("倍数写法：倍数 5")
            try:
                leverage = float(rest[index + 1].removesuffix("倍"))
            except ValueError as exc:
                raise AmountError("倍数格式不对捏，例如：倍数 5") from exc
            index += 2
            continue
        match = LEVERAGE_PATTERN.fullmatch(token)
        if match:
            leverage = float(match.group(1))
            index += 1
            continue
        remaining.append(token)
        index += 1
    return leverage, remaining


def _split_province(text: str) -> tuple[Province | None, list[str]]:
    province: Province | None = None
    rest: list[str] = []
    for part in text.split():
        found = resolve_province_or_city(part)
        if found is not None and province is None:
            province = found
        else:
            rest.append(part)
    return province, rest


def _money(value: float) -> str:
    return f"{value:,.0f}"


def _fmt(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _signed(value: float, digits: int = 1) -> str:
    return f"{value:+.{digits}f}"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:+.2f}%"


def _side_label(side: Side) -> str:
    return "买入" if side is Side.LONG else "卖出"


def _province_short(name: str) -> str:
    province = resolve_province(name)
    return province.short if province is not None else name


def _order_label(order: Order) -> str:
    short = _province_short(order.province)
    if order.kind is OrderKind.BET:
        return f"{short} 到价 {order.price:.1f} {_side_label(order.side)} {_money(order.stake)}"
    return f"{short} 到价 {order.price:.1f} 平仓"


def _weather_line(state: GameState) -> str:
    bar = state.current
    dew = "—" if bar.dew is None else f"{bar.dew:.1f}℃"
    return (
        f"{consts.weather_icon(bar.wcode)} {consts.weather_name(bar.wcode)} · "
        f"露点 {dew} · 阵风 {bar.gust:.1f}m/s（{consts.wind_level(bar.gust)}级） · "
        f"降水 {bar.precip:.1f}mm · 舒适度 {bar.comfort:.0f}"
    )


def _quote_text(state: GameState, stats: QuoteStats) -> str:
    lines = [
        f"{state.wxi.province_short} · {state.wxi.city_name} 气温　"
        f"{stats.price:.1f}℃　{_signed(stats.change)}（{_pct(stats.change_pct)}）",
        f"{stats.time_label} · {stats.session_label} · {stats.market_status} · 全局盘",
        _weather_line(state),
    ]
    if state.wxi.region_cities:
        cities = "、".join(state.wxi.region_cities[:8])
        change = "—" if stats.regional_change is None else f"{_signed(stats.regional_change)}℃"
        lines.append(f"区域 {_fmt(stats.regional)}℃（{change}）· {cities}")
    if state.positions:
        parts = []
        for position in state.positions:
            short = _province_short(position.province)
            parts.append(
                f"{short} {_side_label(position.side)} {_money(position.stake)}"
                f" @ {position.entry_price:.1f}℃（{state.pnl_for(position):+,.0f}）"
            )
        lines.append("持仓：" + "；".join(parts))
        lines.append(
            f"余额 {_money(state.account.cash)}　总投入 {_money(state.total_stake)}"
            f"　总浮盈 {state.position_pnl:+,.0f}　总资产 {_money(state.account.equity)}"
        )
    else:
        lines.append(
            f"余额 {_money(state.account.cash)}　总资产 {_money(state.account.equity)}　空仓"
        )
    if state.safety_grant > 0:
        lines.append(f"今日保底 +{_money(state.safety_grant)}（余额不足，自动补充）")
    elif state.session.safety_active:
        lines.append("保底生效中：每个真实自然日自动补充，达到目标后停止")
    open_orders = [order for order in state.orders if order.status is OrderStatus.OPEN]
    if open_orders:
        lines.append("到价单：" + "；".join(_order_label(order) for order in open_orders))
    if state.ended and state.session.return_pct is not None:
        lines.append(f"你的这一盘已结束：收益 {_pct(state.session.return_pct * 100)}")
    return "\n".join(lines)


async def _send_chart(
    matcher: Matcher | type[Matcher], png: bytes, event: Event | None = None
) -> bool:
    """发送主图：连接类错误重试一次，任何失败都返回 False 交给文字兜底。"""
    if not png:
        logger.warning("主图为空，跳过发送，改为纯文字")
        return False
    for attempt in range(1, CHART_SEND_ATTEMPTS + 1):
        try:
            await matcher.send(chart_message(png, event))
            return True
        except Exception as exc:  # noqa: BLE001 - 发送失败不能影响文字回复
            retry = attempt < CHART_SEND_ATTEMPTS and isinstance(exc, _RETRYABLE_SEND_ERRORS)
            logger.opt(exception=exc).warning(
                f"主图发送失败（{type(exc).__name__}，{len(png)} 字节，第 {attempt} 次）"
                + ("，重试一次" if retry else "，改为纯文字")
            )
            if not retry:
                return False
            await asyncio.sleep(CHART_SEND_RETRY_DELAY)
    return False


async def _render_chart(engine: GameEngine, state: GameState) -> bytes:
    forecast = await engine.chart_forecast(state)
    chart = engine.chart_data(state, forecast)
    from .render.renderer import render_main_chart

    return await render_main_chart(
        list(chart.bars),
        regional_line=list(chart.regional),
        ma5=list(chart.ma5),
        ma20=list(chart.ma20),
        current_price=chart.current_price,
        header=engine.quote_head(state, engine.quote_stats(state)),
        forecast=list(chart.forecast),
    )


async def _help_reply(argument: str) -> _Reply:
    text = argument.strip()
    if text:
        province = resolve_province(text)
        if province is not None:
            return _Reply(
                f"{province.name}（{province.short}）\n"
                f"代表城市：{province.capital}　city_id：{province.city_id}\n"
                f"国家站：{province.cma_station or '—'}　"
                f"坐标：{province.coords[0]:.4f}, {province.coords[1]:.4f}"
            )
    return _Reply(consts.HELP_TEXT + f"\n可用省份：{_province_list()}")


async def _quote_reply(argument: str, user_id: str, group_id: str | None) -> _Reply:
    province, _ = _split_province(argument)
    engine = get_engine()
    if province is None:
        province = await engine.last_province(user_id, group_id)
    if province is None:
        return _Reply(
            f"用法：{consts.CMD_WEATHER} 河北（也可以发城市名，如 石家庄）\n"
            f"可用省份：{_province_list()}"
        )

    quote_text = ""
    png: bytes | None = None
    try:
        state = await engine.ensure_game(user_id, group_id, province)
        quote_text = _quote_text(state, engine.quote_stats(state))
        png = await _render_chart(engine, state)
    except GameError as exc:
        return _Reply(str(exc))
    except Exception as exc:  # noqa: BLE001 - 渲染失败时退回纯文字
        logger.opt(exception=exc).warning("主图渲染失败，改为纯文字")

    weather_text = ""
    try:
        series = (await get_client().fetch_minutely_15(province)).value
        weather_text = format_weather_report(build_weather_report(series, province))
    except Exception as exc:  # noqa: BLE001 - 取数失败时仅能使用行情文字
        logger.opt(exception=exc).warning("天气取数失败")

    text = "\n\n".join(part for part in (quote_text, weather_text) if part)
    if not text:
        text = "天气取数失败，请稍后再试"
    return _Reply(text, png)


async def _leverage_reply(argument: str, user_id: str, group_id: str | None) -> _Reply:
    engine = get_engine()
    raw = argument.strip().lower().removesuffix("倍").removesuffix("x").strip()
    if not raw:
        try:
            state = await engine.ensure_game(user_id, group_id, None)
        except GameError as exc:
            return _Reply(str(exc))
        return _Reply(
            f"当前 {state.session.leverage:g} 倍，可选 1~{engine.max_leverage:g} 倍。\n"
            f"用法：{consts.CMD_LEVERAGE} 10"
        )
    try:
        value = float(raw)
    except ValueError:
        return _Reply(f"用法：{consts.CMD_LEVERAGE} 10（1~{engine.max_leverage:g} 倍）")
    try:
        state = await engine.set_leverage(user_id, group_id, value)
    except GameError as exc:
        return _Reply(str(exc))
    return _Reply(f"已设置 {state.session.leverage:g} 倍（上限 {engine.max_leverage:g} 倍）")


async def _close_reply(
    user_id: str,
    group_id: str | None,
    province: Province | None,
) -> _Reply:
    try:
        outcome = await get_engine().close_position(user_id, group_id, province)
    except GameError as exc:
        return _Reply(str(exc))
    if not outcome.trades or outcome.state is None:
        return _Reply("当前没有持仓")
    parts = []
    for trade in outcome.trades:
        short = _province_short(trade.province)
        word = "赚" if trade.pnl >= 0 else "亏"
        parts.append(f"{short} {word} {trade.pnl:+,.0f}")
    return _Reply(
        f"已平仓：{'；'.join(parts)} · 合计 {outcome.total_pnl:+,.0f} · "
        f"余额 {_money(outcome.state.account.cash)}"
    )


async def _trade_reply(
    argument: str,
    user_id: str,
    group_id: str | None,
    side: Side,
) -> _Reply:
    province, rest = _split_province(argument)
    try:
        leverage, rest = _split_leverage(rest)
    except AmountError as exc:
        return _Reply(str(exc))
    engine = get_engine()
    amount_text = "".join(rest)
    if side is Side.SHORT and not amount_text:
        if leverage is not None:
            return _Reply("卖出不写金额是平仓，不能带倍数；做空请写金额。")
        return await _close_reply(user_id, group_id, province)
    try:
        outcome = await engine.open_position(
            user_id, group_id, province, side, amount_text=amount_text, leverage=leverage
        )
    except GameError as exc:
        return _Reply(f"{exc}\n可用省份：{_province_list()}")
    except AmountError as exc:
        return _Reply(str(exc))
    market = outcome.state.wxi
    return _Reply(
        f"已{_side_label(side)} {_money(outcome.trade.stake)} · "
        f"{market.province_short}/{market.city_name} · "
        f"{outcome.state.session.leverage:g} 倍 · 成交 {outcome.trade.price:.1f}℃"
    )


async def _order_reply(argument: str, user_id: str, group_id: str | None) -> _Reply:
    province, rest = _split_province(argument)
    usage = (
        f"用法：{consts.CMD_ORDER} 河北 16.5 买入 1000 / "
        f"{consts.CMD_ORDER} 河北 16.5 卖出 1000 / {consts.CMD_ORDER} 河北 18.0 平"
    )
    if len(rest) < 2:
        return _Reply(usage)
    try:
        price = float(rest[0])
    except ValueError:
        return _Reply(usage)
    action = rest[1]
    amount_text = "".join(rest[2:])
    engine = get_engine()

    if action in CLOSE_WORDS:
        try:
            await engine.place_order(user_id, group_id, province, OrderKind.CLOSE, None, price)
        except GameError as exc:
            return _Reply(str(exc))
        return _Reply(f"已挂：到价 {price:.1f}℃ 平仓。碰到这个价自动收手。")

    if action not in LONG_WORDS and action not in SHORT_WORDS:
        return _Reply(usage)
    side = Side.LONG if action in LONG_WORDS else Side.SHORT
    try:
        outcome = await engine.place_order(
            user_id, group_id, province, OrderKind.BET, side, price, amount_text=amount_text
        )
    except (GameError, AmountError) as exc:
        return _Reply(str(exc))
    market = outcome.state.wxi
    return _Reply(
        f"已挂：到价 {price:.1f}℃ {_side_label(side)} {_money(outcome.order.stake)} · "
        f"{market.province_short}/{market.city_name}。碰到这个价自动{_side_label(side)}。"
    )


async def _cancel_reply(user_id: str, group_id: str | None) -> _Reply:
    try:
        count = await get_engine().cancel_orders(user_id, group_id)
    except GameError as exc:
        return _Reply(str(exc))
    return _Reply(f"已撤 {count} 个到价单" if count else "没有到价单")


async def _execute_command(name: str, argument: str, user_id: str, group_id: str | None) -> _Reply:
    command = _bound_name(name)
    if command == "help":
        return await _help_reply(argument)
    if command == "quote":
        return await _quote_reply(argument.strip(), user_id, group_id)
    if command == "buy":
        return await _trade_reply(argument.strip(), user_id, group_id, Side.LONG)
    if command == "sell":
        return await _trade_reply(argument.strip(), user_id, group_id, Side.SHORT)
    if command == "close":
        province, rest = _split_province(argument.strip())
        if rest:
            return _Reply("用法：天气战士平仓 河北；不带省份则平掉全部持仓。")
        return await _close_reply(user_id, group_id, province)
    if command == "order":
        return await _order_reply(argument.strip(), user_id, group_id)
    if command == "cancel":
        return await _cancel_reply(user_id, group_id)
    if command == "leverage":
        return await _leverage_reply(argument.strip(), user_id, group_id)
    return _Reply(
        f"未知指令「{str(name or '').strip() or '空'}」。\n"
        f"可用指令：天气战士 / 行情 / 买入 / 卖出 / 平仓 / 到价 / 撤单 / 倍数"
    )


async def run_bound_command(
    name: str, argument: str, user_id: str, group_id: str | None
) -> tuple[str, bytes | None]:
    """七七官机宿主入口：已核验 QQ/群后直接复用天气战士业务。

    返回原文字回复和可选主图。QQ/群必须是纯数字，避免官机 OpenID 误入；
    账户键与 OneBot matcher 完全一致，因此同一 QQ 群共用原模拟盘账户。
    """
    verified_user = _bound_id(user_id, "user_id")
    verified_group = _bound_group(group_id)
    reply = await _execute_command(name, str(argument or ""), verified_user, verified_group)
    return reply.text, reply.png


@help_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    if not text and await send_host_menu(bot, event):
        await help_cmd.finish()
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("help", text, user_id, group_id)
    await help_cmd.finish(reply.text)


@weather_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("行情", args.extract_plain_text().strip(), user_id, group_id)
    if reply.png and await _send_chart(weather_cmd, reply.png, event):
        # 与重构前一致：主图发送成功即结束，失败才用文字兜底。
        await weather_cmd.finish()
    await weather_cmd.finish(reply.text)


@leverage_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("倍数", args.extract_plain_text().strip(), user_id, group_id)
    await leverage_cmd.finish(reply.text)


async def _trade(bot: Bot, event: Event, side: Side, matcher: type[Matcher], args: Message) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command(
        "买入" if side is Side.LONG else "卖出",
        args.extract_plain_text().strip(),
        user_id,
        group_id,
    )
    await matcher.finish(reply.text)


@long_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    await _trade(bot, event, Side.LONG, long_cmd, args)


@short_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    await _trade(bot, event, Side.SHORT, short_cmd, args)


@close_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("平仓", args.extract_plain_text().strip(), user_id, group_id)
    await close_cmd.finish(reply.text)


@order_cmd.handle()
async def _(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("到价", args.extract_plain_text().strip(), user_id, group_id)
    await order_cmd.finish(reply.text)


@cancel_cmd.handle()
async def _(bot: Bot, event: Event) -> None:
    user_id, group_id = event_account(bot, event)
    reply = await _execute_command("撤单", "", user_id, group_id)
    await cancel_cmd.finish(reply.text)
