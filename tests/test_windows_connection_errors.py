"""Windows words a failed connection differently, and in the user's language.

Every automatic change of server asks ``is_hf_connectivity_error`` first, so on
Windows a refused connection ended the download instead of trying the next one.
"""
import pytest


@pytest.mark.parametrize("reason", [
    "Got: ConnectError: [WinError 10061] No connection could be made because the target machine actively refused it",
    "[WinError 10061] \u7531\u4e8e\u76ee\u6807\u8ba1\u7b97\u673a",
    "[WinError 10060] A connection attempt failed because the connected party did not properly respond",
    "[WinError 10054] An existing connection was forcibly closed by the remote host",
    "An error happened while trying to locate the files on the Hub, and we cannot find the appropriate snapshot folder",
    "[Errno 101] Network is unreachable",
    "[Errno 65] No route to host",
])
def test_it_counts_as_a_network_failure(reason):
    from core.failure import is_hf_connectivity_error

    assert is_hf_connectivity_error(reason)


@pytest.mark.parametrize("reason", [
    "[WinError 5] Access is denied", "[WinError 32] The process cannot access the file",
    "[WinError 112] There is not enough space on the disk", "[WinError 10013] forbidden by its access permissions",
    "401 Client Error: Unauthorized",
])
def test_other_windows_errors_do_not(reason):
    from core.failure import is_hf_connectivity_error

    assert not is_hf_connectivity_error(reason)
