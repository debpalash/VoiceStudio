"""KittenTTS and WhisperX print the user's words; the desktop saves our output."""
import builtins
import threading
from pathlib import Path
from types import FunctionType, SimpleNamespace

import numpy as np
import pytest


def test_kittentts_does_not_print_the_text(monkeypatch, capsys):
    pytest.importorskip("kittentts")
    from kittentts import KittenTTS
    from services import tts_backend

    monkeypatch.setitem(KittenTTS.generate.__globals__, "print", print)
    monkeypatch.setattr(
        KittenTTS, "__init__",
        lambda self, *a, **k: setattr(self, "model", SimpleNamespace(generate=lambda *a, **k: np.zeros(10))),
    )
    monkeypatch.setattr("utils.espeak_data.ensure_espeak_data_path", lambda: None)
    engine = tts_backend.KittenTTSBackend()
    engine._ensure_loaded()
    engine._model.generate("my private sentence")
    assert "private" not in capsys.readouterr().out


@pytest.mark.parametrize("path", ["after another engine", "WhisperX itself"])
def test_whisperx_does_not_print_words_it_cannot_align(path, monkeypatch, capsys):
    pytest.importorskip("whisperx")
    torch = pytest.importorskip("torch")
    from services import asr_backend
    from whisperx import alignment

    said = []
    monkeypatch.setitem(vars(alignment), "print", lambda *a, **k: said.append(a))
    aligner = (torch.nn.Identity(), {"language": "en", "dictionary": {"a": 0}, "type": "huggingface"})
    # Starts after the audio ends, so WhisperX cannot align it and says so.
    line = {"start": 5.0, "end": 6.0, "text": "a private sentence"}
    audio = np.zeros(16000, dtype=np.float32)

    alignment.align([line], *aligner, audio, "cpu")
    assert "private" in str(said), "WhisperX no longer prints this; pick another case"
    said.clear()
    if path == "after another engine":
        monkeypatch.setattr(asr_backend, "load_align_model", lambda *a, **k: aligner)
        kept = asr_backend.forced_align([line], audio, "en", device="cpu")
    else:
        engine = asr_backend.WhisperXBackend()
        engine._device = "cpu"
        monkeypatch.setattr(engine, "_ensure_asr", lambda *a, **k: None)
        monkeypatch.setattr(engine, "_get_align", lambda language: aligner)
        engine._asr = SimpleNamespace(
            transcribe=lambda *a, **k: {"language": "en", "segments": [dict(line)]})
        monkeypatch.setattr(asr_backend, "_decode_audio_16k_mono", lambda *a, **k: audio)
        kept = engine.transcribe("speech.wav")["segments"]
    assert kept[0]["text"] == line["text"]
    assert not said


def test_nothing_goes_around_the_quiet_aligner():
    from services import asr_backend

    source = Path(asr_backend.__file__).read_text(encoding="utf-8")
    assert source.count("whisperx.align(") == 1


def test_only_the_library_goes_quiet(capsys):
    from core.spoken_text import silence_prints

    def written_elsewhere(text):
        print(text)

    speak = FunctionType(written_elsewhere.__code__, {"__builtins__": builtins})
    speak("before")
    assert capsys.readouterr().out == "before\n"
    silence_prints(speak)
    silence_prints(None)
    other = threading.Thread(target=print, args=("still here",))
    other.start()
    speak("my private sentence")
    other.join()
    assert capsys.readouterr().out.strip() == "still here"
