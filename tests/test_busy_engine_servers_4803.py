"""CosyVoice GGUF and audio.cpp servers are supervised like the GGUF resident.

#4803 class: both engines block on one HTTP request per chunk. The job reported
no progress while the server computed, was abandoned as too heavy, and the
server kept the device. A busy server now counts as progress, an idle or dead
one still ends on time, and a cancelled job kills it.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import time

import pytest

MODEL_ID = "fake-model"

# A loopback engine server: "busy" computes for N seconds before answering,
# "idle" never answers, "dead" exits in the middle of the request.
SERVER = r"""
import base64, io, json, os, sys, time, wave
from http.server import BaseHTTPRequestHandler, HTTPServer

mode, seconds = sys.argv[1], float(sys.argv[2])
buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(48))
WAV = buf.getvalue()

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        self.send(json.dumps({"data": [{"id": "fake-model"}]}).encode())
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if mode == "dead":
            os._exit(1)
        if mode == "idle":
            time.sleep(30)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            pass
        if self.headers["Authorization"]:
            self.send(WAV)
        else:
            self.send(json.dumps({"audio": base64.b64encode(WAV).decode()}).encode())

s = HTTPServer(("127.0.0.1", 0), H)
print(s.server_port, flush=True)
s.serve_forever()
"""


@pytest.fixture
def spawn():
    started = []

    def start(mode, seconds=0.0):
        proc = subprocess.Popen(
            [sys.executable, "-c", SERVER, mode, str(seconds)], stdout=subprocess.PIPE, text=True,
        )
        started.append(proc)
        return proc, int(proc.stdout.readline())

    yield start
    for proc in started:
        proc.kill()
        proc.wait()
        proc.stdout.close()


@pytest.fixture(autouse=True)
def quick_clocks(monkeypatch):
    from services import inference_cancellation as ic
    from services import model_manager as mm

    monkeypatch.setattr(ic, "_CPU_SAMPLE_S", 0.5)
    monkeypatch.setattr(ic, "_CANCEL_POLL_S", 0.05)
    monkeypatch.setattr(mm, "GENERATE_PROGRESS_GRACE_S", 3.0)


def _cosyvoice(spawn, monkeypatch, tmp_path, mode, seconds):
    import engines.cosyvoice_gguf as module

    proc, port = spawn(mode, seconds)
    reference = tmp_path / "reference.wav"
    reference.write_bytes(b"reference")
    monkeypatch.setattr(module, "cached_prompt", lambda *_: tmp_path / "p.gguf")
    monkeypatch.setattr(module, "prompt_cache_key", lambda *_: "key")
    monkeypatch.setattr(module, "_SPEAK_TIMEOUT_S", 2.0, raising=False)
    backend = module.CosyVoiceGGUFBackend()
    server = backend._server
    server.process, server.port, server.api_key, server.model_id = proc, port, "k", MODEL_ID
    monkeypatch.setattr(server, "ensure", lambda *_: None)

    def render():
        return backend.generate("hello", ref_audio=str(reference), ref_text="hi", language="en")

    return render, proc


def _audiocpp(spawn, monkeypatch, tmp_path, mode, seconds):
    import engines.audiocpp as module
    from engines.audiocpp import bootstrap
    from services import model_manager as mm

    proc, port = spawn(mode, seconds)
    monkeypatch.setattr(mm, "generate_timeout_s", lambda *a, **k: 2.0)
    monkeypatch.setattr(module, "_GENERATE_TIMEOUT_MARGIN_S", 0.0)
    backend = module.AudioCPPBackend()
    selection = bootstrap.select_device(bootstrap.parse_device_list('Vulkan:0 "GPU" [GPU]'))

    def loaded():
        backend._proc, backend._port, backend._server_model_id = proc, port, MODEL_ID
        backend._selection = selection

    monkeypatch.setattr(backend, "_ensure_loaded", loaded)
    return (lambda: backend.generate("hello")), proc


ENGINES = [_cosyvoice, _audiocpp]


@pytest.fixture
def pool():
    from concurrent.futures import ThreadPoolExecutor

    executor = ThreadPoolExecutor(max_workers=1)
    yield executor
    executor.shutdown(wait=True)


def _run(pool, render, timeout):
    from services import model_manager as mm

    return asyncio.run(mm.run_on_gpu_pool_guarded(
        render, timeout=timeout, what="TTS generate", executor=pool))


@pytest.mark.parametrize("engine", ENGINES)
def test_a_busy_server_outlasts_the_job_and_request_budgets(
    engine, spawn, monkeypatch, tmp_path, pool,
):
    render, proc = engine(spawn, monkeypatch, tmp_path, "busy", 9)
    assert _run(pool, render, timeout=2).shape[0] == 1
    assert proc.poll() is None  # still loaded for the next chunk


@pytest.mark.parametrize("engine", ENGINES)
def test_an_idle_server_still_ends_on_time_and_is_killed(
    engine, spawn, monkeypatch, tmp_path, pool,
):
    from services import model_manager as mm

    render, proc = engine(spawn, monkeypatch, tmp_path, "idle", 0)
    # The guard must be what ends it, not the request's own socket timeout.
    started = time.monotonic()
    with pytest.raises((mm.GpuJobTimeoutError, RuntimeError)):
        _run(pool, render, timeout=2)
    assert time.monotonic() - started < 20
    proc.wait(timeout=10)


@pytest.mark.parametrize("engine", ENGINES)
def test_a_dead_server_ends_at_once(engine, spawn, monkeypatch, tmp_path, pool):
    render, proc = engine(spawn, monkeypatch, tmp_path, "dead", 0)
    started = time.monotonic()
    with pytest.raises(Exception) as raised:
        _run(pool, render, timeout=60)
    assert "cancelled" not in str(raised.value)
    assert time.monotonic() - started < 10


@pytest.mark.parametrize("engine", ENGINES)
def test_cancelling_the_job_stops_the_server(engine, spawn, monkeypatch, tmp_path, pool):
    """A client disconnect or app shutdown cancels the awaiting task."""
    from services import model_manager as mm

    render, proc = engine(spawn, monkeypatch, tmp_path, "idle", 0)

    async def scenario():
        task = asyncio.ensure_future(mm.run_on_gpu_pool_guarded(
            render, timeout=60, what="TTS generate", executor=pool))
        await asyncio.sleep(1.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    proc.wait(timeout=10)
    pool.submit(lambda: None).result(timeout=10)  # the worker came free
