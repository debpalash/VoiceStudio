"""Greptile P1 (PR 4725): unloaded MLX weights must not stay referenced.

The broker's load control call returned the model, and the worker thread kept
its finished item while idle, so ``unload()`` left a second reference alive;
the idle sweep also left the broker thread running.
"""
from __future__ import annotations

import gc
import weakref

import pytest

pytest.importorskip("mlx_audio")

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402
from services import tts_backend  # noqa: E402


class _Weights:
    pass


@pytest.fixture
def be(monkeypatch):
    for name in ("_ENGINE_INSTANCES", "_ENGINE_IN_USE", "_RETIRED_ENGINES",
                 "_ENGINE_LAST_USED"):
        monkeypatch.setattr(tts_backend, name, {})
    monkeypatch.setattr(tts_backend, "_DROPPED_ENGINES", weakref.WeakSet(), raising=False)
    b = OmniVoiceMLXBackend()
    refs = []

    def load():
        if b._model is None:
            b._model = _Weights()
            refs.append(weakref.ref(b._model))
        return b._model

    b._ensure_loaded = load
    b.refs = refs
    yield b
    b.shutdown_broker()


def test_unload_after_warm_load_frees_the_weights(be):
    be.ensure_ready()
    assert be.refs and be.refs[0]() is not None
    be.unload()
    gc.collect()
    assert be.refs[0]() is None  # nothing on the broker side pins the model


def test_idle_sweep_stops_the_broker_of_a_released_engine(be):
    tts_backend._ENGINE_INSTANCES[OmniVoiceMLXBackend] = be
    be.ensure_ready()
    tts_backend._ENGINE_LAST_USED[OmniVoiceMLXBackend] = 0.0  # long idle
    broker = be._broker
    assert broker is not None
    released = tts_backend.release_idle_engines(idle_seconds=1.0, now=100.0)
    assert released == [OmniVoiceMLXBackend.id]
    assert be._model is None and be._broker is None
    broker._thread.join(5)
    assert not broker._thread.is_alive()
    assert tts_backend.engine_dropped(be)
    gc.collect()
    assert be.refs[0]() is None
