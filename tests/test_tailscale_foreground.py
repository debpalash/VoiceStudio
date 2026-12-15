"""Foreground Serve sessions belong to their owners, even when proxying VoiceStudio."""
from types import SimpleNamespace

DNS = "studio.test.ts.net"


def _share(port=443, *, dns=DNS, backend=3900, scheme="HTTPS", mount="/"):
    proxy = {"Proxy": f"http://127.0.0.1:{backend}"}
    return {
        "TCP": {str(port): {scheme: True}},
        "Web": {f"{dns}:{port}": {"Handlers": {mount: proxy}}},
    }


def test_discovery_uses_each_sessions_protocol_and_filters_host_and_target():
    from services.tailscale_cli import configured_urls

    config = _share(80, scheme="HTTP")
    config["Foreground"] = {
        "voice": {"Foreground": {"nested": _share(8443, mount="/voice")}},
        "other-host": _share(443, dns="elsewhere.test.ts.net"),
        "other-app": _share(10000, backend=5000),
    }
    assert list(configured_urls(config, DNS, 3900, match_dns=True)) == [
        f"http://{DNS}", f"https://{DNS}:8443/voice",
    ]
    assert list(configured_urls(config, DNS, 3900, match_dns=False)) == [f"http://{DNS}"]


def test_enabling_mcp_keeps_manual_access_on_private_foreground_share(monkeypatch, tmp_path):
    from core import prefs
    from services import tailscale

    config = {"Foreground": {"session": _share()}}
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", DNS)
    monkeypatch.setenv("OMNIVOICE_PORT", "3900")
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setattr(tailscale, "_current_config", lambda: config)
    security = SimpleNamespace(allowed_hosts=[DNS], allowed_origins=[])
    app = SimpleNamespace(state=SimpleNamespace(mcp_transport_security=security))
    prefs.update_mapping("mcp_sharing", {"tailscale_serve": True})
    tailscale.refresh_mcp_hosts(app)
    assert not app.state.mcp_tailnet_blocked
    assert app.state.mcp_manual_tailnet
    assert security.allowed_origins == [f"https://{DNS}"]

    config["Foreground"]["public"] = {"AllowFunnel": {f"{DNS}:8443": True}}
    tailscale.refresh_mcp_hosts(app)
    assert app.state.mcp_tailnet_blocked
    assert security.allowed_hosts == [DNS]
    assert not security.allowed_origins


def test_foreground_ports_are_reserved_but_never_managed(monkeypatch):
    from services import tailscale
    from services.tailscale_cli import _pick_port

    config = {"Foreground": {"session": _share()}}
    assert _pick_port(config, "https", 3900) == 10000
    config["Foreground"]["other"] = _share(10000, backend=5000)
    assert _pick_port(config, "https", 3900) is None
    monkeypatch.setattr(tailscale, "_cli", lambda: "tailscale")
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: config)
    calls = []
    monkeypatch.setattr(tailscale, "_run", lambda args: calls.append(args) or {"ok": True})
    assert tailscale._serve_disable_locked(3900)["ok"]
    assert not calls
