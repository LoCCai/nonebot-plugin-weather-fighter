from __future__ import annotations

import asyncio
import contextlib

from nonebot import get_driver, get_plugin_config, logger, require
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_localstore")

_driver = get_driver()
_clock_task: asyncio.Task[None] | None = None

require("nonebot_plugin_htmlrender")

from . import consts  # noqa: E402
from . import matcher as matcher  # noqa: E402
from .config import Config  # noqa: E402
from .qiqi_chat import register_tools  # noqa: E402
from .qweb import mount_webui  # noqa: E402
from .services.clock import configure_clock, get_clock  # noqa: E402
from .services.http import close_http, configure_http  # noqa: E402
from .services.openmeteo import OpenMeteoConfig, configure_client  # noqa: E402
from .services.store import close_store, init_store  # noqa: E402

QIQI_CHAT_TOOLS = True

__plugin_meta__ = PluginMetadata(
    name="天气战士",
    description="老实看天气,很枯燥吧",
    usage=consts.HELP_TEXT,
    type="application",
    config=Config,
    homepage="https://github.com/qwq12738qwq/nonebot-plugin-weather-fighter",
    supported_adapters={"~onebot.v11", "~qq"},
    extra={
        "version": consts.PLUGIN_VERSION,
        "qweb": {"catalog_provider": True, "key": "weather-fighter", "slug": "weather-fighter",
                 "audience": "群聊、私聊与网页玩家", "icon": "cloud-sun"},
        "pmn": {"inherit_func_template": True, "sort_order": 182, "menu_group": {
            "key": "games", "name": "互动与游戏", "sort_order": 70,
            "description": "农场、修仙、面包店、抽取和群内互动玩法。",
        }},
        "menu_data": [
            {
                "func": command,
                "trigger_method": "消息触发",
                "trigger_condition": "群聊、私聊均可使用；七七官机需关联 QQ",
                "pmn_triggers": [{"type": "command", "value": trigger}
                                 for trigger in matcher.COMMAND_TRIGGERS[command.split()[0]]],
                "qweb": {"key": key, "slug": "weather-fighter-" + key},
                "brief_des": description,
                "detail_des": description,
            }
            for key, command, description in (
                ("help", "天气战士", "打开天气战士玩法菜单，附省份名可查看代表城市和站点"),
                ("market", "天气战士行情 河北", "查看省级气温 K 线、实况与模拟余额"),
                ("buy", "天气战士买入 河北 1000", "按气温做多"),
                ("sell", "天气战士卖出 河北 1000", "按气温做空"),
                ("close", "天气战士平仓 河北", "平掉指定省份的持仓"),
                ("order", "天气战士到价 河北 16.5 买入 1000", "提交到价单"),
                ("cancel", "天气战士撤单", "撤销自己的到价单"),
                ("leverage", "天气战士倍数 5", "设置模拟盘倍数"),
            )
        ],
    },
)


@_driver.on_startup
async def _startup() -> None:
    config = get_plugin_config(Config)
    configure_http(config.weather_fighter_retry_count)
    configure_client(
        OpenMeteoConfig(
            bucket_seconds=config.weather_fighter_bucket_bars,
            stale_seconds=config.weather_fighter_stale_seconds,
            timeout=config.weather_fighter_http_timeout,
        )
    )
    await init_store()
    configure_clock(config.weather_fighter_http_timeout)
    global _clock_task
    _clock_task = asyncio.create_task(get_clock().refresh_loop())
    if config.weather_fighter_qweb_enabled:
        mount_webui(getattr(_driver, "server_app", None))
    try:
        register_tools()
    except (ImportError, AttributeError, TypeError) as error:
        logger.warning(f"天气战士查询工具注册失败：{type(error).__name__}")


@_driver.on_shutdown
async def _shutdown() -> None:
    global _clock_task
    if _clock_task is not None:
        _clock_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _clock_task
        _clock_task = None
    await close_store()
    await close_http()
