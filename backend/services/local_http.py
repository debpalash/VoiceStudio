"""Plain HTTP to servers on this computer or the user's own network."""
from __future__ import annotations

from urllib.parse import urlsplit


def is_private_ip_literal(host: str) -> bool:
    """True only for a private, loopback or link-local IP *literal*.

    DNS names are never accepted: a name can resolve to a public address (or be
    re-pointed after the check), so the opt-in requires the user to type the
    LAN address itself. IPv4-mapped IPv6 is judged by its IPv4 address.
    """
    from ipaddress import IPv6Address, ip_address
    try:
        ip = ip_address(host.strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified or ip.is_multicast:
        return False
    return ip.is_loopback or ip.is_link_local or ip.is_private


def avoids_proxy(base_url: str | None) -> bool:
    """True for plain HTTP to this computer or a LAN address: an environment
    proxy would see the key and the text."""
    try:
        url = urlsplit(base_url or "")
        host = url.hostname or ""
    except ValueError:
        return False
    return url.scheme == "http" and (host == "localhost" or is_private_ip_literal(host))


def direct_client_kwargs(base_url: str | None) -> dict:
    """OpenAI client options for a server that ``avoids_proxy``."""
    if not avoids_proxy(base_url):
        return {}
    import httpx

    # Only this server goes direct, so a redirect elsewhere keeps the user's
    # certificates and proxy. The SDK follows redirects by default and applies
    # its own timeouts.
    server = "http://" + urlsplit(base_url).netloc.rpartition("@")[2]
    return {"http_client": httpx.Client(mounts={server: None}, follow_redirects=True)}
