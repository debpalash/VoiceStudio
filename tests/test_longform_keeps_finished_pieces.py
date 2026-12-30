"""A long passage that fails near its end resumes where it stopped (#5120).

A chapter without markup is one span, and only finished spans were saved: a
7,000-word chapter that ran out of memory started from its first word again.
"""
from __future__ import annotations

import wave
import zlib

import pytest
import torch

SR = 24000
LONG = " ".join(f"The keeper climbed stair number {n} and looked at the sea." for n in range(80))


def _split(text=LONG):
    from services.chunked_tts import split_text_into_chunks

    return split_text_into_chunks(text)


def _resolve(_voice_id):
    return {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None}


def _render(folder, calls, *, text=LONG, fail_at=None, on_progress=None, opts=None, speed=None):
    from api.routers.audiobook import _render_chapter_cached
    from services.audiobook import Chapter, Span

    def synth(piece, voice_id, speed=None):
        if len(calls) == fail_at:
            raise RuntimeError("MPS backend out of memory")
        calls.append(piece)
        level = 0.1 + (zlib.crc32(piece.encode()) % 100) / 1000
        return torch.full((1, 2400), level)

    chapter = Chapter(title="One", spans=[Span(voice_id=None, text=text, speed=speed)])
    return _render_chapter_cached(chapter, synth, SR, "eng", _resolve, str(folder),
                                  on_progress=on_progress, opts=opts)


def _samples(path):
    with wave.open(str(path), "rb") as f:
        return torch.frombuffer(bytearray(f.readframes(f.getnframes())), dtype=torch.int16).int()


def test_a_failed_passage_resumes_after_its_last_finished_piece(tmp_path):
    assert len(_split()) > 4
    whole, _, _, _ = _render(tmp_path / "whole", [])

    folder, first, second, progress = tmp_path / "broken", [], [], []
    with pytest.raises(RuntimeError):
        _render(folder, first, fail_at=len(_split()) - 2)
    path, _, cached, _ = _render(folder, second,
                                 on_progress=lambda done, total, **_: progress.append((done, total)))

    assert not cached and second == _split()[-2:]
    resumed, uninterrupted = _samples(path), _samples(whole)
    assert resumed.shape == uninterrupted.shape
    assert (resumed - uninterrupted).abs().max() <= 1  # a kept piece is 16-bit
    assert [done for done, _ in progress] == sorted(done for done, _ in progress)
    assert progress[-1][0] == progress[-1][1]


def test_pieces_are_removed_once_the_passage_is_saved(tmp_path):
    _render(tmp_path, [])
    assert len(list((tmp_path / "segments").glob("*.wav"))) == 1


def test_other_settings_do_not_reuse_the_pieces(tmp_path):
    with pytest.raises(RuntimeError):
        _render(tmp_path, [], fail_at=3)
    calls = []
    _render(tmp_path, calls, speed=1.2)
    assert calls == _split()


def test_a_damaged_piece_is_rendered_again(tmp_path):
    with pytest.raises(RuntimeError):
        _render(tmp_path, [], fail_at=1)
    [piece] = (tmp_path / "segments").glob("*.wav")
    piece.write_bytes(piece.read_bytes()[:-1000])
    calls = []
    _render(tmp_path, calls)
    assert calls == _split()


def test_a_repeated_piece_keeps_its_own_take(tmp_path):
    line = "The sea was calm and the lamp was lit. "
    text = (line * 100).strip()
    pieces = _split(text)
    calls = []
    _render(tmp_path, calls, text=text)
    assert len(set(pieces)) < len(pieces) and calls == pieces


def test_varied_repeats_keep_no_pieces(tmp_path):
    from services.audiobook import ExpressiveOptions

    options = ExpressiveOptions(vary_repeats=True)
    with pytest.raises(RuntimeError):
        _render(tmp_path, [], fail_at=3, opts=options)
    assert not list(tmp_path.rglob("*.wav"))


def test_kept_pieces_of_a_later_chapter_survive_pruning(tmp_path):
    from services.audiobook import Span
    from services.longform_render import CacheLease, SegmentCache, prune_cache_dir

    span = Span(voice_id=None, text=LONG)

    def cache(lease=None):
        return SegmentCache(str(tmp_path), sample_rate=SR, engine_id="eng", lease=lease)

    cache().store_piece(span, "first piece", 0, torch.full((1, 2400), 0.1))
    lease = CacheLease()
    cache(lease).reserve([span])  # the render has not reached this passage yet
    prune_cache_dir(str(tmp_path), 0)
    assert cache().load_piece(span, "first piece", 0) is not None
    lease.release()
    prune_cache_dir(str(tmp_path), 0)
    assert cache().load_piece(span, "first piece", 0) is None


def test_pieces_stay_when_the_passage_cannot_be_saved(tmp_path, monkeypatch):
    from services.longform_render import SegmentCache

    def full_disk(self, span, audio, nonce=0):
        return False

    monkeypatch.setattr(SegmentCache, "store", full_disk)
    _render(tmp_path, [])
    assert len(list((tmp_path / "segments").glob("*.wav"))) == len(_split())


def test_a_failed_write_is_reported(tmp_path, monkeypatch):
    from services import audio_io
    from services.audiobook import Span
    from services.longform_render import SegmentCache

    def no_space(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    cache = SegmentCache(str(tmp_path), sample_rate=SR, engine_id="eng")
    span, audio = Span(voice_id=None, text="Hello."), torch.full((1, 2400), 0.1)
    assert cache.store(span, audio) is True
    monkeypatch.setattr(audio_io, "atomic_save_wav", no_space)
    assert cache.store(span, audio) is False
