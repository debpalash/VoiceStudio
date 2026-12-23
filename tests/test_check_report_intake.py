"""A host that swallows failure reports must not pass as a report intake."""
import importlib.util
import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_report_intake", Path(__file__).parents[1] / "scripts" / "check_report_intake.py"
)
intake = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(intake)


KEY = "smk_" + "a" * 39


@contextmanager
def _server(status, content_type, body):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            sent = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, sent, self.headers.get("X-Supermetry-Key")))
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("status,content_type,body,code", [
    (400, "application/json", b'{"error":"bad_request"}', 0),
    (401, "application/problem+json", b"{}", 0),
    (405, "text/plain; charset=utf-8", b"method not allowed", 1),
    (200, "text/html; charset=utf-8", b"<title>Sign in</title>", 1),
    (400, "text/html", b"<h1>Bad Request</h1>", 1),
    (400, "application/json", b"not json", 1),
])
def test_only_a_json_refusal_counts_as_an_intake(status, content_type, body, code):
    with _server(status, content_type, body) as (host, seen):
        assert intake.main([host]) == code
    assert seen == [("/api/public/v1/app-events", b"{}", None)]


@pytest.mark.parametrize("status,code", [(202, 0), (401, 1), (400, 1), (405, 1)])
def test_a_packaged_key_must_still_be_accepted(status, code, tmp_path, capsys):
    config = tmp_path / "supermetry-app.generated.json"
    with _server(status, "application/json", b"{}") as (host, seen):
        config.write_text(json.dumps({"app_id": "abcdef123456", "ingest_key": KEY, "host": host}), encoding="utf-8")
        assert intake.main(["--config", str(config)]) == code
    ((_, sent, key),) = seen
    assert key == KEY
    # Dated 1970, so a working intake drops it instead of recording a failure.
    assert [event["ts"] for event in json.loads(sent)["events"]] == [1]
    assert KEY not in "".join(capsys.readouterr())


def test_a_build_without_credentials_fails(tmp_path):
    config = tmp_path / "supermetry-app.generated.json"
    config.write_text('{"diagnostics":{"sessionPings":false}}', encoding="utf-8")
    assert intake.main(["--config", str(config)]) == 1


def test_an_unreachable_or_malformed_host_fails():
    assert intake.main(["app.example.com"]) == 1
    server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = server.server_port
    server.server_close()
    assert intake.main([f"http://127.0.0.1:{port}"]) == 1
