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
    out["unavailable"] = True
    try:
        r = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if r.returncode != 0:
            return out
        data = json.loads(r.stdout or "{}")
        if not isinstance(data.get("BackendState"), str) or not data["BackendState"]:
            return out
        self_ = data.get("Self") or {}
        # A malformed response must not leave a partially populated running state.
        out.update(
            running=data.get("BackendState") == "Running",
            magic_dns_name=(self_.get("DNSName") or "").rstrip("."),
            tailnet_ips=self_.get("TailscaleIPs") or [],
            cert_domains=data.get("CertDomains") or [],
        )
        del out["unavailable"]
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        logger.debug("Could not read Tailscale status", exc_info=True)
    return out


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
        out = (r.stdout or "").strip()
        # Some versions print a version-mismatch notice before the JSON.
        while out.startswith("Warning:"):
            out = out.partition("\n")[2].lstrip()
        if out == "null":  # No Serve config on this node.
            return {}
        if not out.startswith("{"):
            return None
        config = json.loads(out)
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


def _foreground(config: dict):
    sessions = config.get("Foreground")
    if isinstance(sessions, dict):
        yield from (child for child in sessions.values() if isinstance(child, dict))


def _port_owner(config: dict, port: int, backend_port: int) -> str:
    """'free', 'ours' (only this backend is served there) or 'other'."""
    # A foreground session belongs to its launcher even when it proxies to us.
    if any(_port_owner(child, port, backend_port) != "free" for child in _foreground(config)):
        return "other"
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
    ) or any(has_funnel(child, dns) for child in _foreground(config))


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
    # MCP can use external sessions. The Settings Stop button owns only background shares.
    if match_dns:
        for child in _foreground(config):
            yield from configured_urls(child, dns, port, match_dns=True)
