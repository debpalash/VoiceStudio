"""Long text on the MLX runner is split like PyTorch OmniVoice splits it (#5127).

mlx-audio renders any length in one pass. Measured with a cloned voice: every
word right up to 25 s, 83 % at 37 s, 29 % at 49 s, the size audiobooks send.
"""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("mlx_audio")

from engines.omnivoice_mlx import backend as engine_module  # noqa: E402
from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402
from services import tts_backend  # noqa: E402

SENTENCE = "The keeper climbed the stairs and lit the lamp before the storm arrived. "


class _Clip:
    sample_rate = 24000

    def __init__(self, index, seconds):
        self.segment_idx = index
        self.audio = np.full(int(seconds * 24000), 0.1, dtype=np.float32)


class _Tokenizer:
    def __init__(self):
        self.encoded = []

    def encode(self, wav):
        self.encoded.append(wav.shape)
        return [np.full((300, 8), 7, dtype=np.int32)]


class _Model:
    def __init__(self):
        self.audio_tokenizer = _Tokenizer()
        self.rendered = []  # (text, seconds, reference tokens, reference text)
        self.batches = 0

    def generate(self, *, text, duration_s, ref_tokens=None, ref_text=None, **_):
        self.rendered.append((text, duration_s, ref_tokens, ref_text))
        yield _Clip(0, duration_s)

    def generate_batch(self, *, text, duration_s, ref_tokens, ref_text, **_):
        self.batches += 1
        self.rendered += list(zip(text, duration_s, ref_tokens, ref_text))
        return [_Clip(i, d) for i, d in reversed(list(enumerate(duration_s)))]


@pytest.fixture
def engine(monkeypatch, tmp_path):
    backend, model = OmniVoiceMLXBackend(), _Model()
    monkeypatch.setattr(backend, "_ensure_loaded", lambda: model)
    monkeypatch.setattr("mlx_audio.tts.models.omnivoice.utils.create_voice_clone_prompt",
                        lambda *a, **k: np.zeros((150, 8), dtype=np.int32))
    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference",
                        lambda a, t: (a, t or "He walked along the quiet river in the evening.", None))
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF")
    backend.fake, backend.ref = model, str(ref)
    yield backend
    backend.shutdown_broker()


@pytest.mark.parametrize("cloned", [True, False])
def test_long_text_is_rendered_in_short_pieces_in_one_voice(engine, cloned):
    text = (SENTENCE * 30).strip()
    audio = engine.generate(text, **({"ref_audio": engine.ref} if cloned else {}))
    pieces = engine.fake.rendered
    assert len(pieces) > 3 and not engine.fake.batches  # padding garbled the last piece
    assert max(seconds for _, seconds, _, _ in pieces) <= engine_module._LONG_SPEECH_S
    assert "".join(t for t, *_ in pieces).replace(" ", "") == text.replace(" ", "")
    assert audio.shape[1] >= sum(int(seconds * 24000) for _, seconds, _, _ in pieces)
    if cloned:
        assert all(tokens is not None for _, _, tokens, _ in pieces)
        assert not engine.fake.audio_tokenizer.encoded
    else:
        # Every later piece takes its voice from the first one.
        assert pieces[0][2] is None and len(engine.fake.audio_tokenizer.encoded) == 1
        assert all(int(tokens[0, 0]) == 7 and said == pieces[0][0]
                   for _, _, tokens, said in pieces[1:])


@pytest.mark.parametrize("text", [
    "and then the keeper went on up the stairs with the lamp " * 25,
    "\u4ed6\u6162\u6162\u8d70\u4e0a\u697c\u68af\u70b9\u4eae\u4e86\u706f" * 25,
    "He laughed " + "and went on up the stairs [laughter] " * 30,
], ids=["words", "no-spaces", "reaction-tags"])
def test_text_without_punctuation_is_split_too(engine, text):
    engine.generate(text.strip(), ref_audio=engine.ref)
    pieces = engine.fake.rendered
    assert len(pieces) > 1
    assert max(seconds for _, seconds, _, _ in pieces) <= engine_module._LONG_SPEECH_S
    assert "".join(t for t, *_ in pieces).replace(" ", "") == text.replace(" ", "")
    for piece, *_ in pieces:
        assert piece.count("[") == piece.count("]")
        if " " in text.strip():
            assert set(piece.split()) <= set(text.split())  # no word is cut


def test_a_cut_never_separates_a_letter_from_its_marks():
    import unicodedata

    thai = "\u0e17\u0e35\u0e48\u0e19\u0e35\u0e48" * 60  # letter, vowel sign, tone mark
    for size in range(60, 66):
        pieces = engine_module._split_between_words(thai, size)
        assert "".join(pieces) == thai and max(map(len, pieces)) <= size
        assert not any(unicodedata.category(piece[0]).startswith("M") for piece in pieces)


def test_a_wrong_reference_transcript_does_not_chop_up_a_sentence(engine):
    # One letter for six seconds of reference: every estimate is far too long.
    sentence = "The keeper climbed the stairs and lit the lamp before the storm arrived."
    engine.generate(sentence, ref_audio=engine.ref, ref_text="x")
    assert [t for t, *_ in engine.fake.rendered] == [sentence]


def test_short_text_is_still_one_call(engine):
    engine.generate(SENTENCE.strip(), ref_audio=engine.ref)
    assert [t for t, *_ in engine.fake.rendered] == [SENTENCE.strip()]


def test_a_requested_length_is_shared_by_the_pieces(engine):
    audio = engine.generate((SENTENCE * 30).strip(), ref_audio=engine.ref, duration=60.0)
    assert len(engine.fake.rendered) > 1
    assert audio.shape[1] / 24000 == pytest.approx(60.0, abs=0.01)  # joins included


@pytest.mark.parametrize("speed", [0.7, 1.5])
def test_speed_is_applied_once_when_the_first_piece_is_the_voice(engine, speed):
    engine.fake.audio_tokenizer.encode = lambda wav: [
        np.full((round(wav.shape[1] / 24000 * 25), 8), 7, dtype=np.int32)]
    engine.generate((SENTENCE * 30).strip(), speed=speed)
    pace = [len(text) / seconds for text, seconds, _, _ in engine.fake.rendered]
    assert len(pace) > 1
    assert pace == pytest.approx([pace[0]] * len(pace), rel=0.1)


def test_a_batch_keeps_its_order_around_a_long_line(engine):
    texts = ["Good morning.", (SENTENCE * 30).strip(), "Good night, and thank you for listening."]
    clips = engine.generate_batch(texts, ref_audio=engine.ref)
    assert len(clips) == 3
    first, long_line, last = (clip.shape[1] for clip in clips)
    assert first < last < long_line


def test_chapters_saved_before_the_split_are_not_reused():
    from api.routers.audiobook import _engine_voice_identity

    assert _engine_voice_identity("omnivoice-mlx")
