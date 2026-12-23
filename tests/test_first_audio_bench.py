"""The first-audio benchmark must measure waits the way a listener hears them."""

import base64
import importlib.util
import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import pytest

_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts/bench/first_audio.py"
_SPEC = importlib.util.spec_from_file_location("first_audio_bench", _PATH)
bench = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench)


def test_waits_of_a_slow_computer():
    # A real render: 39.5, 68.5 and 115.7 s of work for 11.8, 22.1 and 34 s of speech.
    result = bench.playback([(39.5, 11.8), (108.0, 22.1), (223.7, 34.0)])
    assert result["first_audio"] == 39.5
    assert result["longest_pause"] == pytest.approx(93.6)
    assert result["pauses"] == pytest.approx(56.7 + 93.6)
    # Started here, the player never runs dry.
    assert result["start_for_no_pauses"] == pytest.approx(223.7 - 11.8 - 22.1)


def test_a_fast_computer_never_waits():
    result = bench.playback([(1.0, 10.0), (3.0, 20.0), (8.0, 20.0)])
    assert result["pauses"] == 0 and result["start_for_no_pauses"] == 1.0


def test_a_stream_without_audio_is_an_error():
    with pytest.raises(ValueError):
        bench.playback([])


@pytest.mark.parametrize("lines,message", [
    ([{"type": "error", "detail": "engine missing"}], "engine missing"),
    ([{"type": "start", "sample_rate": 24000, "channels": 1}], "without a completion"),
])
def test_a_failed_run_is_never_reported_as_a_time(lines, message):
    with pytest.raises(RuntimeError, match=message):
        bench.read_stream([json.dumps(line).encode() for line in lines], 0.0)


def test_one_run_against_a_backend(monkeypatch):
    seen = {}

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"], seen["key"] = self.path, self.headers.get("Authorization")
            seen["form"] = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            pcm = base64.b64encode(bytes(2 * 2 * 24000)).decode()
            events = [{"type": "start", "sample_rate": 24000, "channels": 2},
                      {"type": "chunk", "seq": 0, "pcm": pcm}, {"type": "chunk", "seq": 1, "pcm": pcm},
                      {"type": "done", "id": "x"}]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"".join(json.dumps(event).encode() + b"\n" for event in events))

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Backend)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    monkeypatch.setenv("VOICESTUDIO_BENCH_KEY", "secret")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    try:
        result = bench.run_once(f"http://127.0.0.1:{server.server_port}", {"text": "Hi there", "stream": "true"})
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert seen["path"] == "/generate" and seen["key"] == "Bearer secret"
    assert seen["form"] == {"text": ["Hi there"], "stream": ["true"]}
    assert result["audio"] == pytest.approx(2.0)


def test_a_refusal_shows_the_reason_of_the_backend():
    class Refusal(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"detail": "accept the licence first"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Refusal)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with pytest.raises(SystemExit, match="403.*accept the licence first"):
            bench.run_once(f"http://127.0.0.1:{server.server_port}", {"text": "Hi"})
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
