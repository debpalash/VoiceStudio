"""Preferences and temporary MCP transport entries for built-in shares."""
import os
import re
from urllib.parse import urlsplit

from core import prefs
from services.tailscale_cli import _DEFAULT_PORTS


def preferences() -> dict:
    saved = prefs.get("mcp_sharing", {})
    return saved if isinstance(saved, dict) else {}


def lan_enabled() -> bool:
    return preferences().get("lan_share", True) is True


def tailscale_enabled(*, manual: bool = False) -> bool:
    default = os.getenv("OMNIVOICE_MCP_OVER_TAILSCALE", "").strip().lower() in {"1", "true", "yes", "on"}
    return preferences().get("tailscale_serve", default or manual) is True


def _update(entries: list[str], owned: set[str], wanted: list[str]) -> set[str]:
    """Never claim an entry added explicitly by OMNIVOICE_MCP_ALLOWED_HOSTS."""
    retained = owned.intersection(wanted)
    for entry in owned - retained:
        if entry in entries:
            entries.remove(entry)
    for entry in wanted:
        if entry not in entries:
            entries.append(entry)
            retained.add(entry)
    return retained


def update_allowlist(app, source: str, hosts: list[str], origins: list[str] | None = None) -> None:
    security = getattr(app.state, "mcp_transport_security", None)
    if security is None:
        return
    if origins is None:
        origins = [f"{scheme}://{host}" for host in hosts for scheme in ("http", "https")]
    state_key = f"mcp_{source}_entries"
    previous, owned_hosts, owned_origins = getattr(app.state, state_key, (None, set(), set()))
    if previous is not security:
        owned_hosts, owned_origins = set(), set()
    # LAN and Tailscale use separate address spaces and lifecycle locks.
    setattr(app.state, state_key, (
        security,
        _update(security.allowed_hosts, owned_hosts, hosts),
        _update(security.allowed_origins, owned_origins, origins),
    ))


def _manual_hosts() -> set[str]:
    # Normalize for discovery only. The SDK keeps the exact configured entries.
    return {entry.strip().lower() for entry in os.getenv("OMNIVOICE_MCP_ALLOWED_HOSTS", "").split(",")}


def _is_tailnet_host(entry: str) -> bool:
    host, separator, port = entry.partition(":")
    if separator and port != "*":
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            return False
    return len(host) <= 253 and re.fullmatch(
        r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+ts\.net", host
    ) is not None


def needs_tailnet_lookup() -> bool:
    # Existing manual MagicDNS entries may already offer MCP before the first
    # Settings change. Don't run the CLI for users without either opt-in.
    return tailscale_enabled(manual=any(_is_tailnet_host(entry) for entry in _manual_hosts()))


def set_tailnet(app, dns: str, urls: list[str], *, funnel: bool = False) -> None:
    """Apply the current private Serve URLs, preserving manually allowed hosts."""
    manual = _manual_hosts()
    origins = []
    app.state.mcp_manual_tailnet = False
    for url in urls:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in origins:
            origins.append(origin)
        # Serve omits the default port in displayed URLs, but clients may send
        # it in Host. Both an explicit port and :* then admit the request.
        port = parts.port or _DEFAULT_PORTS[parts.scheme]
        if manual.intersection((parts.netloc, f"{dns}:{port}", f"{dns}:*")):
            app.state.mcp_manual_tailnet = True
    hosts = [dns, f"{dns}:*"] if origins and tailscale_enabled() else []
    # A saved off switch must also work for users of the old manual workaround.
    choice = preferences().get("tailscale_serve")
    # Losing discovery cannot prove that a previously detected Funnel is private.
    keep_blocked = not dns and getattr(app.state, "mcp_tailnet_blocked", False)
    app.state.mcp_tailnet_blocked = keep_blocked or funnel or (choice is not None and not hosts)
    update_allowlist(app, "tailscale", hosts, origins if hosts else [])
