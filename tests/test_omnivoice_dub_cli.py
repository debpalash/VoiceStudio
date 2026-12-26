"""`omnivoice-dub --api` must honour the URL scheme instead of always using plain http.

The CLI drives the whole dubbing job over HTTP: the multipart video upload, the
transcript, the translation request and the progress stream. Pointing it at an
``https://`` backend used to open a plain ``HTTPConnection`` to port 80, which
silently sends all of that in cleartext (and cannot reach a TLS-only server).
"""
from __future__ import annotations

import http.client
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def dub():
    """Resolve the module at run time.

    A module-level import goes stale when another test replaces the entry in
    ``sys.modules``. ``importlib.import_module`` resolves the fully qualified
    name on every call, so each test sees the current module rather than a
    cached package attribute.
    """
    return importlib.import_module("omnivoice.cli.dub")


class _FakeConnection:
    """Records construction and refuses to open a socket."""

    scheme = "http"
    built: list["_FakeConnection"] = []

    def __init__(self, host, port=None, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        _FakeConnection.built.append(self)

    def request(self, *args, **kwargs):  # pragma: no cover - never reached
        raise RuntimeError("connection opened")


class _FakeHTTPSConnection(_FakeConnection):
    scheme = "https"


@pytest.fixture(autouse=True)
def _no_real_sockets(monkeypatch):
    _FakeConnection.built = []
    monkeypatch.setattr(http.client, "HTTPConnection", _FakeConnection)
    monkeypatch.setattr(http.client, "HTTPSConnection", _FakeHTTPSConnection)


def test_an_https_api_opens_a_tls_connection(dub):
    with pytest.raises(RuntimeError, match="connection opened"):
        dub._post("https://studio.example", "/tasks/1/confirm", {"ok": True})

    assert len(_FakeConnection.built) == 1
    conn = _FakeConnection.built[0]
    assert isinstance(conn, _FakeHTTPSConnection)
    assert conn.host == "studio.example"
    assert conn.port == 443  # the scheme's default, not 80


def test_an_https_api_with_an_explicit_port_keeps_it(dub):
    with pytest.raises(RuntimeError, match="connection opened"):
        dub._get("https://studio.example:8443", "/tasks/stream/1")

    conn = _FakeConnection.built[0]
    assert isinstance(conn, _FakeHTTPSConnection)
    assert conn.port == 8443


def test_a_plain_http_api_still_uses_http_and_its_port(dub):
    # A LAN or Tailscale backend over http:// is a documented deployment and
    # must keep working exactly as before.
    with pytest.raises(RuntimeError, match="connection opened"):
        dub._get("http://10.0.0.5:3900", "/tasks/1")

    conn = _FakeConnection.built[0]
    assert not isinstance(conn, _FakeHTTPSConnection)
    assert (conn.host, conn.port) == ("10.0.0.5", 3900)


def test_the_default_api_stays_loopback_http(dub):
    with pytest.raises(RuntimeError, match="connection opened"):
        dub._get("http://localhost:8000", "/tasks/1")

    conn = _FakeConnection.built[0]
    assert not isinstance(conn, _FakeHTTPSConnection)
    assert (conn.host, conn.port) == ("localhost", 8000)


def test_a_non_http_api_scheme_is_refused(dub):
    with pytest.raises(ValueError, match="http"):
        dub._get("ftp://studio.example", "/tasks/1")

    assert _FakeConnection.built == []


@pytest.fixture
def run(dub, monkeypatch, tmp_path):
    """The whole command against a fake backend; returns its exit code and what was spoken."""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    lines = [{"id": "a", "start": 0, "end": 1, "text": "Hello."},
             {"id": "b", "start": 1, "end": 2, "text": "Goodbye."}]

    def go(rows):
        spoken = []

        def post(api, path, body, files=None):
            go.asked.add(api)
            if files:
                return {"job_id": "j", "task_id": "prep"}
            if path.startswith("/dub/transcribe"):
                return {"segments": lines, "source_lang": "en"}
            if path == "/dub/translate":
                return {"translated": rows}
            spoken.extend(line["text"] for line in body["segments"])
            return {"task_id": "gen"}

        monkeypatch.setattr(dub, "_post", post)
        monkeypatch.setattr(dub, "_stream_task", lambda _api, task: iter(
            [{"type": "done"}] if task == "gen" else [{"type": "ready", "duration": 2}]))
        monkeypatch.setattr(sys, "argv", ["omnivoice-dub", str(video), "--target", "es"])
        return dub.main(), spoken

    go.asked = set()
    return go


def test_the_default_api_is_where_the_app_listens(run, monkeypatch):
    from services.network_endpoints import backend_port

    monkeypatch.delenv("OMNIVOICE_API", raising=False)
    monkeypatch.delenv("OMNIVOICE_PORT", raising=False)
    run([])
    assert run.asked == {f"http://localhost:{backend_port()}"}


def test_translated_lines_are_spoken(run):
    assert run([{"id": "a", "text": "Hola."}, {"id": "b", "text": "Adi\u00f3s."}]) == (0, ["Hola.", "Adi\u00f3s."])


@pytest.mark.parametrize("rows, reason", [
    ([{"id": "a", "text": "Hola."}, {"id": "b", "text": "Goodbye.", "error": "no memory"}], "no memory"),
    ([{"id": "a", "text": "Hola."}, {"id": "b", "text": "Goodbye.", "error": ""}], "no translation returned"),
    ([{"id": "a", "text": "Hola."}], "no translation returned"),
    ([{"id": "a", "text": "Hola."}, {"id": "b", "text": " "}], "no translation returned"),
    ([{"id": "a", "text": "Hola."}, {"id": "b"}], "no translation returned"),
])
def test_a_line_that_was_not_translated_is_not_spoken(run, capfd, rows, reason):
    assert run(rows) == (1, [])
    assert f"line 2: {reason}" in "".join(capfd.readouterr())


def test_every_failed_line_is_named(dub, monkeypatch, tmp_path, capfd):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    lines = [{"id": str(n), "start": n, "end": n + 1, "text": "Hello."} for n in range(8)]
    monkeypatch.setattr(dub, "_stream_task", lambda *_: iter([{"type": "ready", "duration": 8}]))
    monkeypatch.setattr(dub, "_post", lambda _api, path, _body, files=None: (
        {"job_id": "j", "task_id": "prep"} if files else {"segments": lines} if "transcribe" in path else {"translated": []}))
    monkeypatch.setattr(sys, "argv", ["omnivoice-dub", str(video), "--target", "es"])
    assert dub.main() == 1
    err = "".join(capfd.readouterr())
    assert "line 5: no translation returned" in err and "also line 6, 7, 8" in err
