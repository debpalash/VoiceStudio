"""A sidecar cold start first evicts idle in-process models (#4672)."""
import services.asr_backend as ab
from services import model_manager as mm


def test_helper_releases_warm_asr_and_aligners(monkeypatch):
    calls = []
    monkeypatch.setattr(ab, "release_transcription_backend", lambda *a, **k: calls.append("asr") or True)
    monkeypatch.setattr(ab, "release_idle_capture_backend", lambda *a, **k: calls.append("capture") or True)
    assert mm.free_idle_gpu_models_for("voxcpm2") is True
    assert "asr" in calls and "capture" in calls


def test_helper_never_raises(monkeypatch):
    def boom(stage):
        raise RuntimeError("x")

    monkeypatch.setattr(mm, "_release_idle_tts_memory", boom)
    assert mm.free_idle_gpu_models_for("voxcpm2") is False


def test_spawn_calls_eviction_first(monkeypatch):
    import services.subprocess_backend as sb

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
    import services.engine_removal as er
    import services.sidecar_revisions as sr

    monkeypatch.setattr(er, "is_removing", lambda eid: False)
    monkeypatch.setattr(sr, "current", lambda eid: None)
    try:
        b._spawn()
    except Stop:
        pass
    assert order == [("evict", "fake-evict"), "venv"]
