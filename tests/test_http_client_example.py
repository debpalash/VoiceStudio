"""Exercise the public example without connecting to the network."""
import asyncio

import httpx


def test_documented_http_client_reuses_connections(monkeypatch):
    from api import http_client
    from api.http_client import get_http_client

    def respond(request):
        return httpx.Response(200, text=request.url.path)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(http_client, "_client", client)

    async def run():
        try:
            response = await get_http_client().get("https://example.invalid/test")
            assert response.text == "/test"
            assert get_http_client() is client
            assert "from api.http_client import get_http_client" in http_client.__doc__
            assert not hasattr(http_client, "http")
        finally:
            await http_client.close_http_client()
        assert client.is_closed

    asyncio.run(run())
