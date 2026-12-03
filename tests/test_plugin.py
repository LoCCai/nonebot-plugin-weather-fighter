from __future__ import annotations

import nonebot_plugin_weather_fighter as plugin


def test_plugin_metadata() -> None:
    assert plugin.__plugin_meta__.name == "天气战士"
    assert plugin.__plugin_meta__.type == "application"


def test_commands_registered() -> None:
    from nonebot_plugin_weather_fighter import matcher

    assert matcher.help_cmd is not None
    assert not hasattr(matcher, "quote_cmd")
    assert matcher.weather_cmd is not None
    assert matcher.long_cmd is not None
    assert matcher.short_cmd is not None
    assert matcher.close_cmd is not None
    assert matcher.order_cmd is not None
    assert matcher.cancel_cmd is not None
    assert matcher.leverage_cmd is not None


def test_menu_triggers_match_registered_commands() -> None:
    from nonebot_plugin_weather_fighter import matcher

    menus = plugin.__plugin_meta__.extra["menu_data"]
    actual = {row["func"].split()[0]: tuple(item["value"] for item in row["pmn_triggers"]) for row in menus}
    assert actual == matcher.COMMAND_TRIGGERS
    assert "天气战士帮助" in actual["天气战士"]
    assert ("帮助" in actual["天气战士"]) == matcher._legacy_commands
