"""#4672: unloading the warm transcription ASR must free the CTranslate2 model.

Dropping the backend instance (no ``unload()``) and clearing only part of the
pipeline left the model alive, holding VRAM outside torch's allocator. A release
that fires mid-request must wait for that request instead of failing it.
"""
from __future__ import annotations

import gc
import importlib
import threading
import weakref

import pytest


@pytest.fixture
def ab(monkeypatch):
    # Resolved per test: other tests purge ``services.*`` from sys.modules.
    mod = importlib.import_module("services.asr_backend")
    isolation = importlib.import_module("core.windows_rocm.asr_isolation")
    monkeypatch.setattr(isolation, "isolation_required", lambda: False)
    return mod


class _Model:
    pass


class _Pipe:
    """Stands in for a whisperx / BatchedInference pipeline, in a ref cycle."""

    def __init__(self):
        self.model = _Model()
        self.vad_model = _Model()
        self.self_ref = self  # cycle: refcounting alone never frees this


def _stub_whisperx(ab):
    b = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    b._asr = _Pipe()
    return b


def test_whisperx_unload_frees_model(ab):
    b = _stub_whisperx(ab)
    pipe = b._asr
    refs = [weakref.ref(pipe.model), weakref.ref(pipe.vad_model)]
    keep = pipe  # a late caller still pinning the pipeline
    b.unload()
    gc.collect()
    assert all(r() is None for r in refs)
    del keep


def test_fasterwhisper_unload_frees_model_and_batched_pipe(ab):
    b = ab.FasterWhisperBackend.__new__(ab.FasterWhisperBackend)
    b._model = _Model()
    b._batched_pipe = _Pipe()
    b._batched_for = b._model
    keep = b._batched_pipe  # a late caller pins the pipeline
    ref_m, ref_b = weakref.ref(b._model), weakref.ref(b._batched_pipe.model)
    b.unload()
    gc.collect()
    assert ref_m() is None and ref_b() is None
    del keep


def test_release_transcription_backend_unloads_ct2_backend(ab, monkeypatch):
    b = _stub_whisperx(ab)
    ref = weakref.ref(b._asr.model)
    monkeypatch.setattr(ab, "_transcribe_backend", b)
    monkeypatch.setattr(ab, "_transcribe_backend_key", "k")
    keep = b  # instance still referenced elsewhere: must still be freed
    assert ab.release_transcription_backend(0.0) is True
    gc.collect()
    assert ref() is None
    del keep


def test_release_mid_request_waits_for_the_request(ab, monkeypatch):
    b = _stub_whisperx(ab)
    started, proceed = threading.Event(), threading.Event()
    seen = {}

    def impl(self, audio_path, **kw):
        started.set()
        proceed.wait(5)
        seen["model_alive_during_request"] = b._asr is not None
        return {"text": "ok"}

    # Swap the body under the real lease wrapper.
    leased = ab._leased(impl)
    monkeypatch.setattr(ab.WhisperXBackend, "transcribe", leased)
    out = {}
    t = threading.Thread(target=lambda: out.update(b.transcribe("x.wav")))
    t.start()
    assert started.wait(5)
    monkeypatch.setattr(ab, "_transcribe_backend", b)
    monkeypatch.setattr(ab, "_transcribe_backend_key", "k")
    assert ab.release_transcription_backend(0.0) is True  # fires mid-request
    assert b._asr is not None  # not yanked from under the request
    proceed.set()
    t.join(5)
    assert out == {"text": "ok"} and seen["model_alive_during_request"]
    assert b._asr is None  # freed by the last request to finish
