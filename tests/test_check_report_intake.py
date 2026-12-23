"""A host that swallows failure reports must not pass as a report intake."""
import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_report_intake", Path(__file__).parents[1] / "scripts" / "check_report_intake.py"
)
intake = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(intake)


@pytest.mark.parametrize("status,content_type,body,code", [
    (400, "application/json", b'{"error":"bad_request"}', 0),
    (401, "application/problem+json", b"{}", 0),
    (405, "text/plain; charset=utf-8", b"method not allowed", 1),
    (200, "text/html; charset=utf-8", b"<title>Sign in</title>", 1),
    (400, "text/html", b"<h1>Bad Request</h1>", 1),
    (400, "application/json", b"not json", 1),
])
def test_only_a_json_refusal_counts_as_an_intake(status, content_type, body, code):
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
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert intake.main([f"http://127.0.0.1:{server.server_port}"]) == code
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [("/api/public/v1/app-events", b"{}", None)]


def test_an_unreachable_or_malformed_host_fails():
    assert intake.main(["app.example.com"]) == 1
    server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = server.server_port
    server.server_close()
    assert intake.main([f"http://127.0.0.1:{port}"]) == 1
