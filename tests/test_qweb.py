from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient

from nonebot_plugin_weather_fighter import qweb
from nonebot_plugin_weather_fighter.models import Side
from nonebot_plugin_weather_fighter.services.provinces import resolve_province

from .test_engine import at, make_engine


async def member(request: Request) -> SimpleNamespace:
    login = request.headers.get("X-Test-Account")
    if not login:
        raise HTTPException(401)
    return SimpleNamespace(qq="" if login == "unbound" else login)


async def admin() -> None:
    raise HTTPException(403)


async def csrf(request: Request) -> None:
    if request.headers.get("X-CSRF-Token") != "test-token":
        raise HTTPException(403)


async def test_qweb_auth_csrf_and_account_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, store, _ = await make_engine(tmp_path, {"value": at(27, 10, 0)})
    monkeypatch.setattr(qweb, "get_engine", lambda: engine)
    app = FastAPI()
    host = SimpleNamespace(require_membership=member, admin_account=admin, csrf_protected=csrf)
    assert qweb.mount_webui(app, host)
    count = len(app.routes)
    assert qweb.mount_webui(app, host)
    assert len(app.routes) == count
    hebei = resolve_province("河北")
    assert hebei is not None
    try:
        await engine.open_position("10001", "group", hebei, Side.LONG, stake=1500)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            root, gateway = qweb.PREFIXES
            assert (await client.get(root + "/")).status_code == 401
            unbound = await client.get(
                gateway + "/embed", headers={"X-Test-Account": "unbound", "X-QQ": "10001"}
            )
            assert unbound.status_code == 403
            headers = {"X-Test-Account": "10001", "X-QQ": "10002"}
            for prefix in (root, gateway):
                page = await client.get(prefix + "/embed", headers=headers)
                assert "./assets/app.js" in page.text
                assert page.headers["cache-control"] == "private, no-store"
                missing_admin = await client.get(prefix + "/api/qweb/manifest", headers=headers)
                assert missing_admin.status_code == 403
            request = {"action": "open", "province": "河北", "side": "short", "amount": "1000"}
            blocked = await client.post(gateway + "/api/trade", json=request, headers=headers)
            assert blocked.status_code == 403
            assert not await engine.recent_trades("10001", None, 10)
            headers["X-CSRF-Token"] = "test-token"
            invalid = await client.post(
                root + "/api/trade", json={**request, "province": "未知"}, headers=headers
            )
            assert invalid.status_code == 422
            opened = await client.post(root + "/api/trade", json=request, headers=headers)
            assert opened.status_code == 200, opened.text
            data = await client.get(
                gateway + "/api/workbench", params={"province": "河北"}, headers=headers
            )
            assert data.status_code == 200, data.text
            account = data.json()["account"]
            assert account["cash"] == 9000
            assert [item["side"] for item in account["positions"]] == ["short"]
            assert not await engine.recent_trades("10002", None, 10)
            group = await engine.quote("10001", "group", hebei)
            assert group.account.cash == 8500
            exported = await client.get(root + "/api/trades.csv", headers=headers)
            assert "做空" in exported.text
            assert "做多" not in exported.text
    finally:
        await store.close()


async def test_group_scope_checks_user_and_action_before_accessing_shared_game(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sys import modules

    engine, store, _ = await make_engine(tmp_path, {"value": at(27, 10, 0)})
    monkeypatch.setattr(qweb, "get_engine", lambda: engine)
    checked: list[str] = []

    async def groups(account: SimpleNamespace) -> list[dict[str, str]]:
        return [{"id": "789", "name": "天气群"}] if account.qq == 10001 else []

    async def context(account: SimpleNamespace, group: int, command: str):
        if account.qq != 10001 or group != 789:
            raise HTTPException(403, "未取得当前成员资格")
        checked.append(command)
        plugin = (
            "another_plugin"
            if command.startswith("/天气战士卖出 ")
            else "nonebot_plugin_weather_fighter"
        )
        return None, None, {"plugin": plugin}

    monkeypatch.setitem(
        modules,
        "src.qi_web.services.chat_actions",
        SimpleNamespace(account_groups=groups, group_context=context),
    )
    app = FastAPI()
    host = SimpleNamespace(require_membership=member, admin_account=admin, csrf_protected=csrf)
    assert qweb.mount_webui(app, host)
    prefix = qweb.PREFIXES[1] + "/api/"
    headers = {"X-Test-Account": "10001", "X-CSRF-Token": "test-token"}
    opening = {"action": "open", "side": "long", "province": "河北", "amount": "20%"}
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers=headers
        ) as client:
            assert (await client.get(prefix + "groups")).json()["groups"] == [
                {"id": "789", "name": "天气群"}
            ]
            assert (
                await client.post(prefix + "trade?group_id=789", json=opening)
            ).status_code == 200
            assert (
                await client.post(prefix + "trade?group_id=789", json={**opening, "side": "short"})
            ).status_code == 403
            assert (
                await client.post(prefix + "trade?group_id=987", json=opening)
            ).status_code == 403
            assert (
                await client.get(
                    prefix + "trades.csv?group_id=789",
                    headers={"X-Test-Account": "10002", "X-QQ": "10001"},
                )
            ).status_code == 403
            denied = await client.get(
                prefix + "workbench?province=河北&group_id=789", headers={"X-Test-Account": "10002"}
            )
            assert denied.status_code == 403
            assert (await client.get(prefix + "trades.csv?group_id=invalid")).status_code == 422
            ledger = await client.get(prefix + "workbench?province=河北&group_id=789")
            assert ledger.json()["account"]["positions"][0]["stake"] == 2000
            assert "河北省" in (await client.get(prefix + "trades.csv?group_id=789")).text
            assert "河北省" not in (await client.get(prefix + "trades.csv")).text
            assert len(await engine.recent_trades("10001", "789", 10)) == 1
            assert not await engine.recent_trades("10002", "789", 10)
            closed = await client.post(
                prefix + "trade?group_id=789", json={"action": "close", "province": "河北"}
            )
            assert closed.status_code == 200
        assert checked == [
            "/天气战士买入 河北 20%",
            "/天气战士卖出 河北 20%",
            "/天气战士行情 河北省",
            "/天气战士行情",
            "/天气战士平仓 河北",
        ]
    finally:
        await store.close()
