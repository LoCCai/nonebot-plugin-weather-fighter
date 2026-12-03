from __future__ import annotations

from importlib import import_module

from nonebot import logger
from nonebot.adapters import Bot, Event, Message
from nonebot.adapters.onebot.v11 import Message as OneBotMessage
from nonebot.adapters.onebot.v11 import MessageEvent as OneBotEvent
from nonebot.adapters.onebot.v11 import MessageSegment as OneBotSegment

_qq_events: tuple[type[Event], ...] = ()
try:
    from nonebot.adapters.qq import event as qq_event
except ModuleNotFoundError as error:
    if error.name != "nonebot.adapters.qq":
        raise
else:
    group_event = getattr(qq_event, "GroupMessageCreateEvent", qq_event.GroupAtMessageCreateEvent)
    _qq_events = (qq_event.C2CMessageCreateEvent, group_event)


async def supported_message(event: Event) -> bool:
    return isinstance(event, OneBotEvent) or isinstance(event, _qq_events)


def event_account(bot: Bot, event: Event) -> tuple[str, str | None]:
    user_id = event.get_user_id()
    if isinstance(event, _qq_events):
        scope = f"qq:{bot.self_id}"
        group = getattr(event, "group_openid", None)
        return f"{scope}:{user_id}", f"{scope}:{group}" if group else None
    group = getattr(event, "group_id", None)
    return user_id, str(group) if group is not None else None


def chart_message(png: bytes, event: Event | None) -> Message:
    if isinstance(event, _qq_events):
        from nonebot.adapters.qq import Message as QQMessage
        from nonebot.adapters.qq import MessageSegment as QQSegment

        return QQMessage(QQSegment.file_image(png))
    # OneBot send hooks may iterate Message directly.
    return OneBotMessage(OneBotSegment.image(png))


async def send_host_menu(bot: Bot, event: Event) -> bool:
    try:
        picmenu = import_module("src.plugins.nonebot_plugin_picmenu_next.__main__")
    except ImportError:
        return False
    try:
        menu, _, _ = await picmenu.render_menu(
            bot, event, plugin_id="nonebot_plugin_weather_fighter"
        )
        if menu is None:
            return False
        await menu.send(target=event, bot=bot)
    except Exception as error:
        logger.warning(f"天气战士菜单不可用：{type(error).__name__}")
        return False
    return True
