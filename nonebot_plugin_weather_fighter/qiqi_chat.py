from __future__ import annotations

from dataclasses import asdict, dataclass
from importlib import import_module
from typing import Any

from nonebot import get_plugin

from .services.regions import resolve_province_or_city
from .services.weather import fetch_weather_report, format_weather_report


@dataclass(frozen=True)
class ForecastTool:
    name: str = "weather_fighter_forecast"
    description: str = "查询天气战士各省代表城市的气温、今日高低温和未来一小时天气。"
    effect: str = "read_only"
    permission: str = "user"
    timeout_seconds: float = 35.0

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"province": {"type": "string", "description": "省份或城市，如广东"}},
            "required": ["province"],
            "additionalProperties": False,
        }

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


FORECAST = ForecastTool()


async def _forecast(name: str) -> tuple[str, dict[str, Any]]:
    province = resolve_province_or_city(name) if 0 < len(name) <= 40 else None
    if province is None:
        raise ValueError("请输入可识别的省份或城市。")
    report = await fetch_weather_report(province)
    return format_weather_report(report), asdict(report)


def definitions() -> dict[str, ForecastTool]:
    return {FORECAST.name: FORECAST}


async def call(
    name: str,
    arguments: dict[str, Any],
    *,
    qq: str,
    thread: str,
    is_admin: bool,
    confirmed: bool,
) -> tuple[str, dict[str, Any], list[Any]]:
    if not str(qq or "").strip():
        raise ValueError("请先在 QWeb 绑定 QQ。")
    if (
        name != FORECAST.name
        or arguments.keys() != {"province"}
        or not isinstance(arguments["province"], str)
    ):
        raise ValueError("未知的天气查询或参数。")
    text, data = await _forecast(arguments["province"])
    return text, data, []


def register_tools() -> None:
    plugin = get_plugin("nonebot_plugin_moellmchats")
    if plugin is None:
        return
    host = plugin.module
    if hasattr(host, "ToolSpec") and hasattr(host, "register_tool"):
        registry = import_module(f"{host.__name__}.tool_contracts").tool_registry
        if registry.get(FORECAST.name) is not None:
            return

        async def handler(province: str, *, _tool_context: Any) -> Any:
            text, _ = await _forecast(province)
            return host.ToolResult(text=text)

        host.register_tool(
            host.ToolSpec(
                name=FORECAST.name,
                description=FORECAST.description,
                parameters=FORECAST.parameters,
                handler=handler,
                effect=host.ToolEffect.READ_ONLY,
                permission=FORECAST.permission,
                timeout_seconds=FORECAST.timeout_seconds,
            )
        )
        return

    async def native(province: str, _event: Any = None, _bot: Any = None) -> dict[str, str]:
        text, _ = await _forecast(province)
        return {"text": text}

    registry = import_module(f"{host.__name__}.tool_manager").tool_manager.custom_tools
    registry.setdefault(
        FORECAST.name,
        {**FORECAST.schema()["function"], "func": native},
    )
