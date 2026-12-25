"""A failed Hugging Face download names its real cause, not only "check your connection"."""
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from core.failure import hub_failure_cause


def _wrapped(cause: BaseException) -> BaseException:
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        raise LocalEntryNotFoundError("An error happened while trying to locate the file on the Hub") from cause
    except LocalEntryNotFoundError as exc:
        return exc


def _chained(outer: BaseException, inner: BaseException) -> BaseException:
    outer.__cause__ = inner
    return outer


@pytest.fixture
def refusing_hub():
    """A server that answers every request the way a filtering proxy does."""

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_HEAD

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_the_real_library_error_for_a_refused_file_names_http_403(monkeypatch, refusing_hub, tmp_path):
    from huggingface_hub import constants, hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", False)  # CI is offline; this server is local
    with pytest.raises(LocalEntryNotFoundError) as caught:
        hf_hub_download("Example/Weights", "config.yaml", endpoint=refusing_hub,
                        local_dir=str(tmp_path), token=False)
    assert "403" not in str(caught.value)  # what people saw before
    assert "HTTP 403" in hub_failure_cause(caught.value)


@pytest.mark.parametrize("cause,expected", [
    (_chained(httpx.ConnectError("x"), ssl.SSLCertVerificationError("certificate verify failed")), "secure connection"),
    (_chained(httpx.ConnectError("x"), socket.gaierror(11001, "getaddrinfo failed")), "could not be looked up"),
    (_chained(httpx.ConnectError("x"), ConnectionRefusedError()), "connection was refused"),
    (httpx.ConnectTimeout("x"), "did not answer in time"),
    (httpx.ProxyError("x"), "your proxy"),
    (httpx.ReadError("x"), "ReadError"),
])
def test_network_causes_are_named(cause, expected):
    assert expected in hub_failure_cause(_wrapped(cause))


@pytest.mark.parametrize("status,expected", [
    (407, "sign-in"), (429, "too many requests"), (503, "try again later"),
])
def test_http_causes_say_what_to_do(status, expected):
    request = httpx.Request("HEAD", "https://example.test/file?X-Amz-Signature=secret")
    error = httpx.HTTPStatusError("secret", request=request, response=httpx.Response(status, request=request))
    message = hub_failure_cause(_wrapped(error))
    assert f"HTTP {status}" in message and expected in message
    assert "secret" not in message


def test_nothing_is_added_when_the_error_already_speaks_for_itself():
    assert hub_failure_cause(RuntimeError("Connection reset by peer")) == ""
    from huggingface_hub.errors import LocalEntryNotFoundError

    assert hub_failure_cause(LocalEntryNotFoundError("offline")) == ""


def test_a_model_install_shows_the_cause(monkeypatch, tmp_path):
    import asyncio
    import importlib

    import huggingface_hub
    from huggingface_hub import constants

    download = importlib.import_module("api.routers.setup.download")
    from services import endpoint_race
    from utils import hf_progress

    def refuse(**kwargs):
        raise _wrapped(httpx.ProxyError("x"))

    # Never the real cache or network: whichever path the install takes fails here.
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setattr(download, "_segmented_enabled", lambda: False)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", refuse)
    monkeypatch.setattr(download, "_is_retryable_download_error", lambda exc: False)
    monkeypatch.setattr(endpoint_race, "reselect_after_failure", lambda *a: False)
    # Another test may have failed an install of this model a moment ago.
    monkeypatch.setattr(download, "_install_cooldowns", {})
    events: list[dict] = []
    listener = hf_progress.register_listener(events.append)
    repo_id = download.KNOWN_MODELS[0]["repo_id"]

    async def run():
        await download.install_model(download.InstallModelRequest(repo_id=repo_id))
        pending = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), 30)

    try:
        asyncio.run(run())
    finally:
        hf_progress.unregister_listener(listener)
    errors = [event["error"] for event in events if event.get("phase") == "install_error"]
    assert errors and "Cause: your proxy" in errors[0]
