"""Read Tailscale status and identify the Serve handlers for this backend."""
import json
import logging
import subprocess
from urllib.parse import urlsplit

logger = logging.getLogger("omnivoice.tailscale")


def read_status(cli) -> dict:
    out = {
        "installed": False,
        "running": False,
        "magic_dns_name": "",
        "tailnet_ips": [],
        "cert_domains": [],
    }
    if not cli:
        return out
    out["installed"] = True
    try:
        r = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if r.returncode != 0:
            return out
        data = json.loads(r.stdout or "{}")
        out["running"] = data.get("BackendState") == "Running"
        self_ = data.get("Self") or {}
        out["magic_dns_name"] = (self_.get("DNSName") or "").rstrip(".")
        out["tailnet_ips"] = self_.get("TailscaleIPs") or []
        out["cert_domains"] = data.get("CertDomains") or []
    except Exception:
        pass
    return out


def _run(args):
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        if r.returncode != 0:
            diagnostic = (r.stderr or r.stdout or "tailscale serve failed").strip()
            logger.error(
                "Tailscale command exited with code %s: %.2000r",
                r.returncode,
                diagnostic,
            )
            return {"ok": False, "error": "tailscale command failed"}
        return {"ok": True, "error": ""}
    except Exception:
        logger.exception("Tailscale command failed")
        return {"ok": False, "error": "tailscale command failed"}


# The serve config is machine-wide: every app on this node shares it. We only
# ever add or remove handlers that proxy to this backend, so another app's
# share is never overwritten (Enable) or wiped (Disable, which used to run
# `tailscale serve reset`).
_DEFAULT_PORTS = {"https": 443, "http": 80}
# Used when the default port already serves another app on this machine.
_FALLBACK_PORT = 10000
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost"}


def _serve_config(cli):
    """Read the machine's current ``tailscale serve`` configuration.

    Returns the parsed dict (empty when nothing is served), or ``None`` when
    the config could not be read; callers must then leave the config alone.
    """
    try:
        r = subprocess.run(
            [cli, "serve", "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if r.returncode != 0:
            logger.warning("tailscale serve status exited with code %s", r.returncode)
            return None
        out = r.stdout or ""
        # Some versions print a version-mismatch notice before the JSON.
        brace = out.find("{")
        config = json.loads(out[brace:]) if brace >= 0 else {}
        return config if isinstance(config, dict) else None
    except Exception:
        logger.exception("Could not read the tailscale serve configuration")
        return None


def _is_our_proxy(proxy, backend_port: int) -> bool:
    if not isinstance(proxy, str) or not proxy:
        return False
    raw = proxy if "://" in proxy else f"http://{proxy}"
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError:
        return False
    return (
        u.scheme == "http"
        and (u.hostname or "") in _LOOPBACK_HOSTS
        and port == backend_port
        and u.path in ("", "/")
    )


def _web_handlers(config: dict, dns: str | None = None):
    """Yield (port, mount_path, handler) for every web handler in the config."""
    web = config.get("Web") or {}
    if not isinstance(web, dict):
        return
    for host_port, entry in web.items():
        try:
            host, raw_port = host_port.rsplit(":", 1)
            port = int(raw_port)
        except ValueError:
            continue
        if dns is not None and host.lower() != dns.lower():
            continue
        handlers = (entry or {}).get("Handlers") or {}
        if not isinstance(handlers, dict):
            continue
        for mount, handler in handlers.items():
            yield port, mount, handler if isinstance(handler, dict) else {}


def _port_owner(config: dict, port: int, backend_port: int) -> str:
    """'free', 'ours' (only this backend is served there) or 'other'."""
    tcp = (config.get("TCP") or {}).get(str(port))
    handlers = [h for p, _, h in _web_handlers(config) if p == port]
    if tcp is None and not handlers:
        return "free"
    if isinstance(tcp, dict) and (tcp.get("TCPForward") or tcp.get("TerminateTLS")):
        return "other"
    if handlers and all(_is_our_proxy(h.get("Proxy"), backend_port) for h in handlers):
        return "ours"
    return "other"


def _pick_port(config: dict, scheme: str, backend_port: int):
    for candidate in (_DEFAULT_PORTS[scheme], _FALLBACK_PORT):
        if _port_owner(config, candidate, backend_port) in ("free", "ours"):
            return candidate
        logger.info("Tailscale %s port %s already serves another app; not overwriting it", scheme, candidate)
    return None


def _url(scheme: str, dns: str, port: int) -> str:
    if not dns:
        return ""
    if _DEFAULT_PORTS.get(scheme) == port:
        return f"{scheme}://{dns}"
    return f"{scheme}://{dns}:{port}"


def has_funnel(config: dict, dns: str) -> bool:
    return any(
        enabled and host_port.rsplit(":", 1)[0].lower() == dns.lower()
        for host_port, enabled in (config.get("AllowFunnel") or {}).items()
    ) or any(has_funnel(child, dns) for child in (config.get("Foreground") or {}).values())


def configured_urls(config: dict, dns: str, port: int, *, match_dns: bool):
    tcp = config.get("TCP") or {}
    handlers = _web_handlers(config, dns if match_dns else None)
    for serve_port, mount, handler in sorted(handlers, key=lambda item: item[0]):
        if _is_our_proxy(handler.get("Proxy"), port):
            scheme = "https" if (tcp.get(str(serve_port)) or {}).get("HTTPS") else "http"
            base = _url(scheme, dns, serve_port)
            if mount and mount != "/":
                yield f"{base}/{mount.lstrip('/')}"
            else:
                yield base
