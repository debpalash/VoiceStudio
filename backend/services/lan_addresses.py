"""Find and rank LAN addresses for the network share panel."""
import ipaddress
import socket
import sys
from typing import Optional

import psutil


# Adapters that exist only on this machine (container bridges, VM host-only
# networks). Their addresses are listed after the real Wi-Fi/Ethernet
# address: a phone on the same Wi-Fi cannot reach 172.17.0.1 or 192.168.56.1
# (#3415). They are kept rather than dropped because a bridged setup
# (Hyper-V external switch, a Linux br0) can carry the real LAN address under
# such a name, so the default-route address on one still ranks first.
_VIRTUAL_ADAPTER_PREFIXES = (
    "docker", "br-", "veth", "virbr", "vboxnet", "vmnet", "vnic", "lxc", "lxd",
    "cni", "flannel", "podman", "awdl", "llw", "anpi", "gif", "stf", "bridge",
)
_VIRTUAL_ADAPTER_WORDS = (
    "virtual", "vethernet", "hyper-v", "wsl", "vmware", "virtualbox", "host-only",
    "npcap", "loopback", "docker",
)
# Tunnels (VPNs, overlays) lead somewhere else, never to the local Wi-Fi.
# A full-tunnel VPN owns the default route, so its address must not win the
# default-route rank: it is always listed last.
_TUNNEL_ADAPTER_PREFIXES = ("utun", "tun", "tap", "wg", "ppp", "ipsec", "zt", "ham")
_TUNNEL_ADAPTER_WORDS = (
    "tailscale", "zerotier", "hamachi", "radmin", "wireguard", "openvpn", "vpn",
    "tap-windows", "anyconnect", "cisco", "fortinet", "forticlient", "globalprotect",
    "pangp", "juniper", "pulse", "nordlynx", "proton", "mullvad", "tunnel",
)
_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")  # Tailscale and carrier NAT
# Any address works as the probe target: connect() on a UDP socket only asks
# the kernel which source address its route would use. No packet is sent.
_ROUTE_PROBE_TARGET = ("192.0.2.1", 9)  # TEST-NET-1 (RFC 5737)


def _is_virtual_adapter(name: str) -> bool:
    lowered = name.strip().lower()
    return lowered.startswith(_VIRTUAL_ADAPTER_PREFIXES) or any(
        word in lowered for word in _VIRTUAL_ADAPTER_WORDS
    )


def _windows_tunnel(name: str) -> bool:
    """Windows psutil omits pointopoint. Query the adapter type by its friendly name."""
    if sys.platform != "win32":
        return False
    import ctypes

    luid = ctypes.c_uint64()
    try:
        result = ctypes.windll.iphlpapi.ConvertInterfaceAliasToLuid(name, ctypes.byref(luid))
    except (AttributeError, OSError):
        return False
    # NET_LUID.IfType occupies the upper 16 bits. IF_TYPE_PPP and IF_TYPE_TUNNEL.
    return result == 0 and (luid.value >> 48) in (23, 131)


def _is_tunnel(name: str, address: ipaddress.IPv4Address, stats: dict) -> bool:
    """Whether an address sits on a VPN/overlay tunnel rather than the LAN."""
    lowered = name.strip().lower()
    if lowered.startswith(_TUNNEL_ADAPTER_PREFIXES) or any(
        word in lowered for word in _TUNNEL_ADAPTER_WORDS
    ):
        return True
    if address in _CGNAT:
        return True
    flags = str(getattr(stats.get(name), "flags", "") or "")
    return "pointopoint" in flags.split(",") or _windows_tunnel(name)


def default_route_ipv4() -> Optional[str]:
    """The IPv4 source address of this machine's default route, if any.

    That is the address on the network the user is actually connected to,
    which is the one other devices on that Wi-Fi/Ethernet can reach. Offline
    or with no default route it returns None and ranking falls back to
    adapter kind.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(_ROUTE_PROBE_TARGET)
            address = probe.getsockname()[0]
    except OSError:
        return None
    if not address or address.startswith(("0.", "127.", "169.254.")):
        return None
    return address


def _interface_is_up(stats: dict, name: str) -> bool:
    entry = stats.get(name)
    # Unknown stats (psutil could not read them) never hide an address.
    return entry is None or bool(getattr(entry, "isup", True))


def _point_to_point(name: str, address, links: set[str]) -> bool:
    """Use peer and link metadata even when interface flags are missing."""
    if getattr(address, "ptp", None):
        return True
    if name in links or getattr(address, "broadcast", None):
        return False
    # A host route needs no LAN. For wider subnets, only infer a layer-3
    # interface from a missing link when this host actually reports links.
    return getattr(address, "netmask", None) == "255.255.255.255" or bool(links)


def _active_ipv4(interfaces: dict, stats: dict):
    seen = set()
    for name, addrs in interfaces.items():
        if not _interface_is_up(stats, name):
            continue
        for item in addrs:
            if item.family != socket.AF_INET or item.address in seen:
                continue
            try:
                ip = ipaddress.IPv4Address(item.address)
            except ValueError:
                continue
            if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
                continue
            seen.add(item.address)
            yield name, item, ip


def ranked_ipv4_addresses(primary: str | None, interfaces: dict) -> list[str]:
    """IPv4 addresses another device may use to reach this machine, best first.

    The share panel shows one QR code per address and users scan the first
    one, so order matters (#3415): the default-route address (unless a VPN
    owns the route), then private (RFC 1918) addresses on physical adapters,
    then other physical addresses, then container/VM adapters, then VPN and
    overlay tunnels. Loopback, link-local and addresses on
    adapters that are down are never listed.
    """
    try:
        stats = psutil.net_if_stats()
    except Exception:  # noqa: BLE001 — stats are a ranking hint only
        stats = {}
    candidates = list(_active_ipv4(interfaces, stats))
    links = {
        name for name, _, _ in candidates
        if any(item.family == psutil.AF_LINK and item.address for item in interfaces[name])
    }

    def rank(candidate):
        name, item, ip = candidate
        if _point_to_point(name, item, links) or _is_tunnel(name, ip, stats):
            return 4
        if item.address == primary:
            return 0
        if _is_virtual_adapter(name):
            return 3
        return 1 if ip.is_private else 2

    return [item.address for _, item, _ in sorted(candidates, key=rank)]
