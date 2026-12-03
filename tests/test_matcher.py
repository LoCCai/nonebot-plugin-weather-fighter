from __future__ import annotations

from pathlib import Path
from typing import cast
from unittest.mock import ANY

import pytest
from nonebot.adapters import Bot as BaseBot
from nonebot.adapters.onebot.v11 import Adapter, Bot, Message, PrivateMessageEvent
from nonebot.adapters.qq.event import C2CMessageCreateEvent, GroupAtMessageCreateEvent
from nonebot.adapters.qq.models import FriendAuthor, GroupMemberAuthor
from nonebug import App

from nonebot_plugin_weather_fighter.game.engine import GameEngine
from nonebot_plugin_weather_fighter.models import Side
from nonebot_plugin_weather_fighter.services.provinces import province_names, resolve_province
from nonebot_plugin_weather_fighter.services.store import Store
from nonebot_plugin_weather_fighter.transport import chart_message, event_account, supported_message

from .test_engine import FakeClient


def private_event(text: str) -> PrivateMessageEvent:
    return PrivateMessageEvent(
        time=1,
        self_id=10000,
        post_type="message",
        sub_type="friend",
        user_id=123456,
        message_type="private",
        message_id=1,
        message=Message(text),
        original_message=Message(text),
        raw_message=text,
        font=0,
        sender={"user_id": 123456, "nickname": "tester"},
        to_me=True,
    )


async def make_engine(tmp_path: Path) -> GameEngine:
    store = Store(tmp_path / "game.db")
    await store.initialize()
    return GameEngine(store, FakeClient(), chart_bars=120)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_help_command(app: App) -> None:
    from nonebot_plugin_weather_fighter.matcher import help_cmd

    async with app.test_matcher(help_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/帮助")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(help_cmd)


async def test_official_qq_event_scope_and_chart() -> None:
    from types import SimpleNamespace

    bot = cast(BaseBot, SimpleNamespace(self_id="app1"))
    common = {"id": "m1", "content": "/天气战士行情 河北", "timestamp": "2026-10-27T10:00:00+08:00"}
    author = GroupMemberAuthor(id="a1", bot=False, member_openid="u1", member_role="member")
    group = GroupAtMessageCreateEvent(**common, author=author, group_id="sdk-id", group_openid="g1")
    direct = C2CMessageCreateEvent(**common, author=FriendAuthor(id="a1", user_openid="u1"))
    assert await supported_message(group)
    assert await supported_message(direct)
    assert event_account(bot, group) == ("qq:app1:u1", "qq:app1:g1")
    assert event_account(bot, direct) == ("qq:app1:u1", None)
    assert event_account(bot, private_event("/天气 河北")) == ("123456", None)
    assert chart_message(b"png", group)[0].type == "file_image"


@pytest.mark.asyncio
async def test_weather_alias_sends_chart(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)

    async def fake_render(*args, **kwargs) -> bytes:
        return b"PNG"

    monkeypatch.setattr(matcher, "get_engine", lambda: engine)
    monkeypatch.setattr(matcher, "get_client", lambda: FakeClient())
    monkeypatch.setattr(
        "nonebot_plugin_weather_fighter.render.renderer.render_main_chart",
        fake_render,
    )

    async with app.test_matcher(matcher.weather_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/行情 河北")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.weather_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_leverage_command_sets_value(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.leverage_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/倍数 5")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.leverage_cmd)

    state = await engine.ensure_game("123456", None, None)
    assert state.session.leverage == pytest.approx(5.0)
    await engine.store.close()


@pytest.mark.asyncio
async def test_bet_auto_starts(app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.long_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/买入 河北 1000")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.long_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_buy_defaults_to_twenty_percent(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.long_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/买入 河北")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.long_cmd)

    state = await engine.ensure_game("123456", None, None)
    assert state.positions[0].stake == pytest.approx(2_000)
    assert state.account.cash == pytest.approx(8_000)
    await engine.store.close()


@pytest.mark.asyncio
async def test_buy_with_inline_leverage(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.long_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/买入 河北 1000 杠杆 5")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.long_cmd)

    state = await engine.ensure_game("123456", None, None)
    assert state.session.leverage == pytest.approx(5.0)
    assert state.positions[0].stake == pytest.approx(1_000)
    await engine.store.close()


@pytest.mark.asyncio
async def test_sell_without_amount_closes(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    await engine.open_position("123456", None, hebei, Side.LONG, stake=1_000)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.short_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/卖出 河北")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.short_cmd)

    state = await engine.ensure_game("123456", None, None)
    assert state.positions == ()
    await engine.store.close()


@pytest.mark.asyncio
async def test_sell_auto_starts(app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.short_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/卖出 河北 1000")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.short_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_order_command_uses_temperature_price(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.order_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/到价 河北 16.5 买入 1000")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.order_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_close_without_board_is_noop(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.close_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/平仓 河北")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.close_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_cancel_without_board(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async with app.test_matcher(matcher.cancel_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/撤单")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, ANY, bot=bot)
        ctx.should_finished(matcher.cancel_cmd)
    await engine.store.close()


@pytest.mark.asyncio
async def test_run_bound_command_rejects_non_numeric_account() -> None:
    from nonebot_plugin_weather_fighter import matcher

    with pytest.raises(ValueError):
        await matcher.run_bound_command("行情", "河北", "u1", "g1")
    with pytest.raises(ValueError):
        await matcher.run_bound_command("行情", "河北", "qq:app1:u1", "qq:app1:g1")
    with pytest.raises(ValueError):
        await matcher.run_bound_command("行情", "河北", "123456", "group-openid")
    with pytest.raises(ValueError):
        await matcher.run_bound_command("行情", "河北", "", None)


@pytest.mark.asyncio
async def test_run_bound_command_shares_onebot_account(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    async def fake_render(*args, **kwargs) -> bytes:
        return b"PNG"

    monkeypatch.setattr(matcher, "get_client", lambda: FakeClient())
    monkeypatch.setattr(
        "nonebot_plugin_weather_fighter.render.renderer.render_main_chart",
        fake_render,
    )

    bought, image = await matcher.run_bound_command("买入", "河北 1000", "123456", None)
    assert image is None
    assert bought.startswith("已买入")

    # 现有 OneBot 处理器和宿主入口共用同一业务与账户：同 QQ 私聊再买河北会看到已有持仓
    async with app.test_matcher(matcher.long_cmd) as ctx:
        adapter = ctx.create_adapter(base=Adapter)
        bot = ctx.create_bot(base=Bot, adapter=adapter)
        event = private_event("/买入 河北 1000")
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            f"河北已经有持仓，先「平仓 河北」再买\n可用省份：{'、'.join(province_names())}",
            bot=bot,
        )
        ctx.should_finished(matcher.long_cmd)

    closed, _ = await matcher.run_bound_command("平仓", "河北", "123456", None)
    assert closed.startswith("已平仓")
    state = await engine.ensure_game("123456", None, None)
    assert state.positions == ()

    quote, png = await matcher.run_bound_command("行情", "河北", "123456", None)
    assert png == b"PNG"
    assert "河北" in quote
    await engine.store.close()


@pytest.mark.asyncio
async def test_run_bound_command_covers_game_commands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)

    help_text, help_png = await matcher.run_bound_command("菜单帮助", "", "123456", "654321")
    assert "天气战士" in help_text
    assert help_png is None

    leverage, _ = await matcher.run_bound_command("倍数", "5", "123456", "654321")
    assert "已设置 5 倍" in leverage

    ordered, _ = await matcher.run_bound_command("到价", "河北 16.5 买入 1000", "123456", "654321")
    assert "已挂" in ordered

    cancelled, _ = await matcher.run_bound_command("撤单", "", "123456", "654321")
    assert cancelled.startswith("已撤")

    short, _ = await matcher.run_bound_command("卖出", "河北 1000", "123456", "654321")
    assert short.startswith("已卖出")

    closed, _ = await matcher.run_bound_command("卖出", "河北", "123456", "654321")
    assert closed.startswith("已平仓")

    state = await engine.ensure_game("123456", "654321", None)
    assert state.positions == ()
    await engine.store.close()


@pytest.mark.asyncio
async def test_run_bound_command_keeps_text_when_chart_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nonebot_plugin_weather_fighter import matcher

    engine = await make_engine(tmp_path)
    hebei = resolve_province("河北")
    assert hebei is not None
    await engine.open_board(hebei)
    monkeypatch.setattr(matcher, "get_engine", lambda: engine)
    monkeypatch.setattr(matcher, "get_client", lambda: FakeClient())

    async def broken_render(*args, **kwargs) -> bytes:
        raise RuntimeError("render failed")

    monkeypatch.setattr(
        "nonebot_plugin_weather_fighter.render.renderer.render_main_chart",
        broken_render,
    )

    # 主图失败时宿主入口仍返回原文字，png 为空由宿主走文字发送。
    text, png = await matcher.run_bound_command("天气战士行情", "河北", "123456", None)
    assert png is None
    assert "河北" in text
    await engine.store.close()
