"""A request holding a dropped MLX engine must not load it a second time (#4912 review)."""
from __future__ import annotations

import weakref

import pytest

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend
from services import tts_backend


@pytest.fixture
def loads(monkeypatch):
    for name in ("_ENGINE_INSTANCES", "_ENGINE_IN_USE", "_RETIRED_ENGINES", "_ENGINE_LAST_USED"):
        monkeypatch.setattr(tts_backend, name, {})
    monkeypatch.setattr(tts_backend, "_DROPPED_ENGINES", weakref.WeakSet())
    monkeypatch.setattr(tts_backend, "_active_instance", None)
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda _cls: None)
    loaded: list[OmniVoiceMLXBackend] = []

    def load(self):
        if self._model is None:
            self._model = object()
            loaded.append(self)
        return self._model

    monkeypatch.setattr(OmniVoiceMLXBackend, "_ensure_loaded", load)
    yield loaded
    for engine in {id(e): e for e in loaded}.values():
        engine.shutdown_broker()


def test_a_dropped_engine_hands_over_to_the_cached_one(loads):
    held = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    assert tts_backend.drop_engine_instance("omnivoice-mlx")

    held.ensure_ready()
    current = tts_backend._ENGINE_INSTANCES[OmniVoiceMLXBackend]
    assert current is not held
    assert loads == [current]
    assert held._model is None and held._broker is None

    seen = []
    held._enqueue(lambda broker: seen.append(broker))
    assert seen == [current._broker]
    current.ensure_ready()
    assert loads == [current]  # one model, and the cache can free it
    assert not tts_backend._ENGINE_IN_USE


def test_a_live_engine_loads_itself(loads):
    engine = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    engine.ensure_ready()
    engine.ensure_ready()
    assert loads == [engine]


def test_an_engine_dropped_during_a_request_finishes_it_then_unloads(loads):
    engine = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    with tts_backend.engine_in_use(engine):
        tts_backend.drop_engine_instance("omnivoice-mlx")
        engine.ensure_ready()
        assert loads == [engine]
        assert OmniVoiceMLXBackend not in tts_backend._ENGINE_INSTANCES
    assert engine._model is None and engine._broker is None


@pytest.mark.parametrize("found", ["/models/alternate", None])
def test_the_load_uses_the_snapshot_the_runner_accepted(monkeypatch, found):
    """A complete snapshot other than the recorded revision is good enough for the
    runner, so it must load; a lookup that fails sends later requests to PyTorch."""
    pytest.importorskip("mlx_audio")
    from api.routers.setup import models
    from services import omnivoice_runner

    failed, loaded = [], []
    monkeypatch.setattr(omnivoice_runner, "mark_load_failed", failed.append)
    monkeypatch.setattr(models, "installed_snapshot_path", lambda _repo: found)

    def missing(_repo):
        raise RuntimeError("not installed")

    monkeypatch.setattr(tts_backend, "_installed_tts_snapshot", missing)
    monkeypatch.setattr("mlx_audio.tts.utils.load_model",
                        lambda path, **_kw: loaded.append(str(path)) or object())
    engine = OmniVoiceMLXBackend()
    engine._model_id = "someone/omnivoice-mlx"
    if found:
        engine._ensure_loaded()
        assert (loaded, failed) == ([found], [])
    else:
        with pytest.raises(RuntimeError):
            engine._ensure_loaded()
        assert (loaded, failed) == ([], ["RuntimeError"])


def test_an_engine_wanted_again_survives_the_lease_it_was_retired_under(loads):
    """Switching engines away and back while a request runs used to unload the
    engine, and stop its queue, under the new requests."""
    engine = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    engine.ensure_ready()
    with tts_backend.engine_in_use(engine):
        assert tts_backend._retire_engine(engine) is False  # deferred to the lease
        assert tts_backend.get_engine_instance(OmniVoiceMLXBackend) is engine
    assert engine.is_loaded and engine._broker is not None
    assert not tts_backend._RETIRED_ENGINES


def test_a_lookup_while_a_retired_engine_unloads_gets_a_new_one(loads, monkeypatch):
    engine = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    during = []
    unload = OmniVoiceMLXBackend.unload

    def look_up_then_unload(self):
        during.append(tts_backend.get_engine_instance(OmniVoiceMLXBackend))
        unload(self)

    with tts_backend.engine_in_use(engine):
        tts_backend._retire_engine(engine)
        monkeypatch.setattr(OmniVoiceMLXBackend, "unload", look_up_then_unload)
    assert during[0] is not engine
    assert tts_backend._ENGINE_INSTANCES[OmniVoiceMLXBackend] is during[0]


def test_a_lookup_while_an_idle_engine_unloads_gets_a_new_one(loads, monkeypatch):
    engine = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    during = []
    unload = OmniVoiceMLXBackend.unload

    def look_up_then_unload(self):
        during.append(tts_backend.get_engine_instance(OmniVoiceMLXBackend))
        unload(self)

    monkeypatch.setattr(OmniVoiceMLXBackend, "unload", look_up_then_unload)
    assert tts_backend._retire_engine(engine) is True
    assert during[0] is not engine


def test_an_engine_evicted_for_memory_is_not_loaded_again(loads, monkeypatch):
    from api.routers import engines
    from services import engine_memory

    monkeypatch.setattr(engines, "_ENGINE_INSTANCES", tts_backend._ENGINE_INSTANCES)
    held = tts_backend.get_engine_instance(OmniVoiceMLXBackend)
    held.ensure_ready()
    assert engine_memory._evict_instance_cache(keep_cls=None) == ["omnivoice-mlx"]
    held.ensure_ready()  # a request that looked it up before the eviction
    assert held._model is None
    assert loads == [held, tts_backend._ENGINE_INSTANCES[OmniVoiceMLXBackend]]
