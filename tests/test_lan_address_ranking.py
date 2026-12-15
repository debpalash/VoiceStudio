"""LAN sharing should offer the same first address with and without psutil flags."""
import ctypes
import socket
from types import SimpleNamespace

import psutil
import pytest


def _address(ip, mask="255.255.255.0"):
    return SimpleNamespace(family=socket.AF_INET, address=ip, netmask=mask)


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("peer", [True, False])
def test_unflagged_generic_tunnel_uses_portable_link_metadata(monkeypatch, platform, peer):
    from services import lan_addresses

    tunnel, wifi = "10.1.2.3", "192.168.10.4"
    interfaces = {"corpnet0": [_address(tunnel)], "Wi-Fi": [_address(wifi)]}
    if peer:
        interfaces["corpnet0"][0].ptp = "10.1.2.1"
    else:
        interfaces["Wi-Fi"].append(SimpleNamespace(family=psutil.AF_LINK, address="02:00:00:00:00:01"))
    stats = {name: SimpleNamespace(isup=True, flags="") for name in interfaces}
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)
    if platform == "win32":
        _windows_interfaces(monkeypatch, lan_addresses, None)
    else:
        monkeypatch.setattr(lan_addresses, "sys", SimpleNamespace(platform=platform))
    assert lan_addresses.ranked_ipv4_addresses(tunnel, interfaces) == [wifi, tunnel]


@pytest.mark.parametrize("if_type,flags,host_only", [
    (23, "", False), (131, "", False), (53, "", True),
    (0, "up,pointopoint,running", False),
])
def test_generic_default_tunnel_stays_after_wifi(monkeypatch, if_type, flags, host_only):
    from services import lan_addresses

    tunnel, wifi = "10.1.2.3", "192.168.10.4"
    interfaces = {
        "corpnet0": [_address(tunnel, "255.255.255.255" if host_only else "255.255.255.0")],
        "Wi-Fi": [_address(wifi)],
    }
    stats = {"corpnet0": SimpleNamespace(isup=True, flags=flags)}
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)
    if not flags:
        _windows_interfaces(monkeypatch, lan_addresses, if_type)
    assert lan_addresses.ranked_ipv4_addresses(tunnel, interfaces) == [wifi, tunnel]


def _windows_interfaces(monkeypatch, module, if_type):
    def lookup(name, result):
        if if_type is None:
            return 1
        value = (if_type if name == "corpnet0" else 71) << 48
        ctypes.cast(result, ctypes.POINTER(ctypes.c_uint64))[0] = value | 123
        return 0

    helper = SimpleNamespace(ConvertInterfaceAliasToLuid=lookup)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(iphlpapi=helper), raising=False)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"), raising=False)


def test_unusable_link_metadata_does_not_demote_a_default_bridge(monkeypatch):
    from services import lan_addresses

    _windows_interfaces(monkeypatch, lan_addresses, None)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {"offline": SimpleNamespace(isup=False)})
    link = SimpleNamespace(family=psutil.AF_LINK, address="02:00:00:00:00:01")
    interfaces = {
        "loopback": [_address("127.0.0.1"), link],
        "offline": [_address("10.2.3.4"), link],
        "Wi-Fi": [_address("192.168.10.4")],
        "bridge0": [_address("10.1.2.3")],
    }
    assert lan_addresses.ranked_ipv4_addresses("10.1.2.3", interfaces) == ["10.1.2.3", "192.168.10.4"]


@pytest.mark.parametrize("if_type,host_route", [(6, False), (53, False), (53, True), (None, False)])
def test_renamed_ethernet_bridge_or_unknown_route_keeps_priority(monkeypatch, if_type, host_route):
    from services import lan_addresses

    _windows_interfaces(monkeypatch, lan_addresses, if_type)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {})
    primary, wifi = "10.1.2.3", "192.168.10.4"
    interfaces = {"Wi-Fi": [_address(wifi)], "corpnet0": [_address(primary)]}
    if host_route:
        interfaces["corpnet0"][0].netmask = "255.255.255.255"
        interfaces["corpnet0"].append(SimpleNamespace(family=psutil.AF_LINK, address="02:00:00:00:00:01"))
    assert lan_addresses.ranked_ipv4_addresses(primary, interfaces) == [primary, wifi]
