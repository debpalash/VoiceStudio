"""The MLX broker thread leases the engine for every render (PR 4725).

An abandoned guarded job stops waiting (and drops its caller lease) while the
render goes on under ``_model_lock``. The broker thread itself must keep the
engine in use, so an eviction or runner switch defers ``unload()`` until the
render is over instead of blocking on ``_model_lock`` under the cache lock.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend
from services import tts_backend
from services.inference_cancellation import InferenceCancellation


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


@pytest.fixture
def be(monkeypatch):
    monkeypatch.setattr(tts_backend, "_ENGINE_IN_USE", {})
    monkeypatch.setattr(tts_backend, "_RETIRED_ENGINES", {})
    monkeypatch.setattr(tts_backend, "_ENGINE_LAST_USED", {})
    b = OmniVoiceMLXBackend()
    b.gate, b.rendering, b.events = threading.Event(), threading.Event(), []
    b._ensure_loaded = lambda: object()
    b._tokens_for = lambda ref: (None, "words")
    b._make_item = lambda text, kw: SimpleNamespace(
        text=text, group_key=None, ref=None, seed=None, bundle_seed=None)

    def run_group(model, group):
        b.events.append(("render", bool(tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend))))
        b.rendering.set()
        b.gate.wait(10)
        b.events.append(("render-done", None))
        return [f"wav:{it.text}" for it in group]

    def unload():
        b.events.append(("unload", b._model_lock.acquire(blocking=False)))
        b._model_lock.release()

    b._run_group = run_group
    b.unload = unload
    yield b
    b.gate.set()
    b.shutdown_broker()


def test_engine_stays_leased_after_the_caller_abandons_its_wait(be):
    scope = InferenceCancellation()
    box: dict = {}

    def caller():
        try:
            with scope.activate():
                box["v"] = be.generate("late")
        except BaseException as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=caller, daemon=True)
    t.start()
    assert be.rendering.wait(5)
    scope.cancel()  # the pool timed the job out; its wait returns early
    t.join(3)
    assert isinstance(box.get("e"), TimeoutError)
    # The render still runs: the engine must stay in use.
    assert tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend), "no lease while rendering"
    assert be.events[0] == ("render", True)
    be.gate.set()
    assert _wait(lambda: not tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend))


def test_retirement_during_a_render_unloads_after_it(be):
    fut = be.submit_speech("x")
    assert be.rendering.wait(5)
    # A runner switch retires the engine while it renders.
    with tts_backend._ENGINE_CACHE_LOCK:
        assert tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend)
        tts_backend._RETIRED_ENGINES.setdefault(OmniVoiceMLXBackend, []).append(be)
    time.sleep(0.1)
    assert [e[0] for e in be.events] == ["render"]  # no unload mid-render
    be.gate.set()
    assert fut.result(5) == "wav:x"
    assert _wait(lambda: any(e[0] == "unload" for e in be.events))
    names = [e[0] for e in be.events]
    assert names.index("unload") > names.index("render-done")
    assert ("unload", True) in be.events  # model lock was free at unload
    assert _wait(lambda: be._broker is None)  # broker shut itself down, no hang
