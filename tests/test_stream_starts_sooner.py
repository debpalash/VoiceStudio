"""A streamed take starts with short pieces, so sound begins sooner."""

import importlib
import io
import json
import wave

import pytest

torch = pytest.importorskip("torch")

SR = 24_000
SENTENCE = "The train left the station just after dawn, and nobody on the platform waved. "
CJK = "\u4eca\u5929\u5929\u6c14\u5f88\u597d\u6211\u4eec\u53bb\u516c\u56ed\u6563\u6b65\u3002"


@pytest.fixture()
def ct():
    return importlib.import_module("services.chunked_tts")


def _reference() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        tone = (torch.sin(torch.arange(SR * 4) * 0.05) * 12000).to(torch.int16)
        wav.writeframes(tone.numpy().tobytes())
    return out.getvalue()


def _joined(pieces):
    return "".join("".join(pieces).split())


@pytest.mark.parametrize("text", [SENTENCE * 30, CJK * 60, "Dr. Smith paid 3.5 dollars. " * 60])
def test_the_first_pieces_are_short_and_no_text_is_lost(ct, text):
    pieces = ct.split_text_for_streaming(text)
    usual = ct.split_text_into_chunks(text)
    assert _joined(pieces) == _joined(usual)
    assert len(pieces[0]) <= 200 and len(pieces[0]) < len(usual[0]) / 2
    assert len(pieces[0]) < len(pieces[1]) < len(usual[0])
    assert all(piece[-1] in ".\u3002" for piece in pieces)


@pytest.mark.parametrize("text,limit", [
    (SENTENCE * 3, 800),               # already short
    ("word " * 400, 800),              # no sentence end to stop at
    ("." * 60 + " " + "word " * 100 + ".", 800),  # nothing to say in it
    ("[" + "note " * 45 + "ends. here] " + "word " * 100, 800),  # inside a long tag
    ("Yes. " + "no stop here " * 60, 800),  # too little to be worth a piece
    (SENTENCE * 30, 60),               # the caller asked for smaller pieces
    (SENTENCE * 30, 0),                # splitting is off
])
def test_other_text_is_split_as_usual(ct, text, limit):
    assert ct.split_text_for_streaming(text, limit) == ct.split_text_into_chunks(text, limit)


def test_a_tag_is_never_cut(ct):
    text = ("Say it [B EY1 S. T] now, and then keep on going for a while longer. " * 20)
    pieces = ct.split_text_for_streaming(text)
    assert all(piece.count("[") == piece.count("]") for piece in pieces)


@pytest.mark.parametrize("cloned,duration,sooner", [
    (True, None, True), (False, None, False), (True, "30", False), ("built-in", None, True)])
def test_only_a_fixed_voice_without_a_set_duration_starts_sooner(monkeypatch, cloned, duration, sooner):
    from fastapi.testclient import TestClient

    tts = importlib.import_module("services.tts_backend")
    main = importlib.import_module("main")
    heard = []

    class _Engine(tts.TTSBackend):
        id = "listening-engine"
        display_name = "Listening Engine (test)"
        gpu_compat = ("cpu",)
        sample_rate = SR
        supported_languages = ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kw):
            heard.append(text)
            return torch.ones(1, SR) * 0.1

    if cloned == "built-in":
        cloned = False
        _Engine.PRESET_VOICES, _Engine.DEFAULT_VOICE = ["amy", "ben"], "amy"
    monkeypatch.setitem(tts._REGISTRY, _Engine.id, _Engine)
    monkeypatch.delenv("OMNIVOICE_TTS_BACKEND", raising=False)
    text = (SENTENCE * 9).strip()  # fits in one normal piece
    response = TestClient(main.app, client=("127.0.0.1", 50000)).post(
        "/generate",
        data={"text": text, "engine": _Engine.id, "seed": "7", "stream": "true",
              **({"ref_text": "A reference."} if cloned else {}),
              **({"duration": duration} if duration else {})},
        files={"ref_audio": ("ref.wav", _reference(), "audio/wav")} if cloned else None,
    )
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.splitlines() if line.startswith("{")]
    assert events[-1]["type"] == "done"
    assert _joined(heard) == _joined([text])
    assert (len(heard) > 1 and len(heard[0]) <= 200) if sooner else heard == [text]
