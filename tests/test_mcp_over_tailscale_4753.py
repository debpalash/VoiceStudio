"""#4753: opt-in MCP over Tailscale Serve admits this node's MagicDNS name."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from mcp.server.transport_security import (  # noqa: E402
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)

from services import tailscale  # noqa: E402

DNS = "studio.tail1234.ts.net"


@pytest.fixture
def app():
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*"],
        allowed_origins=["http://127.0.0.1:*"],
    )
    yield SimpleNamespace(state=SimpleNamespace(mcp_transport_security=security))
    tailscale.set_mcp_tailnet_host(SimpleNamespace(state=SimpleNamespace()), "", enabled=False)


def _admits(app, host: str) -> bool:
    return TransportSecurityMiddleware(app.state.mcp_transport_security)._validate_host(host)


def test_off_by_default_keeps_the_tailnet_host_rejected(app, monkeypatch):
    monkeypatch.delenv("OMNIVOICE_MCP_OVER_TAILSCALE", raising=False)
    tailscale.sync_mcp_tailnet_host(app, f"https://{DNS}")
    assert not _admits(app, DNS)


def test_opt_in_admits_the_serve_host_with_and_without_a_port(app, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    tailscale.sync_mcp_tailnet_host(app, f"https://{DNS}")
    assert _admits(app, DNS)
    assert _admits(app, f"{DNS}:8443")
    assert not _admits(app, "other.tail1234.ts.net")


def test_repeated_enable_adds_no_duplicates_and_disable_restores(app, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    security = app.state.mcp_transport_security
    before_hosts = list(security.allowed_hosts)
    before_origins = list(security.allowed_origins)
    tailscale.sync_mcp_tailnet_host(app, f"https://{DNS}")
    tailscale.sync_mcp_tailnet_host(app, f"http://{DNS}:8080")
    assert security.allowed_hosts.count(DNS) == 1
    tailscale.set_mcp_tailnet_host(app, "", enabled=False)
    assert security.allowed_hosts == before_hosts
    assert security.allowed_origins == before_origins
    assert not _admits(app, DNS)


def test_startup_sync_looks_up_a_share_left_on(app, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setattr(tailscale, "serving_url", lambda dns, port=None: f"https://{dns}")
    tailscale.sync_mcp_tailnet_host(app)
    assert _admits(app, DNS)


def test_startup_sync_registers_nothing_without_a_share(app, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setattr(tailscale, "serving_url", lambda dns, port=None: "")
    tailscale.sync_mcp_tailnet_host(app)
    assert not _admits(app, DNS)
