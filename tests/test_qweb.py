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
