"""Every ASR engine defers a release until its running decode ends (#4672).

Only WhisperX and faster-whisper took the per-instance lease, so a make-room
pass (a sidecar cold start, a TTS load) or the idle worker could clear a
Sherpa, Parakeet, MLX or PyTorch model while a file transcription was still
decoding on it, failing that request.
"""
import importlib
import inspect
import threading

import pytest


@pytest.fixture
def ab():
    return importlib.import_module("services.asr_backend")


def test_every_engine_transcribe_is_leased(ab):
    engines = [
        cls for _, cls in inspect.getmembers(ab, inspect.isclass)
        if issubclass(cls, ab.ASRBackend) and cls is not ab.ASRBackend
        and "transcribe" in cls.__dict__
    ]
    assert len(engines) >= 8
    unleased = [c.__name__ for c in engines if not getattr(c.__dict__["transcribe"], "_asr_leased", False)]
    assert unleased == []


def test_a_new_engine_is_leased_without_opting_in(ab):
    class Toy(ab.ASRBackend):
        @classmethod
        def is_available(cls):
            return True, ""

        def transcribe(self, audio_path, *, word_timestamps=True):
            return {}

    assert getattr(Toy.transcribe, "_asr_leased", False)


def _blocking_engine(ab):
    started, proceed = threading.Event(), threading.Event()

    class Engine(ab.ASRBackend):
        def __init__(self):
            self._rec = object()

        @classmethod
        def is_available(cls):
            return True, ""

        def transcribe(self, audio_path, *, word_timestamps=True):
            started.set()
            proceed.wait(5)
            return {"alive": self._rec is not None}

        def unload(self):
            self._rec = None

    return Engine(), started, proceed


def test_dictation_release_waits_for_a_file_transcription(ab, monkeypatch):
    engine, started, proceed = _blocking_engine(ab)
    monkeypatch.setattr(ab, "_capture_backend", engine)
    monkeypatch.setattr(ab, "_capture_backend_key", "k")
    monkeypatch.setattr(ab, "_capture_leases", 0)
    out = {}
    t = threading.Thread(target=lambda: out.update(engine.transcribe("x.wav")))
    t.start()
    assert started.wait(5)
    assert ab.release_idle_capture_backend(0.0) is True
    assert engine._rec is not None  # not cleared mid-decode
    proceed.set()
    t.join(5)
    assert out == {"alive": True}
    assert engine._rec is None  # freed by the request as it finished


def test_warm_transcription_release_waits_for_any_engine(ab, monkeypatch):
    engine, started, proceed = _blocking_engine(ab)
    monkeypatch.setattr(ab, "_transcribe_backend", engine)
    monkeypatch.setattr(ab, "_transcribe_backend_key", "k")
    monkeypatch.setattr(ab, "release_align_models", lambda: None)
    out = {}
    t = threading.Thread(target=lambda: out.update(engine.transcribe("x.wav")))
    t.start()
    assert started.wait(5)
    assert ab.release_transcription_backend(0.0) is True
    assert engine._rec is not None
    proceed.set()
    t.join(5)
    assert out == {"alive": True} and engine._rec is None


def test_idle_engine_unloads_at_once(ab):
    engine, _, _ = _blocking_engine(ab)
    engine.unload_when_idle()
    assert engine._rec is None


def test_a_request_cannot_start_while_the_model_is_being_cleared(ab):
    unloading, finish_unload, entered = threading.Event(), threading.Event(), threading.Event()

    class Engine(ab.ASRBackend):
        def __init__(self):
            self._rec = object()

        @classmethod
        def is_available(cls):
            return True, ""

        def transcribe(self, audio_path, *, word_timestamps=True):
            entered.set()
            return {"alive": self._rec is not None}

        def unload(self):
            unloading.set()
            finish_unload.wait(5)
            self._rec = None

    engine = Engine()
    releaser = threading.Thread(target=engine.unload_when_idle)
    releaser.start()
    assert unloading.wait(5)
    out = {}
    request = threading.Thread(target=lambda: out.update(engine.transcribe("x.wav")))
    request.start()
    assert not entered.wait(0.3)  # admitted only after the unload completes
    finish_unload.set()
    releaser.join(5)
    request.join(5)
    assert entered.is_set() and out == {"alive": False}
