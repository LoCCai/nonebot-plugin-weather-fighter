from __future__ import annotations

import asyncio
import csv
from collections.abc import AsyncIterator, Awaitable
from dataclasses import asdict
from datetime import datetime
from importlib import import_module
from io import StringIO
from pathlib import Path
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from nonebot import logger
from pydantic import BaseModel, Field, FiniteFloat

from . import consts
from .game.amount import AmountError
from .game.engine import MIN_STAKE, GameEngine, GameError, GameState, get_engine
from .models import Order, OrderKind, Side, Trade
from .qiqi_chat import FORECAST
from .render.charts import build_option
from .services.market_time import TZ
from .services.provinces import Province, all_provinces
from .services.regions import resolve_province_or_city
from .services.weather import fetch_weather_report, format_weather_report

PREFIXES = ("/qweb/weather-fighter", "/qweb/api/v1/plugins/weather-fighter")
ASSETS = Path(__file__).parent / "web"
ASSET_FILES = {
    "app.js": (ASSETS / "app.js", "text/javascript"),
    "style.css": (ASSETS / "style.css", "text/css"),
    "echarts.min.js": (
        ASSETS.parent / "render" / "static" / "echarts.min.js",
        "text/javascript",
    ),
}
PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Cookie, Authorization"}
TRADE_ACTIONS = {
    "open": "开仓",
    "close": "平仓",
    "order_open": "到价开仓",
    "order_close": "到价平仓",
    "liquidated": "强平",
}
T = TypeVar("T")


class TradeRequest(BaseModel):
    action: Literal["open", "close", "close_all", "place", "place_close", "cancel", "leverage"]
    province: str | None = Field(default=None, max_length=40)
    side: Side | None = None
    amount: str = Field(default="", max_length=40)
    price: FiniteFloat | None = None
    leverage: FiniteFloat | None = None


def _province(name: str | None) -> Province:
    province = resolve_province_or_city(name) if name else None
    if province is None:
        raise HTTPException(422, "请选择有效的省份或城市。")
    return province


def _trade_row(trade: Trade) -> dict[str, Any]:
    return {
        "action": TRADE_ACTIONS.get(trade.action, "历史成交"),
        "province": trade.province,
        "side": trade.side.value,
        "stake": trade.stake,
        "price": trade.price,
        "pnl": trade.pnl,
        "time": datetime.fromtimestamp(trade.created_at, TZ).isoformat(timespec="seconds"),
    }


def _order_row(order: Order) -> dict[str, Any]:
    return {
        "province": order.province,
        "kind": order.kind.value,
        "side": order.side.value,
        "stake": order.stake,
        "price": order.price,
    }


def _account_view(state: GameState) -> dict[str, Any]:
    return {
        "cash": state.account.cash,
        "equity": state.account.equity,
        "leverage": state.session.leverage,
        "position_pnl": state.position_pnl,
        "safety_grant": state.safety_grant,
        "positions": [
            {
                "province": position.province,
                "side": position.side.value,
                "stake": position.stake,
                "price": position.entry_price,
                "current": state.price_for(position),
                "pnl": state.pnl_for(position),
            }
            for position in state.positions
        ],
        "orders": [_order_row(order) for order in state.orders],
    }


async def _market_call(operation: Awaitable[T]) -> T:
    try:
        return await operation
    except HTTPException:
        raise
    except (AmountError, GameError) as error:
        raise HTTPException(409, str(error), headers=PRIVATE) from None
    except Exception as error:
        logger.warning(f"天气战士网页请求失败：{type(error).__name__}")
        raise HTTPException(
            503, "天气战士服务暂不可用，请刷新后确认状态。", headers=PRIVATE
        ) from None


async def _apply_trade(engine: GameEngine, qq: str, trade: TradeRequest) -> dict[str, Any]:
    action = trade.action
    if action == "cancel":
        removed = await engine.cancel_orders(qq, None)
        return {"message": f"已撤销 {removed} 个到价单。"}
    if action == "leverage":
        if trade.leverage is None:
            raise HTTPException(422, "请输入倍数。")
        state = await engine.set_leverage(qq, None, trade.leverage)
        return {"message": f"已设置 {state.session.leverage:g} 倍。"}

    province = None if action == "close_all" else _province(trade.province)
    if action in {"close", "close_all"}:
        closed = await engine.close_position(qq, None, province)
        return {"message": f"已平仓 {len(closed.trades)} 笔 · 盈亏 {closed.total_pnl:+,.0f}。"}
    if action == "place_close":
        if trade.price is None:
            raise HTTPException(422, "请输入触发温度。")
        outcome = await engine.place_order(qq, None, province, OrderKind.CLOSE, None, trade.price)
        return {"message": f"已提交 {outcome.order.price:.1f}℃ 到价平仓单。"}

    if trade.side is None:
        raise HTTPException(422, "请选择做多或做空。")
    if action == "place":
        if trade.price is None:
            raise HTTPException(422, "请输入触发温度。")
        scheduled = await engine.place_order(
            qq, None, province, OrderKind.BET, trade.side, trade.price, amount_text=trade.amount
        )
        return {"message": f"已提交 {scheduled.order.price:.1f}℃ 到价开仓单。"}
    filled = await engine.open_position(
        qq, None, province, trade.side, amount_text=trade.amount, leverage=trade.leverage
    )
    return {"message": f"已成交 · 投入 {filled.trade.stake:,.0f} · {filled.trade.price:.1f}℃。"}


def mount_webui(app: FastAPI | None, host: Any = None) -> bool:
    if app is None:
        return False
    if getattr(app.state, "weather_fighter_mounted", False):
        return True
    if host is None:
        try:
            host = import_module("src.qi_web.dependencies")
        except ModuleNotFoundError as error:
            if error.name in {"src", "src.qi_web", "src.qi_web.dependencies"}:
                return False
            raise
    required = ("require_membership", "admin_account", "csrf_protected")
    if not all(callable(getattr(host, name, None)) for name in required):
        logger.warning("七七天气战士网页未挂载：宿主鉴权接口不完整")
        return False

    def bound_qq(account: Any) -> str:
        qq = str(getattr(account, "qq", "") or "").strip()
        if not (qq.isascii() and qq.isdecimal()):
            raise HTTPException(403, "请先在 QWeb 绑定 QQ。")
        return qq

    async def member(account: Any = Depends(host.require_membership)) -> str:
        return bound_qq(account)

    async def admin(account: Any = Depends(host.admin_account)) -> None:
        bound_qq(account)

    async def csrf(request: Request, _: Any = Depends(host.csrf_protected)) -> None:
        if not request.headers.get("X-CSRF-Token", "").strip():
            raise HTTPException(403, "缺少 CSRF 令牌。")

    def private(response: Response) -> None:
        response.headers.update(PRIVATE)

    slots = asyncio.Semaphore(6)

    async def market_slot() -> AsyncIterator[None]:
        if slots.locked():
            raise HTTPException(429, "行情查询繁忙，请稍后重试。")
        async with slots:
            yield

    def router_for(prefix: str) -> APIRouter:
        router = APIRouter(prefix=prefix, dependencies=[Depends(private)])

        @router.get("/", dependencies=[Depends(member)])
        @router.get("/embed", dependencies=[Depends(member)])
        async def page() -> FileResponse:
            return FileResponse(ASSETS / "index.html", media_type="text/html", headers=PRIVATE)

        @router.get("/assets/{name}", dependencies=[Depends(member)])
        async def asset(name: str) -> FileResponse:
            entry = ASSET_FILES.get(name)
            if entry is None:
                raise HTTPException(404)
            path, media_type = entry
            return FileResponse(path, media_type=media_type, headers=PRIVATE)

        @router.get("/api/provinces", dependencies=[Depends(member)])
        async def provinces() -> dict[str, Any]:
            return {
                "provinces": [
                    {"name": province.name, "short": province.short, "city": province.capital}
                    for province in all_provinces()
                ],
                "min_stake": MIN_STAKE,
                "max_leverage": get_engine().max_leverage,
            }

        @router.get("/api/weather", dependencies=[Depends(member), Depends(market_slot)])
        async def weather(
            province: str = Query(..., min_length=1, max_length=40),
        ) -> dict[str, Any]:
            report = await _market_call(fetch_weather_report(_province(province)))
            return {"weather": asdict(report), "text": format_weather_report(report)}

        @router.get("/api/workbench")
        async def workbench(
            province: str = Query(..., min_length=1, max_length=40),
            qq: str = Depends(member),
            _: None = Depends(market_slot),
        ) -> dict[str, Any]:
            selected = _province(province)
            engine = get_engine()
            state = await _market_call(engine.quote(qq, None, selected))
            forecast = await engine.chart_forecast(state)
            chart = engine.chart_data(state, forecast)
            trades = await engine.store.list_trades(state.session.id, 25)
            return {
                "province": selected.name,
                "city": selected.capital,
                "quote": asdict(engine.quote_stats(state)),
                "account": _account_view(state),
                "trades": [_trade_row(trade) for trade in trades],
                "chart": build_option(
                    list(chart.bars),
                    regional_line=list(chart.regional) if engine.region_enabled else None,
                    ma5=list(chart.ma5),
                    ma20=list(chart.ma20),
                    current_price=chart.current_price,
                    forecast=list(chart.forecast),
                ),
            }

        @router.get("/api/trades.csv")
        async def trade_export(qq: str = Depends(member)) -> Response:
            trades = await get_engine().recent_trades(qq, None, 200)
            output = StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(("时间", "省份", "操作", "方向", "投入", "温度（℃）", "盈亏"))
            for trade in trades:
                row = _trade_row(trade)
                side = "做多" if trade.side is Side.LONG else "做空"
                writer.writerow(
                    (
                        row["time"],
                        row["province"],
                        row["action"],
                        side,
                        row["stake"],
                        row["price"],
                        row["pnl"],
                    )
                )
            return Response(
                "\ufeff" + output.getvalue(),
                media_type="text/csv",
                headers={
                    **PRIVATE,
                    "Content-Disposition": 'attachment; filename="weather-fighter-trades.csv"',
                },
            )

        @router.post("/api/trade")
        async def trade_action(
            trade: TradeRequest,
            qq: str = Depends(member),
            _csrf: None = Depends(csrf),
            _slot: None = Depends(market_slot),
        ) -> dict[str, Any]:
            return await _market_call(_apply_trade(get_engine(), qq, trade))

        @router.get("/api/qweb/tools", dependencies=[Depends(member)])
        async def tools() -> dict[str, Any]:
            return {"tools": [FORECAST.schema()]}

        @router.get("/api/qweb/manifest", dependencies=[Depends(admin)])
        async def manifest() -> dict[str, Any]:
            return {
                "schema": "qweb.plugin.v1",
                "id": "weather-fighter",
                "name": "天气战士",
                "version": consts.PLUGIN_VERSION,
                "mount": prefix,
                "entry": prefix + "/",
                "embed": prefix + "/embed",
                "tools": prefix + "/api/qweb/tools",
                "api": prefix + "/api",
                "chat": {"provider": "qweb", "endpoint": "/qweb/chat", "billing": "host_account"},
                "capabilities": [
                    "weather-fighter.quotes",
                    "weather-fighter.game",
                    "weather-fighter.history",
                ],
            }

        return router

    try:
        from src.qi_web.plugin_pages import include_plugin_router
    except ModuleNotFoundError as error:
        if error.name not in {"src", "src.qi_web", "src.qi_web.plugin_pages"}:
            raise
        include_plugin_router = None
    for prefix in PREFIXES:
        router = router_for(prefix)
        if include_plugin_router is None:
            app.include_router(router)
        else:
            include_plugin_router(app, router)
    app.state.weather_fighter_mounted = True
    return True
