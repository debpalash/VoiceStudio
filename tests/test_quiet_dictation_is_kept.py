"""A soft voice under the volume floor is still dictation, not silence."""

import importlib
import pathlib
import sys
import threading
import types

import numpy as np
import pytest

pytest.importorskip("faster_whisper")
sf = pytest.importorskip("soundfile")

SAMPLES = pathlib.Path(__file__).resolve().parent.parent / "backend/assets/samples/dictation"
SR = 16000


def _voice(level_db: float, name: str = "en_conversational") -> np.ndarray:
    audio, rate = sf.read(SAMPLES / f"{name}.wav", dtype="float32")
    audio = audio if audio.ndim == 1 else audio.mean(axis=1)
    audio = np.interp(np.arange(int(len(audio) * SR / rate)) * rate / SR, np.arange(len(audio)), audio)
    return audio / np.sqrt(np.mean(audio ** 2)) * 10 ** (level_db / 20)


def _noise(level_db: float, seconds: float) -> np.ndarray:
    return np.random.default_rng(1).standard_normal(int(SR * seconds)) * 10 ** (level_db / 20)


def _pcm(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


@pytest.fixture()
def capture():
    return importlib.import_module("api.routers.capture_ws")


@pytest.mark.parametrize("rate", [16000, 48000])
def test_the_end_of_quiet_speech_is_found(capture, rate):
    audio = np.concatenate([_voice(-44), np.zeros(SR)])
    spoken = (len(audio) - SR) / SR
    audio = np.interp(np.arange(int(len(audio) * rate / SR)) * SR / rate, np.arange(len(audio)), audio)
    end = capture._quiet_speech_end(_pcm(audio), rate)
    assert end is not None and spoken - 1 < end < spoken + 0.3


@pytest.mark.parametrize("level", [-42, -55])
def test_noise_is_not_speech(capture, level):
    assert capture._quiet_speech_end(_pcm(_noise(level, 4)), SR) is None


def test_without_the_detector_the_floor_decides_as_before(capture, monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper.vad", None)
    assert capture._quiet_speech_end(_pcm(_voice(-44)), SR) is None


@pytest.mark.parametrize("level", [-33, -36, -38, -40, -42, -44])
@pytest.mark.parametrize("name", ["en_conversational", "en_technical", "fr_reservation"])
def test_a_soft_voice_is_not_cut_mid_sentence(capture, name, level):
    """Speech near the floor dips under it between words; that is not its end."""
    gate = int(capture.SHERPA_OFFLINE_SILENCE_S * SR) * 2
    voice = _pcm(_voice(level, name) + _noise(-60, 8)[:len(_voice(level, name))])
    cut = [end / SR / 2 for end in range(gate + SR, len(voice), SR // 10 * 2)
           if capture._utterance_state(voice[:end], SR, gate) == "finished"]
    assert not cut
    ended = voice + _pcm(_noise(-60, 1))
    assert capture._utterance_state(ended, SR, gate) == "finished"


def test_a_loud_voice_ends_without_asking_the_detector(capture, monkeypatch):
    monkeypatch.setattr(capture, "_quiet_speech_end", lambda *a: pytest.fail("asked"))
    gate = int(capture.SHERPA_OFFLINE_SILENCE_S * SR) * 2
    pcm = _pcm(np.concatenate([_voice(-20), np.zeros(SR)]))
    assert capture._utterance_state(pcm, SR, gate) == "finished"


@pytest.mark.parametrize("sound,typed", [("voice", True), ("noise", False)])
def test_live_dictation_types_a_quiet_sentence(capture, monkeypatch, sound, typed):
    from fastapi.testclient import TestClient
    from main import app
    from services import asr_backend, sherpa_dictation

    spec = sherpa_dictation.get_spec("sherpa-whisper-tiny")
    backend = asr_backend.SherpaDictationBackend
    monkeypatch.setattr(capture, "_select_sherpa_spec", lambda ws: spec)
    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(backend, "is_available", classmethod(lambda cls: (True, "ready")))
    monkeypatch.setattr(backend, "ensure_loaded", lambda self: setattr(self, "_rec", object()))
    # The first decode follows the silence check, whichever way it went.
    checked = threading.Event()

    def decode(self, samples, sr):
        checked.set()
        # Only a window that still holds the sentence can be recognised.
        return "quiet words" if len(samples) > 3 * SR else ""

    monkeypatch.setattr(backend, "_decode_offline", decode)
    monkeypatch.setitem(sys.modules, "services.refinement", types.SimpleNamespace(
        maybe_refine=lambda text: None, collapse_repetitive_artifacts=lambda text: text))
    monkeypatch.setattr(capture, "SHERPA_OFFLINE_PARTIAL_S", 0.05)

    audio = _voice(-44) if sound == "voice" else _noise(-44, 5)
    messages = []
    with TestClient(app, client=("127.0.0.1", 50000)).websocket_connect(
            f"/ws/transcribe?model=sherpa-whisper-tiny&sr={SR}") as ws:
        ws.send_bytes(_pcm(audio))
        ws.send_bytes(_pcm(np.zeros(SR)))
        assert checked.wait(30), "the live window was never decoded"
        ws.send_text("EOF")
        while not messages or messages[-1].get("final_kind") != "summary":
            messages.append(ws.receive_json())
    assert ("Quiet words" in messages[-1]["text"]) is typed
