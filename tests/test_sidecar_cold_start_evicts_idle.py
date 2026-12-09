"""A sidecar cold start first evicts idle in-process models (#4672)."""
import importlib

import pytest


@pytest.fixture
def ab():
    # Resolved per test: other tests purge ``services.*`` from sys.modules, and
    # the code under test imports lazily, so a collection-time alias goes stale.
    return importlib.import_module("services.asr_backend")


@pytest.fixture
def mm():
    return importlib.import_module("services.model_manager")


def test_helper_releases_warm_asr_and_aligners(monkeypatch, ab, mm):
    calls = []
    monkeypatch.setattr(ab, "release_transcription_backend", lambda *a, **k: calls.append("asr") or True)
    monkeypatch.setattr(ab, "release_idle_capture_backend", lambda *a, **k: calls.append("capture") or True)
    assert mm.free_idle_gpu_models_for("voxcpm2") is True
    assert "asr" in calls and "capture" in calls


def test_helper_never_raises(monkeypatch, mm):
    def boom(stage):
        raise RuntimeError("x")

    monkeypatch.setattr(mm, "_release_idle_tts_memory", boom)
    assert mm.free_idle_gpu_models_for("voxcpm2") is False


def test_spawn_calls_eviction_first(monkeypatch, mm):
    sb = importlib.import_module("services.subprocess_backend")

    order = []
    monkeypatch.setattr(mm, "free_idle_gpu_models_for", lambda eid: order.append(("evict", eid)))

    class Stop(Exception):
        pass

    class B(sb.SubprocessBackend):
        __abstractmethods__ = frozenset()
        id = "fake-evict"
        is_available = sample_rate = supported_languages = None

        def venv_python(self):
            order.append("venv")
            raise Stop

    b = B.__new__(B)
    b._proc = None
    b._sidecar_revision = None
    monkeypatch.setattr(B, "_retry_timeout_cleanup", lambda self: True)
    er = importlib.import_module("services.engine_removal")
    sr = importlib.import_module("services.sidecar_revisions")

    monkeypatch.setattr(er, "is_removing", lambda eid: False)
    monkeypatch.setattr(sr, "current", lambda eid: None)
    try:
        b._spawn()
    except Stop:
        pass
    assert order == [("evict", "fake-evict"), "venv"]


def test_first_request_on_each_process_evicts_once(monkeypatch, mm):
    """Lazy sidecars load on their first request: evict again right before it."""
    sb = importlib.import_module("services.subprocess_backend")
    calls = []
    monkeypatch.setattr(mm, "free_idle_gpu_models_for", lambda eid: calls.append(eid))

    class B(sb.SubprocessBackend):
        __abstractmethods__ = frozenset()
        id = "fake-lazy"
        is_available = sample_rate = supported_languages = None

    b = B.__new__(B)
    first, second = object(), object()
    b._make_room_before_first_request(first)
    b._make_room_before_first_request(first)
    assert calls == ["fake-lazy"]  # once per process, not per request
    b._make_room_before_first_request(second)
    assert calls == ["fake-lazy", "fake-lazy"]  # a respawned process evicts again
    b._make_room_before_first_request(None)
    assert len(calls) == 2
