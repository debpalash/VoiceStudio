"""Tailscale Serve lifecycle for this backend, including its MCP allowlist."""
import logging
import shutil
import subprocess
import threading

from core import prefs
from services import mcp_sharing, network_share
from services.tailscale_cli import (
    _DEFAULT_PORTS, _FALLBACK_PORT, _is_our_proxy, _pick_port, _serve_config,
    _url, _web_handlers, configured_urls, has_funnel, read_status,
)

_ADMIN_DNS = "https://login.tailscale.com/admin/dns"
_SERVE_LOCK = threading.Lock()
# Startup skips enable if Stop advanced this counter while it was busy.
_stops = 0
logger = logging.getLogger("omnivoice.tailscale")


def _cli():
    return shutil.which("tailscale")


def status() -> dict:
    return read_status(_cli())


def serving_url(dns: str, port: int | None = None, *, unavailable: str | None = "") -> str | None:
    """Return the live proxy URL, "" if absent or the caller's fallback on read failure."""
    if not dns:
        return ""
    config = _current_config()
    if config is None:
        return unavailable
    target = network_share.backend_port() if port is None else port
    return next(configured_urls(config, dns, target, match_dns=False), "")


def _current_config() -> dict | None:
    cli = _cli()
    return _serve_config(cli) if cli else None


def stop_count() -> int:
    return _stops


def _sync_mcp(app, port=None, *, changes: dict | None = None, stopped=False) -> bool:
    lookup = changes["tailscale_serve"] if changes else mcp_sharing.needs_tailnet_lookup()
    st = status() if lookup else {}
    dns = st.get("magic_dns_name", "").lower() if st.get("running") else ""
    config = _current_config() if dns else {}
    if config is None or st.get("unavailable"):
        if not changes:
            mcp_sharing.set_tailnet(app, "", [])
        return False  # An unsuccessful PUT must leave both preferences and hosts intact.
    funnel = has_funnel(config, dns)
    if stopped:  # External foreground sessions are independent of our --bg share.
        config = {"Foreground": config.get("Foreground")}
    target = network_share.backend_port() if port is None else port
    urls = [] if funnel else list(configured_urls(config, dns, target, match_dns=True))
    if changes:
        prefs.update_mapping("mcp_sharing", changes)
    mcp_sharing.set_tailnet(app, dns, urls, funnel=funnel)
    return True


def refresh_mcp_hosts(app, *, changes: dict | None = None) -> bool:
    """Serialize discovery and any preference write with Start/Stop."""
    with _SERVE_LOCK:
        return _sync_mcp(app, changes=changes)


def serve_enable(
    port: int | None = None, *, app=None, unless_stopped_after: int | None = None,
) -> dict:
    """Serve this backend; with `unless_stopped_after`, do nothing if Stop ran since."""
    with _SERVE_LOCK:
        if unless_stopped_after is not None and _stops != unless_stopped_after:
            return {"ok": False, "error": "Tailscale sharing was stopped during startup; left off."}
        result = _serve_enable_locked(port)
        # A previous --bg share can survive even if this command failed.
        if app is not None:
            _sync_mcp(app, port)
        return result


def _run(args):
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        if r.returncode != 0:
            diagnostic = (r.stderr or r.stdout or "tailscale serve failed").strip()
            logger.error("Tailscale command exited with code %s: %.2000r", r.returncode, diagnostic)
            return {"ok": False, "error": "tailscale command failed"}
        return {"ok": True, "error": ""}
    except Exception:
        logger.exception("Tailscale command failed")
        return {"ok": False, "error": "tailscale command failed"}


def _serve_enable_locked(port: int | None = None) -> dict:
    if port is None:
        port = network_share.backend_port()
    cli = _cli()
    if not cli:
        return {"ok": False, "error": "Tailscale CLI not found. Install Tailscale and sign in first."}
    st = status()
    if not st.get("running"):
        return {
            "ok": False,
            "error": "Tailscale is installed but not running. Run `tailscale up` (and sign in), then retry.",
        }
    config = _serve_config(cli)
    if config is None:
        return {"ok": False, "error": "Could not read the Tailscale serve config; nothing was changed."}
    dns = st.get("magic_dns_name", "")
    target = f"http://127.0.0.1:{port}"

    # Without certificate domains --https fails. Fall back to HTTP on any failure.
    if st.get("cert_domains"):
        https_port = _pick_port(config, "https", port)
        if https_port is not None:
            https = _run([cli, "serve", "--bg", f"--https={https_port}", target])
            if https["ok"]:
                return {"ok": True, "scheme": "https", "url": _url("https", dns, https_port)}

    http_port = _pick_port(config, "http", port)
    if http_port is None:
        return {
            "ok": False,
            "error": (
                f"Tailscale ports {_DEFAULT_PORTS['http']} and {_FALLBACK_PORT} already serve other apps "
                "on this machine; VoiceStudio left them unchanged."
            ),
        }
    http = _run([cli, "serve", "--bg", f"--http={http_port}", target])
    if http["ok"]:
        return {
            "ok": True,
            "scheme": "http",
            "url": _url("http", dns, http_port),
            "note": (
                "Served over HTTP on your tailnet (the WireGuard tunnel encrypts it). "
                f"For an https:// URL, enable HTTPS Certificates in the admin console ({_ADMIN_DNS})."
            ),
        }
    return {
        "ok": False,
        "error": (
            f"tailscale serve failed: {http['error'] or 'unknown error'}. "
            f"Ensure MagicDNS is enabled for your tailnet ({_ADMIN_DNS})."
        ),
    }


def serve_disable(port: int | None = None, *, app=None) -> dict:
    """Remove only the serve handlers that proxy to this backend."""
    global _stops
    with _SERVE_LOCK:
        _stops += 1
        result = _serve_disable_locked(port)
        if app is not None and result["ok"]:
            _sync_mcp(app, port, stopped=True)
        return result


def _serve_disable_locked(port: int | None = None) -> dict:
    if port is None:
        port = network_share.backend_port()
    cli = _cli()
    if not cli:
        return {"ok": True}
    failed = {
        "ok": False,
        "error": "Tailscale sharing could not be disabled. Check that Tailscale is running and retry.",
    }
    config = _serve_config(cli)
    if config is None:
        # Fail closed: without the config we cannot tell our share from others.
        logger.warning("Tailscale sharing could not be disabled: serve config unreadable")
        return failed
    tcp = config.get("TCP") or {}
    ours = sorted(
        {(p, mount) for p, mount, h in _web_handlers(config) if _is_our_proxy(h.get("Proxy"), port)}
    )
    for serve_port, mount in ours:
        entry = tcp.get(str(serve_port)) or {}
        scheme = "https" if entry.get("HTTPS") else "http"
        args = [cli, "serve", f"--{scheme}={serve_port}"]
        if mount not in ("", "/"):
            args.append(f"--set-path={mount}")
        args.append("off")
        if not _run(args)["ok"]:
            logger.warning("Tailscale sharing could not be disabled on port %s", serve_port)
            return failed
    return {"ok": True}
