"""#4753: opt-in MCP over Tailscale Serve admits this node's MagicDNS name."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from mcp.server.transport_security import (
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)

DNS = "studio.tail1234.ts.net"


@pytest.fixture
def app():
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*"],
        allowed_origins=["http://127.0.0.1:*"],
    )
    return SimpleNamespace(state=SimpleNamespace(mcp_transport_security=security))


def _admits(app, host: str) -> bool:
    return TransportSecurityMiddleware(app.state.mcp_transport_security)._validate_host(host)


def test_off_by_default_keeps_the_tailnet_host_rejected(app, monkeypatch):
    from services import mcp_sharing

    monkeypatch.delenv("OMNIVOICE_MCP_OVER_TAILSCALE", raising=False)
    mcp_sharing.set_tailnet(app, DNS, [f"https://{DNS}"])
    assert not _admits(app, DNS)


def test_opt_in_admits_the_serve_host_with_and_without_a_port(app, monkeypatch):
    from services import mcp_sharing

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    mcp_sharing.set_tailnet(app, DNS, [f"https://{DNS}"])
    assert _admits(app, DNS)
    assert _admits(app, f"{DNS}:8443")
    assert not _admits(app, "other.tail1234.ts.net")


def test_repeated_enable_adds_no_duplicates_and_disable_restores(app, monkeypatch):
    from services import mcp_sharing

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    security = app.state.mcp_transport_security
    before_hosts = list(security.allowed_hosts)
    before_origins = list(security.allowed_origins)
    mcp_sharing.set_tailnet(app, DNS, [f"https://{DNS}"])
    mcp_sharing.set_tailnet(app, DNS, [f"http://{DNS}:8080"])
    assert security.allowed_hosts.count(DNS) == 1
    mcp_sharing.set_tailnet(app, "", [])
    assert security.allowed_hosts == before_hosts
    assert security.allowed_origins == before_origins
    assert not _admits(app, DNS)


def test_startup_sync_looks_up_a_share_left_on(app, monkeypatch):
    from services import tailscale

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setenv("OMNIVOICE_PORT", "3900")
    monkeypatch.setattr(tailscale, "_current_config", lambda: {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://localhost:3900"}}}},
    })
    tailscale.refresh_mcp_hosts(app)
    assert _admits(app, DNS)


def test_startup_sync_registers_nothing_without_a_share(app, monkeypatch):
    from services import tailscale

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setattr(tailscale, "_current_config", lambda: {})
    tailscale.refresh_mcp_hosts(app)
    assert not _admits(app, DNS)


@pytest.mark.parametrize("url,port,visible", [
    (f"http://{DNS}", 80, True),
    (f"https://{DNS}", 80, False),
    (f"https://{DNS}:10000", 443, False),
    (f"https://{DNS}:10000", 10000, True),
])
def test_manual_port_must_match_the_active_share(app, monkeypatch, url, port, visible):
    from services import mcp_sharing

    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", f"{DNS}:{port}")
    mcp_sharing.set_tailnet(app, DNS, [url])
    assert app.state.mcp_manual_tailnet is visible


def test_unreadable_status_revokes_previous_serve_host(app, monkeypatch):
    from services import mcp_sharing, tailscale

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.setattr(tailscale, "_cli", lambda: "tailscale")
    malformed = SimpleNamespace(returncode=0, stdout='{"BackendState":"Running","Self":{"DNSName":42}}')
    monkeypatch.setattr(tailscale.subprocess, "run", lambda *args, **kwargs: malformed)
    mcp_sharing.set_tailnet(app, DNS, [f"https://{DNS}"])
    assert _admits(app, DNS)

    tailscale.refresh_mcp_hosts(app)
    assert not _admits(app, DNS)
    assert _admits(app, "localhost:3900")
    assert not tailscale.status()["running"]
