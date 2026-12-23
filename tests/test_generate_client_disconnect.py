"""A plain (not streamed) /generate stops rendering when its client leaves."""
import os

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import asyncio
import importlib
import threading
import time
from urllib.parse import urlencode

import pytest
import torch

from core.client_disconnect import ClientGone, run_while_connected


class _Request:
    """Only the part of a Starlette request the helper uses."""

    headers = {}

    def __init__(self):
        self.messages = asyncio.Queue()

    async def receive(self):
        return await self.messages.get()


def test_finished_work_is_returned_and_the_watcher_is_gone():
    async def scenario():
        async def work():
            await asyncio.sleep(0.01)
            return "audio"

        assert await run_while_connected(_Request(), work()) == "audio"
        assert await run_while_connected(None, work()) == "audio"
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(scenario())


def test_a_disconnect_cancels_the_work():
    async def scenario():
        request, cancelled = _Request(), []

        async def work():
            request.messages.put_nowait({"type": "http.disconnect"})
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise

        with pytest.raises(ClientGone):
            await asyncio.wait_for(run_while_connected(request, work()), 5)
        assert cancelled == [True]

    asyncio.run(scenario())


def test_a_failure_in_the_work_is_not_hidden():
    async def scenario():
        async def work():
            raise ValueError("engine said no")

        with pytest.raises(ValueError, match="engine said no"):
            await run_while_connected(_Request(), work())

    asyncio.run(scenario())


def test_a_broken_connection_reader_does_not_stop_the_work():
    async def scenario():
        class Broken:
            headers = {}

            async def receive(self):
                raise RuntimeError("cannot read")

        async def work():
            await asyncio.sleep(0.05)
            return "audio"

        assert await run_while_connected(Broken(), work()) == "audio"

    asyncio.run(scenario())


def test_cancelling_the_request_itself_stays_a_cancellation():
    async def scenario():
        stopped = []

        async def work():
            try:
                await asyncio.sleep(30)
            finally:
                stopped.append(True)

        outer = asyncio.ensure_future(run_while_connected(_Request(), work()))
        await asyncio.sleep(0.02)
        outer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await outer
        assert stopped == [True]

    asyncio.run(scenario())


@pytest.fixture()
def slow_engine(monkeypatch):
    tts = importlib.import_module("services.tts_backend")
    from services.inference_cancellation import raise_if_cancelled

    class SlowEngine(tts.TTSBackend):
        id = "slow-engine"
        display_name = "Slow Engine (test)"
        gpu_compat = ("cpu",)
        sample_rate = 24000
        supported_languages = ["multi"]
        started = threading.Event()
        ended = threading.Event()
        steps = 0
        total = 250

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kw):
            cls = type(self)
            cls.started.set()
            try:
                for _ in range(cls.total):
                    time.sleep(0.02)
                    raise_if_cancelled()
                    cls.steps += 1
                return torch.zeros(1, 24000)
            finally:
                cls.ended.set()

    monkeypatch.setitem(tts._REGISTRY, SlowEngine.id, SlowEngine)
    return SlowEngine


def _post_generate(engine, *, leave, agent="python-requests/2"):
    """POST /generate through the whole app; optionally leave mid-render."""
    from main import app

    body = urlencode({"text": "A line nobody waits for", "engine": engine.id}).encode()
    sent = []

    async def scenario():
        delivered = False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            while not (leave and engine.started.is_set()):
                await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        await asyncio.wait_for(app({
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/generate", "raw_path": b"/generate", "query_string": b"",
            "root_path": "", "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 3900),
            "headers": [(b"host", b"127.0.0.1:3900"),
                        (b"user-agent", agent.encode()),
                        (b"content-type", b"application/x-www-form-urlencoded"),
                        (b"content-length", str(len(body)).encode())],
        }, receive, send), 30)

    asyncio.run(scenario())
    return sent


@pytest.fixture()
def saved_takes(monkeypatch):
    import api.routers.generation as generation

    saved, real = [], generation._finalize_generation

    async def record(*args, **kwargs):
        saved.append(True)
        return await real(*args, **kwargs)

    monkeypatch.setattr(generation, "_finalize_generation", record)
    return saved


def test_generate_stops_when_its_client_leaves(slow_engine, saved_takes):
    sent = _post_generate(slow_engine, leave=True)

    assert slow_engine.ended.wait(10)
    assert slow_engine.steps < slow_engine.total / 2
    assert saved_takes == []
    assert sent == []


def test_generate_is_unchanged_for_a_client_that_stays(slow_engine, saved_takes):
    slow_engine.total = 3
    sent = _post_generate(slow_engine, leave=False)

    assert sent[0]["status"] == 200
    assert sum(len(m.get("body", b"")) for m in sent[1:]) > 44
    assert saved_takes == [True]


@pytest.mark.parametrize("agent", [
    "VoiceStudio/120 CFNetwork/3896.300.71 Darwin/27.3.0", "okhttp/5.1.0",
])
def test_a_phone_that_loses_its_connection_still_finds_the_take(slow_engine, saved_takes, agent):
    slow_engine.total = 10
    _post_generate(slow_engine, leave=True, agent=agent)

    assert slow_engine.steps == slow_engine.total
    assert saved_takes == [True]
