"""Replacing a profile's clip transcribes with the selected engine (#4703).

The clone screen transcribes a new reference with the selected offline engine
(``/transcribe?mode=reference`` → ``load_active_asr_backend``), PyTorch Whisper
included. Profile saves went through ``transcribe_reference``, whose candidate
list drops PyTorch Whisper, so replacing a clip fell through to the dictation
model and the same action produced text from a different model.
"""

import asyncio

import api.routers.profiles as profiles
import services.asr_backend as ab
import services.model_manager as mm


class _FakeCapture:
    id = "sherpa-whisper-tiny"


def _patch_discovery(monkeypatch, active):
    loads = []

    def fake_load(**kwargs):
        loads.append(kwargs)
        return active

    monkeypatch.setattr(ab, "active_backend_id", lambda: "pytorch-whisper")
    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **_kwargs: None)
    monkeypatch.setattr(ab, "load_active_asr_backend", fake_load)
    monkeypatch.setattr(ab, "get_capture_asr_backend", lambda **_kwargs: _FakeCapture())
    return loads


def test_profile_reference_keeps_the_selected_pytorch_whisper(monkeypatch):
    active = ab.PyTorchWhisperBackend.__new__(ab.PyTorchWhisperBackend)
    loads = _patch_discovery(monkeypatch, active)

    candidates = ab._discover_reference_candidates(use_active_asr=True)

    assert candidates[0] is active
    # A private instance, released after the attempt: it must not hold memory
    # while the profile save moves the TTS model back (#4740 review).
    assert active._reference_ephemeral is True
    assert loads == [{"require_installed": True}]


def test_generation_reference_still_defers_pytorch_whisper(monkeypatch):
    active = ab.PyTorchWhisperBackend.__new__(ab.PyTorchWhisperBackend)
    loads = _patch_discovery(monkeypatch, active)

    candidates = ab._discover_reference_candidates()

    assert active not in candidates
    assert isinstance(candidates[0], _FakeCapture)
    assert loads == [{"require_installed": True, "defer_pytorch": True}]


def test_profile_save_asks_for_the_selected_engine(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(mm, "offload_tts_for_asr", lambda **_kwargs: None)
    monkeypatch.setattr(mm, "restore_tts_after_asr", lambda: None)
    monkeypatch.setattr(
        ab, "transcribe_reference",
        lambda path, **kwargs: seen.append(kwargs) or "hello",
    )

    result = asyncio.run(profiles._auto_transcribe_reference(str(tmp_path / "r.wav")))

    assert result == "hello"
    assert seen == [{"use_active_asr": True}]


def test_profile_reference_ignores_a_transcript_cached_by_another_engine(
    monkeypatch, tmp_path,
):
    audio = tmp_path / "r.wav"
    audio.write_bytes(b"RIFF same clip")
    monkeypatch.setattr(ab, "_ref_transcript_cache", type(ab._ref_transcript_cache)())
    fingerprint = ab._ref_audio_fingerprint(str(audio))
    assert fingerprint is not None
    ab._ref_transcript_cache[fingerprint] = "text from the dictation model"
    monkeypatch.setattr(ab, "_discover_reference_candidates", lambda **_kwargs: ["active"])
    monkeypatch.setattr(
        ab, "_transcribe_reference_candidates",
        lambda candidates, _path, **_kwargs: "text from the selected engine" if candidates else "",
    )

    assert ab.transcribe_reference(str(audio), use_active_asr=True) == "text from the selected engine"
    assert ab._ref_transcript_cache[fingerprint] == "text from the selected engine"
    # Generation keeps using the cache.
    assert ab.transcribe_reference(str(audio)) == "text from the selected engine"


def test_pytorch_whisper_unload_releases_only_its_own_pipeline(monkeypatch):
    released = []
    import services.model_manager as model_manager

    monkeypatch.setattr(
        model_manager, "release_device_cache", lambda **kwargs: released.append(kwargs),
    )

    class _Pipe:
        device = "cuda:0"

    owned = ab.PyTorchWhisperBackend()
    owned._pipe = _Pipe()
    owned.unload()
    assert owned._pipe is None
    assert released == [{"device": "cuda:0"}]

    # The TTS model's own ASR head is borrowed, never released here.
    borrowed_pipe = _Pipe()
    borrowed = ab.PyTorchWhisperBackend(asr_pipe=borrowed_pipe)
    borrowed.unload()
    assert borrowed._pipe is borrowed_pipe
    assert released == [{"device": "cuda:0"}]


def test_failed_reference_recognizer_is_released_before_the_next(monkeypatch, tmp_path):
    order = []

    class _Recognizer:
        _reference_ephemeral = True

        def __init__(self, name, text):
            self.id, self._text = name, text

        def transcribe(self, _path, **_kwargs):
            order.append(("transcribe", self.id))
            return {"text": self._text}

        def unload(self):
            order.append(("unload", self.id))

    monkeypatch.setattr(ab, "ensure_backend_licence", lambda _backend: None)
    text = ab._try_reference_candidates(
        [_Recognizer("selected", ""), _Recognizer("dictation", "hello")],
        str(tmp_path / "r.wav"), release_after=False,
    )

    assert text == "hello"
    assert order[:3] == [("transcribe", "selected"), ("unload", "selected"), ("transcribe", "dictation")]


def test_idle_release_waits_for_a_running_pytorch_whisper_request(monkeypatch, tmp_path):
    import threading

    monkeypatch.setattr(
        __import__("services.model_manager", fromlist=["x"]), "release_device_cache",
        lambda **_kwargs: None,
    )
    started, finish = threading.Event(), threading.Event()
    seen = {}

    class _Pipe:
        device = "cpu"

    backend = ab.PyTorchWhisperBackend()
    backend._pipe = _Pipe()
    monkeypatch.setattr(backend, "_ensure_pipe", lambda: None)

    def fake_body(self, *_args, **_kwargs):
        started.set()
        finish.wait(5)
        seen["pipe"] = self._pipe
        return {"text": "ok"}

    leased = ab._leased(fake_body)
    worker = threading.Thread(target=lambda: leased(backend, str(tmp_path / "r.wav")))
    worker.start()
    assert started.wait(5)
    backend.unload_when_idle()  # the idle timer fires mid-request
    assert backend._pipe is not None
    finish.set()
    worker.join(5)

    assert isinstance(seen["pipe"], _Pipe)
    assert backend._pipe is None  # the deferred unload ran once the request ended
    assert isinstance(ab.PyTorchWhisperBackend.transcribe.__wrapped__, type(fake_body))


def test_request_admission_waits_for_a_running_idle_unload(monkeypatch, tmp_path):
    import threading

    unloading, finish_unload, admitted = threading.Event(), threading.Event(), threading.Event()
    backend = ab.PyTorchWhisperBackend()

    def slow_unload():
        unloading.set()
        finish_unload.wait(5)
        backend._pipe = None

    monkeypatch.setattr(backend, "unload", slow_unload)

    def fake_body(self, *_args, **_kwargs):
        admitted.set()
        return {"text": "ok"}

    reaper = threading.Thread(target=backend.unload_when_idle)
    reaper.start()
    assert unloading.wait(5)
    worker = threading.Thread(target=lambda: ab._leased(fake_body)(backend, str(tmp_path / "r.wav")))
    worker.start()
    assert not admitted.wait(0.2)  # the request may not pass _ensure_pipe mid-unload
    finish_unload.set()
    reaper.join(5)
    worker.join(5)
    assert admitted.is_set()


def test_capture_idle_release_waits_for_a_running_file_transcription(monkeypatch, tmp_path):
    import threading

    monkeypatch.setattr(mm, "release_device_cache", lambda **_kwargs: None)
    started, finish = threading.Event(), threading.Event()

    class _Pipe:
        device = "cpu"

    backend = ab.PyTorchWhisperBackend()
    backend._pipe = _Pipe()
    monkeypatch.setattr(ab, "_capture_backend", backend)
    monkeypatch.setattr(ab, "_capture_backend_key", "pytorch-whisper")
    monkeypatch.setattr(ab, "_capture_leases", 0)
    monkeypatch.setattr(ab, "_capture_last_used", 0.0)

    def fake_body(self, *_args, **_kwargs):
        started.set()
        finish.wait(5)
        return {"text": "ok"}

    worker = threading.Thread(target=lambda: ab._leased(fake_body)(backend, str(tmp_path / "r.wav")))
    worker.start()
    assert started.wait(5)
    assert ab.release_idle_capture_backend(1.0, now=1000.0) is True
    assert backend._pipe is not None  # the file request still owns the pipeline
    finish.set()
    worker.join(5)
    assert backend._pipe is None
