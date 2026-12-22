"""The shared client is never handed out once closed (#4918)."""
import asyncio

import httpx


def test_a_client_closed_elsewhere_is_replaced(monkeypatch):
    from api import http_client

    monkeypatch.setattr(http_client, "_client", None)

    async def run():
        first = http_client.get_http_client()
        await first.aclose()
        second = http_client.get_http_client()
        assert second is not first and not second.is_closed
        assert http_client.get_http_client() is second
        await http_client.close_http_client()
        assert second.is_closed

    asyncio.run(run())


def test_a_request_during_shutdown_gets_an_open_client(monkeypatch):
    from api import http_client

    seen = []

    class Slow(httpx.AsyncClient):
        async def aclose(self):
            seen.append(http_client.get_http_client())
            await super().aclose()

    async def run():
        old = Slow()
        monkeypatch.setattr(http_client, "_client", old)
        await http_client.close_http_client()
        assert seen[0] is not old and not seen[0].is_closed
        await http_client.close_http_client()

    asyncio.run(run())
