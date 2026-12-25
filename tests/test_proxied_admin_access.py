"""A local proxy's visitors never inherit this computer's admin rights (#4928)."""
import asyncio

import httpx
import pytest
import uvicorn
from fastapi import Depends, FastAPI
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware


def test_uvicorn_restores_the_visitor_address_by_default():
    assert uvicorn.Config(FastAPI()).proxy_headers is True


@pytest.mark.parametrize("server_mode", ["", "1"])
@pytest.mark.parametrize("headers, status", [
    ({}, 200),
    ({"X-Forwarded-For": "100.64.0.9"}, 403),
    ({"X-Forwarded-For": "127.0.0.1, 100.64.0.9"}, 403),
    ({"X-Forwarded-For": "100.64.0.9", "Tailscale-User-Login": "owner@example.com"}, 403),
])
def test_admin_through_a_loopback_proxy(monkeypatch, server_mode, headers, status):
    from api.dependencies import require_admin

    monkeypatch.setenv("OMNIVOICE_SERVER_MODE", server_mode)
    monkeypatch.setenv("OMNIVOICE_API_KEY", "a-long-administrator-key")
    app = FastAPI()

    @app.post("/admin", dependencies=[Depends(require_admin)])
    async def admin():
        return "ok"

    async def call():
        transport = httpx.ASGITransport(
            app=ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1"), client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            return (await client.post("/admin", headers=headers)).status_code

    assert asyncio.run(call()) == status
