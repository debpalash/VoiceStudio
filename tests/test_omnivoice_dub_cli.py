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

    def go(rows, prep=({"type": "ready", "duration": 2},), speech=({"type": "done"},)):
        spoken = []

        def post(api, path, body, files=None):
            go.asked.add(api)
            if files:
                return {"job_id": "j", "task_id": "prep"}
            if path.startswith("/dub/transcribe"):
                return {"segments": lines, "source_lang": "en"}
            if path == "/dub/translate":
                go.translate = body
                return {"translated": rows}
            go.speech = body
            spoken.extend(line["text"] for line in body["segments"])
            return {"task_id": "gen"}

        monkeypatch.setattr(dub, "_post", post)
        monkeypatch.setattr(dub, "_stream_task", lambda _api, task: iter(
            speech if task == "gen" else prep))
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


_ROWS = [{"id": "a", "text": "Hola."}, {"id": "b", "text": "Adios."}]


def test_the_translator_is_told_which_job_so_it_knows_the_source_language(run):
    run(_ROWS)
    assert run.translate["job_id"] == "j"


@pytest.mark.parametrize("speech, said", [
    ([{"type": "progress", "current": 0}, {"type": "error", "segment": 1, "error": "no memory"}], "at line 2: no memory"),
    ([{"type": "error", "reason": "disk full"}], "stopped: disk full"),
    ([{"type": "progress", "current": 1}], "did not confirm that the dub was finished"),
])
def test_a_dub_that_failed_is_not_reported_as_complete(run, capfd, speech, said):
    assert run(_ROWS, speech=speech)[0] == 1
    err = "".join(capfd.readouterr())
    assert said in err and "complete" not in err


def test_a_video_that_was_never_ready_is_not_transcribed(run):
    assert run(_ROWS, prep=[{"type": "extract_start"}]) == (1, [])


def test_the_printed_download_link_is_one_the_app_serves(run, monkeypatch, capfd):
    import re

    from api.routers import dub_export

    monkeypatch.setenv("OMNIVOICE_API", "http://me:secret@localhost:3900")
    run(_ROWS)
    link = re.search(r"http://localhost:\d+(/dub/download/\S+)", "".join(capfd.readouterr()))
    assert link, "a full address, so it can be opened as printed"
    job = link[1].removeprefix("/dub/download/")
    assert job == "j" and dub_export._job_dir_or_400(job)


@pytest.mark.parametrize("error, said", [
    (ConnectionRefusedError(61, "refused"), "not answering"),
    (RuntimeError("POST /dub/upload \u2192 413: too large"), "too large"),
])
def test_a_problem_is_said_in_one_line(dub, monkeypatch, tmp_path, capfd, error, said):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")

    def refuse(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(dub, "_post", refuse)
    assert dub.main([str(video), "--target", "es"]) == 1
    err = "".join(capfd.readouterr())
    assert said in err and "Traceback" not in err


@pytest.mark.parametrize("sent, said", [
    (b'{"error": "Install a translator."}', "Install a translator."),
    (b'{"detail": {"code": "x", "message": "Too long."}}', "Too long."),
    (b'{"detail": [{"loc": ["body"]}]}', '{"detail": [{"loc": ["body"]}]}'),
    (b"Bad gateway", "Bad gateway"),
])
def test_an_error_from_the_app_is_shown_as_its_sentence(dub, sent, said):
    assert dub._reason(sent) == said


def test_a_long_line_is_fitted_as_in_the_app(run):
    """Without a choice the backend stops the whole dub at the first line that is too long."""
    from schemas.requests import DubRequest

    run(_ROWS)
    screen = (ROOT / "electron/src/renderer/src/features/dub/dub-session.ts").read_text(encoding="utf-8")
    defaults = screen.split("const initial: DubSession = {")[1]
    request = DubRequest(**run.speech)
    assert f"timingStrategy: '{request.timing_strategy}'," in defaults
    assert request.timing_strategy == "strict_slot" and request.segment_ids == ["a", "b"]


@pytest.mark.parametrize("voice, code", [("mine", 0), ("gone", 1)])
def test_a_voice_that_does_not_exist_is_refused_before_the_upload(run, dub, monkeypatch, capfd, voice, code):
    monkeypatch.setattr(dub, "_get", lambda _api, path: [{"id": "mine"}] if path == "/profiles" else None)
    main = dub.main
    monkeypatch.setattr(dub, "main", lambda: main([*sys.argv[1:], "--voice", voice]))
    assert run(_ROWS)[0] == code
    err = "".join(capfd.readouterr())
    assert ("no voice with the ID gone" in err and "uploading" not in err) if code else "complete" in err


def test_a_mistyped_address_or_glossary_is_said_in_one_line(dub, tmp_path, capfd):
    video, glossary = tmp_path / "clip.mp4", tmp_path / "terms.json"
    video.write_bytes(b"video")
    glossary.write_text("[{", encoding="utf-8")
    for extra, said in ((["--api", "localhost:3900"], "http"), (["--glossary", str(glossary)], "not a JSON glossary")):
        assert dub.main([str(video), "--target", "es", *extra]) == 1
        err = "".join(capfd.readouterr())
        assert said in err and "Traceback" not in err
    assert "uploading" not in err
