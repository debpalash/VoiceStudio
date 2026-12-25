"""Shared HTTP client for outbound calls (HuggingFace, etc).

Ask for the lazily-created singleton wherever you need to make an external HTTP
call:

    from api.http_client import get_http_client
    resp = await get_http_client().get("https://huggingface.co/api/...")

The client is created on first use and reuses connections via keep-alive,
avoiding the overhead of creating a new connection per request.
"""
from __future__ import annotations

import httpx

# Singleton — created lazily, shared across all async endpoints.
_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    """Return the shared httpx client, creating it on first call.

    A client someone closed directly is replaced: it can never send again (#4918).
    """
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
                keepalive_expiry=30.0,
            ),
            follow_redirects=True,
            http2=False,  # HuggingFace Hub doesn't support h2 consistently
        )
    return _client


async def close_http_client() -> None:
    """Close the shared client. Call during app shutdown."""
    global _client
    # Forget it first, so a request arriving while it closes gets a fresh one.
    client, _client = _client, None
    if client is not None:
        await client.aclose()
