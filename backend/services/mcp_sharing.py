"""Temporary MCP transport entries owned by each built-in sharing mode."""
from core import prefs

LAN_PREF = "offer_mcp_over_lan_share"
TAILSCALE_PREF = "offer_mcp_over_tailscale"


def lan_enabled() -> bool:
    return prefs.get(LAN_PREF, True) is True


def tailscale_enabled() -> bool:
    return prefs.get(TAILSCALE_PREF, False) is True


def _update(entries: list[str], owned: set[str], wanted: list[str]) -> set[str]:
    retained = owned.intersection(wanted)
    for entry in owned - retained:
        if entry in entries:
            entries.remove(entry)
    for entry in wanted:
        if entry not in entries:
            entries.append(entry)
            retained.add(entry)
    return retained


def update_allowlist(
    app, source: str, hosts: list[str], origins: list[str],
) -> None:
    security = getattr(app.state, "mcp_transport_security", None)
    if security is None:
        return
    state_key = f"mcp_{source}_entries"
    previous, owned_hosts, owned_origins = getattr(app.state, state_key, (None, set(), set()))
    if previous is not security:
        owned_hosts, owned_origins = set(), set()
    # Each source serializes updates with its share lifecycle. LAN and
    # Tailscale use separate address spaces (IP literals and MagicDNS).
    setattr(app.state, state_key, (
        security,
        _update(security.allowed_hosts, owned_hosts, hosts),
        _update(security.allowed_origins, owned_origins, origins),
    ))
