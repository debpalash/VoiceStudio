"""#4672: unloading the warm transcription ASR must free the CTranslate2 model.

Dropping the backend instance (no ``unload()``) and clearing only part of the
pipeline left the model alive, holding VRAM outside torch's allocator.
"""
from __future__ import annotations

import gc
import weakref

from services import asr_backend as ab


class _Model:
    pass


class _Pipe:
    """Stands in for a whisperx / BatchedInference pipeline, in a ref cycle."""

    def __init__(self):
        self.model = _Model()
        self.vad_model = _Model()
        self.self_ref = self  # cycle: refcounting alone never frees this


def _stub_whisperx():
    b = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    b._asr = _Pipe()
    return b


def test_whisperx_unload_frees_model():
    b = _stub_whisperx()
    pipe = b._asr
    refs = [weakref.ref(pipe.model), weakref.ref(pipe.vad_model)]
    keep = pipe  # a late caller still pinning the pipeline
    b.unload()
    gc.collect()
    assert all(r() is None for r in refs)
    del keep


def test_fasterwhisper_unload_frees_model_and_batched_pipe():
    b = ab.FasterWhisperBackend.__new__(ab.FasterWhisperBackend)
    b._model = _Model()
    b._batched_pipe = _Pipe()
    b._batched_for = b._model
    ref_m, ref_b = weakref.ref(b._model), weakref.ref(b._batched_pipe.model)
    b.unload()
    gc.collect()
    assert ref_m() is None and ref_b() is None


def test_release_transcription_backend_unloads_ct2_backend(monkeypatch):
    b = _stub_whisperx()
    ref = weakref.ref(b._asr.model)
    monkeypatch.setattr(ab, "_transcribe_backend", b)
    monkeypatch.setattr(ab, "_transcribe_backend_key", "k")
    keep = b  # instance still referenced elsewhere: must still be freed
    assert ab.release_transcription_backend(0.0) is True
    gc.collect()
    assert ref() is None
    del keep
