"""The shared downloader: a bad network must not stop a pinned file."""
import errno
import hashlib
import io
from unittest.mock import patch

import pytest

from services import pinned_download as pd


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(pd, "_RETRY_PAUSE_S", 0)


def _ignore(_fraction):
    pass


class _FakeResponse(io.BytesIO):
    def __init__(self, payload: bytes):
        super().__init__(payload)
        self.headers = {"Content-Length": str(len(payload))}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download_rejects_checksum_mismatch(tmp_path):
    payload = b"not the pinned bytes"
    with patch("urllib.request.urlopen", return_value=_FakeResponse(payload)):
        with pytest.raises(RuntimeError, match="checksum"):
            pd.download("https://example.test/x.zip", str(tmp_path / "x.zip"),
                         hashlib.sha256(b"something else").hexdigest(),
                         len(payload), _ignore)


def test_download_rejects_size_mismatch(tmp_path):
    payload = b"abc"
    with patch("urllib.request.urlopen", return_value=_FakeResponse(payload)):
        with pytest.raises(RuntimeError, match="size"):
            pd.download("https://example.test/x.zip", str(tmp_path / "x.zip"),
                         hashlib.sha256(payload).hexdigest(), 9999, _ignore)


class _Servers:
    """Hosts with a behaviour each; answers Range requests like GitHub does."""

    def __init__(self, payload: bytes, **behaviour):
        self.payload, self.behaviour, self.calls = payload, behaviour, []

    def __call__(self, request, timeout=None):
        from urllib.error import URLError

        host = request.full_url.split("/")[2].split(".")[0]
        start = int((request.get_header("Range") or "bytes=0-")[6:-1])
        self.calls.append((host, start))
        step = self.behaviour[host]
        step = step.pop(0) if isinstance(step, list) else step
        if step == "blocked":
            raise URLError("connection refused")
        if step == "sign-in page":
            return _FakeResponse(b"<html>please sign in</html>")
        body = b"x" * len(self.payload) if step in ("other file", "other half") else self.payload
        if step == "other half":
            step = 4
        response = _FakeResponse(body[start:])
        response.status = 206 if start else 200
        if isinstance(step, int):  # drops after this many bytes
            response = _FakeResponse(body[start:start + step])
            response.status, response.headers = 206 if start else 200, {
                "Content-Length": str(len(body) - start)}
        return response


@pytest.mark.parametrize(("behaviour", "calls"), [
    # Blocked, or answered by a sign-in page: the mirror delivers at once.
    ({"github": "blocked", "proxy": "ok"}, [("github", 0), ("proxy", 0)]),
    ({"github": "sign-in page", "proxy": "ok"}, [("github", 0), ("proxy", 0)]),
    ({"github": "other file", "proxy": "ok"}, [("github", 0), ("proxy", 0)]),
    # Dropped half way: the next source goes on from there.
    ({"github": 4, "proxy": "ok"}, [("github", 0), ("proxy", 4)]),
    # The first half was not the pinned file: the mirror sends all of it at once.
    ({"github": "other half", "proxy": "ok"}, [("github", 0), ("proxy", 4), ("proxy", 0)]),
    # Only one source works, and it keeps dropping.
    ({"github": [4, 3, "ok"], "proxy": "blocked"},
     [("github", 0), ("proxy", 4), ("github", 4), ("proxy", 7), ("github", 7)]),
])
def test_download_gets_through_a_bad_network(tmp_path, monkeypatch, behaviour, calls):
    payload = b"0123456789"
    servers = _Servers(payload, **behaviour)
    monkeypatch.setattr("urllib.request.urlopen", servers)
    dest = tmp_path / "x.zip"
    pd.download("https://github.test/x.zip", str(dest), hashlib.sha256(payload).hexdigest(),
                 len(payload), _ignore, mirrors=("https://proxy.test/x.zip",))
    assert dest.read_bytes() == payload
    assert servers.calls == calls


def test_a_line_that_keeps_dropping_still_gets_the_file(tmp_path, monkeypatch):
    """Six connections were all a file got, however much each one brought."""
    monkeypatch.setattr(pd, "_WORTHWHILE_BYTES", 50)
    payload = bytes(range(250)) * 8
    servers = _Servers(payload, **{"github": 100})
    monkeypatch.setattr("urllib.request.urlopen", servers)
    dest = tmp_path / "x.zip"
    pd.download("https://github.com/a/x.zip", str(dest), hashlib.sha256(payload).hexdigest(), len(payload), _ignore)
    assert dest.read_bytes() == payload
    assert [start for _host, start in servers.calls] == list(range(0, 2000, 100))


def test_a_server_that_always_starts_over_does_not_count_as_progress(tmp_path, monkeypatch):
    monkeypatch.setattr(pd, "_WORTHWHILE_BYTES", 50)
    payload, calls = bytes(1000), []

    def urlopen(request, timeout=None):
        calls.append(request)
        response = _FakeResponse(payload[:100 + 100 * (len(calls) % 2)])
        response.status, response.headers = 200, {"Content-Length": str(len(payload))}
        return response

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(RuntimeError, match="size mismatch"):
        pd.download("https://example.test/x", str(tmp_path / "x"), hashlib.sha256(payload).hexdigest(),
                    len(payload), _ignore)
    assert len(calls) <= 6


def test_what_a_failed_download_fetched_is_there_for_the_next_try(tmp_path, monkeypatch):
    payload = bytes(range(250)) * 4
    sha = hashlib.sha256(payload).hexdigest()

    def attempt(behaviour):
        servers = _Servers(payload, example=behaviour)
        monkeypatch.setattr("urllib.request.urlopen", servers)
        with pd.unfinished_file(tmp_path, sha, len(payload), ".zip") as path:
            pd.download("https://example.test/x.zip", str(path), sha, len(payload), _ignore)
            assert path.read_bytes() == payload
        return servers.calls

    (tmp_path / ".unfinished-0000000000000000.zip").write_bytes(b"another version")
    with pytest.raises(OSError):
        attempt([400, "blocked", "blocked"])
    assert [p.stat().st_size for p in tmp_path.glob(".unfinished-*.zip")] == [400]
    assert attempt(["fine"]) == [("example", 400)]
    assert not list(tmp_path.glob(".unfinished-*.zip"))


class _Cancelled(Exception):
    pass


@pytest.mark.parametrize("ending", [OSError(errno.ENOSPC, "No space left on device"), _Cancelled()])
def test_nothing_is_kept_on_a_full_disk_or_after_cancel(tmp_path, ending):
    with pytest.raises(type(ending)):
        with pd.unfinished_file(tmp_path, "a" * 64, 9) as path:
            path.write_bytes(b"half")
            raise ending
    assert not path.exists()


def test_a_whole_file_that_could_not_be_used_is_not_kept(tmp_path):
    with pytest.raises(RuntimeError):
        with pd.unfinished_file(tmp_path, "a" * 64, 5) as path:
            path.write_bytes(b"whole")
            raise RuntimeError("the program in it does not run here")
    assert not path.exists()


def test_a_download_of_another_version_keeps_its_file_and_its_lock(tmp_path):
    with pd.unfinished_file(tmp_path, "a" * 64, 9) as first:
        first.write_bytes(b"half")
        with pd.unfinished_file(tmp_path, "b" * 64, 9):
            assert first.read_bytes() == b"half"
        with pd.unfinished_file(tmp_path, "a" * 64, 9) as again:
            assert again != first


def test_two_running_copies_never_share_an_unfinished_file(tmp_path):
    with pd.unfinished_file(tmp_path, "a" * 64, 9) as first, pd.unfinished_file(tmp_path, "a" * 64, 9) as second:
        assert first != second


def test_download_leaves_a_crawling_source_for_the_mirror(tmp_path, monkeypatch):
    payload = b"0123456789"
    servers = _Servers(payload, github="ok", proxy="ok")
    monkeypatch.setattr("urllib.request.urlopen", servers)
    monkeypatch.setattr(pd, "_CHUNK", 1)
    monkeypatch.setattr(pd, "_SLOW_WINDOW_S", 0.0)
    monkeypatch.setattr(pd, "_MIN_BYTES_PER_S", float("inf"))
    dest = tmp_path / "x.zip"
    pd.download("https://github.test/x.zip", str(dest), hashlib.sha256(payload).hexdigest(),
                 len(payload), _ignore, mirrors=("https://proxy.test/x.zip",))
    # The last source left is never dropped for being slow.
    assert servers.calls == [("github", 0), ("proxy", 1)]
    assert dest.read_bytes() == payload


def test_download_notices_a_trickle_before_a_whole_chunk_arrived(tmp_path, monkeypatch):
    payload = b"0123456789"

    class Trickle(_FakeResponse):
        def read(self, size=-1):
            raise AssertionError("waits for a whole chunk, however long that takes")

        def read1(self, size=-1):
            return super().read1(1)

    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: Trickle(payload))
    dest = tmp_path / "x.zip"
    pd.download("https://github.test/x.zip", str(dest), hashlib.sha256(payload).hexdigest(),
                 len(payload), _ignore)
    assert dest.read_bytes() == payload


def test_download_gives_up_with_the_reason_when_nothing_answers(tmp_path, monkeypatch):
    servers = _Servers(b"0123456789", github="blocked", proxy="blocked")
    monkeypatch.setattr("urllib.request.urlopen", servers)
    with pytest.raises(OSError, match="refused"):
        pd.download("https://github.test/x.zip", str(tmp_path / "x.zip"), "0" * 64, 10,
                     _ignore, mirrors=("https://proxy.test/x.zip",))
    assert len(servers.calls) == 2 * pd._DOWNLOAD_ROUNDS


def test_download_refuses_plain_http(tmp_path):
    with pytest.raises(ValueError, match="https"):
        pd.download("http://example.test/x.zip", str(tmp_path / "x.zip"), "0" * 64, 1, _ignore)


def test_download_stops_a_source_that_sends_more_than_the_pinned_size(tmp_path, monkeypatch):
    class Endless(_FakeResponse):
        headers: dict = {}
        sent = 0

        def read1(self, size=-1):
            Endless.sent += 1
            return b"x" * 8

    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: Endless(b""))
    dest = tmp_path / "x.zip"
    with pytest.raises(RuntimeError, match="size mismatch"):
        pd.download("https://github.test/x.zip", str(dest), "0" * 64, 20, _ignore)
    assert Endless.sent == 3
    assert dest.stat().st_size <= 20


def test_a_full_disk_stops_at_once_instead_of_trying_every_source(tmp_path, monkeypatch):
    calls = []

    def full(request, timeout=None):
        calls.append(request.full_url)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("urllib.request.urlopen", full)
    with pytest.raises(OSError, match="No space left"):
        pd.download("https://github.test/x.zip", str(tmp_path / "x.zip"), "0" * 64, 10, _ignore,
                    mirrors=("https://proxy.test/x.zip",))
    assert len(calls) == 1


def test_only_github_files_get_the_github_proxy():
    assert pd.github_mirrors("https://github.com/a/b") == ("https://gh-proxy.com/https://github.com/a/b",)
    assert pd.github_mirrors("https://pypi.org/a") == ()


def test_a_refused_local_file_is_not_hidden_by_a_later_network_error(tmp_path, monkeypatch, caplog):
    from urllib.error import URLError

    dest, asked = tmp_path / "x.zip", []

    def urlopen(request, timeout=None):
        asked.append(request.full_url)
        if "proxy" in request.full_url:
            return _FakeResponse(b"wrong size")
        if len(asked) > 1:
            raise URLError("blocked")
        raise PermissionError(errno.EACCES, "denied", "/Users/someone/x.zip")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(PermissionError):
        pd.download("https://github.test/x.zip", str(dest), "0" * 64, 11, _ignore,
                    mirrors=("https://proxy.test/x.zip",))
    assert len(asked) > 2
    assert "someone" not in caplog.text


@pytest.mark.parametrize("broken", ["no space left on device", "bad length"])
def test_a_server_that_answers_nonsense_does_not_stop_the_mirror(tmp_path, monkeypatch, broken):
    from urllib.error import HTTPError

    payload = b"0123456789"

    def urlopen(request, timeout=None):
        if "proxy" in request.full_url:
            return _FakeResponse(payload)
        if broken == "bad length":
            response = _FakeResponse(payload)
            response.headers = {"Content-Length": "ten"}
            return response
        raise HTTPError(request.full_url, 507, broken, {}, None)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    dest = tmp_path / "x.zip"
    pd.download("https://github.test/x.zip", str(dest), hashlib.sha256(payload).hexdigest(), 10, _ignore,
                mirrors=("https://proxy.test/x.zip",))
    assert dest.read_bytes() == payload


def test_a_finished_file_a_scanner_holds_is_checked_again(tmp_path, monkeypatch):
    payload = b"0123456789"
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: _FakeResponse(payload))
    real, held = hashlib.file_digest, []

    def digest(file, name):
        if not held:
            held.append(True)
            raise PermissionError(errno.EACCES, "in use")
        return real(file, name)

    monkeypatch.setattr(pd.hashlib, "file_digest", digest)
    dest = tmp_path / "x.zip"
    pd.download("https://github.test/x.zip", str(dest), hashlib.sha256(payload).hexdigest(), 10, _ignore)
    assert dest.read_bytes() == payload
