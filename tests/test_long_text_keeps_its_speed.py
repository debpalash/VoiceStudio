"""Long text without a reference clip keeps one speed (#5128).

The first piece becomes the voice of the others. It already has the requested
speed, so applying it again made everything after it 1.5 x 1.5 as fast.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import torch

SENTENCE = "The keeper climbed the stairs and lit the lamp before the storm arrived. "


@pytest.mark.parametrize("cloned", [False, True])
@pytest.mark.parametrize("speed", [0.7, 1.5])
def test_every_piece_is_spoken_at_the_requested_speed(speed, cloned):
    from omnivoice.models.omnivoice import (
        GenerationTask, OmniVoice, OmniVoiceGenerationConfig, RuleDurationEstimator)

    made = []

    class Model:
        audio_tokenizer = SimpleNamespace(config=SimpleNamespace(frame_rate=25))
        duration_estimator = RuleDurationEstimator()
        _estimate_target_tokens = OmniVoice._estimate_target_tokens
        _generate_chunked = OmniVoice._generate_chunked

        def _generate_iterative(self, task, config):
            made.extend(zip(task.texts, task.target_lens))
            return [torch.zeros(8, n) for n in task.target_lens]

    model, text = Model(), (SENTENCE * 20).strip()
    reference = (torch.zeros(8, 110), SENTENCE.strip()) if cloned else (None, None)
    expected = model._estimate_target_tokens(
        text, reference[1], 110 if cloned else None, speed=speed)
    model._generate_chunked(GenerationTask(
        batch_size=1, texts=[text], target_lens=[expected], langs=["en"], instructs=[None],
        ref_texts=[reference[1]], ref_audio_tokens=[reference[0]], ref_rms=[None],
        speed=[speed]), OmniVoiceGenerationConfig())

    assert len(made) > 2
    pace = [len(piece) / tokens for piece, tokens in made]
    assert pace == pytest.approx([pace[0]] * len(pace), rel=0.1)
    assert sum(tokens for _, tokens in made) == pytest.approx(expected, rel=0.1)


@pytest.mark.parametrize("engine, ref, speed, text, renewed", [
    ("omnivoice", None, 1.5, SENTENCE * 20, True),
    ("omnivoice", "voice.wav", 1.5, SENTENCE * 20, False),
    ("omnivoice", None, None, SENTENCE * 20, False),
    ("omnivoice", None, 1.0, SENTENCE * 20, False),
    ("omnivoice", None, 1.5, "Good night.", False),
    ("kittentts", None, 1.5, SENTENCE * 20, False),
])
def test_only_saved_audio_with_the_wrong_speed_is_renewed(
        tmp_path, monkeypatch, engine, ref, speed, text, renewed):
    from api.routers import audiobook
    from services.audiobook import Chapter, Span

    def resolve(_voice):
        return {"ref_audio": ref, "ref_text": None, "instruct": None, "seed": None}

    def files():
        span = Span(voice_id=None, text=text.strip(), speed=speed)
        _, chapter, _, _, _, cache = audiobook._chapter_cache_inputs(
            Chapter(title="One", spans=[span]), 24000, engine, resolve, str(tmp_path))
        return chapter, cache._path(span)

    now = files()
    monkeypatch.setattr(audiobook, "_ONE_PIECE_CHARS", 10**9)  # the keys of older versions
    before = files()
    assert (now[0] != before[0], now[1] != before[1]) == (renewed, renewed)
