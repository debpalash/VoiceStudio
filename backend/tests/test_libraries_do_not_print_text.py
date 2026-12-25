"""KittenTTS and WhisperX print the user's words; the desktop saves our output."""
import threading
from types import SimpleNamespace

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


def test_whisperx_does_not_print_words_it_cannot_align(monkeypatch, capsys):
    pytest.importorskip("whisperx")
    torch = pytest.importorskip("torch")
    from services import asr_backend
    from whisperx import alignment

    said = []
    monkeypatch.setitem(vars(alignment), "print", lambda *a, **k: said.append(a))
    aligner = (torch.nn.Identity(), {"language": "en", "dictionary": {"a": 0}, "type": "huggingface"})
    monkeypatch.setattr(asr_backend, "load_align_model", lambda *a, **k: aligner)
    # Starts after the audio ends, so WhisperX cannot align it and says so.
    line = {"start": 5.0, "end": 6.0, "text": "a private sentence"}
    audio = np.zeros(16000, dtype=np.float32)

    alignment.align([line], *aligner, audio, "cpu")
    assert "private" in str(said), "WhisperX no longer prints this; pick another case"
    said.clear()
    assert asr_backend.forced_align([line], audio, "en", device="cpu")[0]["text"] == line["text"]
    assert not said


def test_only_the_library_goes_quiet(capsys):
    from core.spoken_text import silence_prints

    scope: dict = {}
    exec("def speak(text):\n    print(text)\n", scope)
    silence_prints(scope["speak"])
    silence_prints(None)
    other = threading.Thread(target=print, args=("still here",))
    other.start()
    scope["speak"]("my private sentence")
    other.join()
    assert capsys.readouterr().out.strip() == "still here"
