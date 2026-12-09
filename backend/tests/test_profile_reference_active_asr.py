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
