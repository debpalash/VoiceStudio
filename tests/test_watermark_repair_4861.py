"""A damaged AudioSeal checkpoint is discarded once and fetched again (#4861).

torch.hub saves a connection that closed early as a finished file, so the
checkpoint "exists" and fails on every load after every restart.
"""
from __future__ import annotations

import importlib
import io
import wave
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from core.failure import is_corrupt_model_file_message


def _checkpoint_bytes() -> bytes:
    buf = io.BytesIO()
    torch.save({"weights": torch.arange(1000.0)}, buf)
    return buf.getvalue()


GOOD = _checkpoint_bytes()


@pytest.fixture
def watermark():
    return importlib.import_module("services.watermark")


@pytest.fixture
def env(monkeypatch, tmp_path, watermark):
    """A fake audioseal that reads the cache file and "downloads" it if absent."""
    # Exercise ordinary online repair even on offline CI. Only the fake loader
    # below can fetch anything, and its source is an in-memory torch fixture.
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    monkeypatch.setenv("AUDIOSEAL_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(watermark, "_generator", None)
    monkeypatch.setattr(watermark, "_detector", None)
    monkeypatch.setattr(watermark, "_generator_failed_at", None)
    monkeypatch.setattr(watermark, "_prefetched_unused", False)
    monkeypatch.setattr(watermark, "_repaired_cards", set(), raising=False)
    monkeypatch.setattr(watermark, "_audioseal_available", True)
    monkeypatch.setattr(watermark, "is_enabled", lambda: True)
    # The app's own download has its tests in test_watermark_sources.py.
    monkeypatch.setattr(watermark, "_fetch_checkpoint", lambda _card: None)

    paths = {
        card: watermark._audioseal_checkpoint_path(watermark._KNOWN_CHECKPOINTS[card])
        for card in (watermark._GENERATOR_CARD, watermark._DETECTOR_CARD)
    }
    paths[watermark._GENERATOR_CARD].parent.mkdir(parents=True, exist_ok=True)
    state = SimpleNamespace(downloads=[], served=GOOD, online=True)

    class Model:
        def eval(self):
            return self

        def __call__(self, audio, **kwargs):
            return audio.clone()

        def detect_watermark(self, audio, **kwargs):
            return 0.9, torch.tensor(watermark.OMNI_MESSAGE)

    def load(card, *, nbits=None):
        if card not in paths:
            assert nbits == 16  # Required when loading from a file without the card.
            path = Path(card)
            assert path in paths.values()
        else:
            path = paths[card]
        if not path.exists():
            if not state.online:
                raise OSError("no connection")
            state.downloads.append(card)
            path.write_bytes(state.served)
        torch.load(path, map_location="cpu", weights_only=True)
        return Model()

    fake = types.ModuleType("audioseal")
    fake.AudioSeal = SimpleNamespace(load_generator=load, load_detector=load)
    monkeypatch.setitem(sys.modules, "audioseal", fake)
    monkeypatch.setattr(watermark, "_card_checkpoint", watermark._KNOWN_CHECKPOINTS.__getitem__)
    state.generator = paths[watermark._GENERATOR_CARD]
    state.detector = paths[watermark._DETECTOR_CARD]
    return state


@pytest.mark.parametrize("flag", ["HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"])
@pytest.mark.parametrize("damaged", [False, True])
def test_offline_never_downloads_watermark_models(env, watermark, monkeypatch, flag, damaged):
    monkeypatch.setenv(flag, "1")
    if damaged:
        env.generator.write_bytes(GOOD[:100])
        env.detector.write_bytes(GOOD[:100])

    audio = torch.zeros(1, 2400)
    assert watermark.mark_synthetic(audio, 24000, context="test.offline", force=True) is audio
    assert "error" in watermark.detect_watermark(audio, 24000)
    watermark.prefetch_generator(allow_download=True)

    assert env.downloads == []
    assert not env.generator.exists() and not env.detector.exists()


@pytest.mark.parametrize("reason", ["offline", "cooldown"])
def test_saved_audio_waits_for_generator_before_decoding(env, watermark, monkeypatch, tmp_path, reason):
    from services import audio_io

    if reason == "offline":
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    else:
        watermark._generator_failed_at = watermark.time.monotonic()
    clip = tmp_path / "take.wav"
    clip.write_bytes(b"saved take")
    watermark.remember_unmarked(clip, tmp_path)
    calls = []

    def load(path):
        calls.append("load")
        return torch.zeros(1, 24000), 24000

    monkeypatch.setattr(audio_io, "load_audio", load)
    monkeypatch.setattr(audio_io, "atomic_save_wav", lambda *a, **kw: calls.append("save"))
    watermark.mark_owed_file(clip, tmp_path, context="test.offline")
    assert calls == []
    assert watermark.owes_mark(clip, tmp_path)

    env.generator.write_bytes(GOOD)
    watermark._generator_failed_at = None
    watermark.mark_owed_file(clip, tmp_path, context="test.offline")
    assert calls == ["load", "save"]
    assert env.downloads == []


def test_offline_accepts_newly_cached_models_without_a_cooldown(env, watermark, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "yes")
    watermark.prefetch_generator(allow_download=True)
    assert env.downloads == []

    env.generator.write_bytes(GOOD)
    env.detector.write_bytes(GOOD)
    audio = torch.zeros(1, 2400)
    marked = watermark.mark_synthetic(audio, 24000, context="test.offline")
    assert marked is not audio
    assert watermark.detect_watermark(marked, 24000)["is_omnivoice"]
    assert env.downloads == []


@pytest.mark.parametrize(
    "damaged",
    [GOOD[: len(GOOD) // 2], GOOD[:-1], GOOD[:20], b"", bytes(len(GOOD)), b"<html>blocked</html>"],
    ids=["half", "last-byte", "header", "empty", "zero-filled", "html"],
)
@pytest.mark.parametrize("getter", ["_get_generator", "_get_detector"])
def test_damaged_checkpoint_is_replaced(env, watermark, getter, damaged):
    path = env.generator if getter == "_get_generator" else env.detector
    path.write_bytes(damaged)

    assert getattr(watermark, getter)() is not None
    assert path.read_bytes() == GOOD
    assert len(env.downloads) == 1


def test_only_one_repair_per_process(env, watermark):
    env.served = GOOD[:100]
    env.generator.write_bytes(GOOD[:100])

    with pytest.raises(RuntimeError):
        watermark._get_generator()
    with pytest.raises(watermark._GeneratorLoadDeferred):
        watermark._get_generator()
    watermark._generator_failed_at = None  # cooldown over
    with pytest.raises(RuntimeError):
        watermark._get_generator()

    assert len(env.downloads) == 1
    assert env.generator.exists()


def test_prefetch_discards_without_downloading(env, watermark):
    env.generator.write_bytes(GOOD[:100])

    watermark.prefetch_generator()

    assert env.downloads == [] and not env.generator.exists()
    assert watermark._generator_failed_at is None
    watermark._get_generator()  # the first embed downloads at once
    assert len(env.downloads) == 1


def test_offline_leaves_audio_unchanged(env, watermark):
    env.online = False
    env.generator.write_bytes(GOOD[:100])
    audio = torch.zeros(1, 2400)

    assert watermark.embed_watermark(audio, 24000) is audio
    assert not env.generator.exists()


def test_other_load_errors_keep_the_file(env, watermark, monkeypatch):
    env.generator.write_bytes(GOOD)

    def fail(*args, **kwargs):
        raise MemoryError("out of memory")

    monkeypatch.setattr(torch, "load", fail)
    with pytest.raises(MemoryError):
        watermark._get_generator()
    assert env.generator.read_bytes() == GOOD


def test_link_out_of_the_cache_is_not_touched(env, watermark, tmp_path):
    outside = tmp_path / "users-own.pth"
    outside.write_bytes(GOOD[:100])
    try:
        env.generator.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks need extra rights on this host")

    with pytest.raises(RuntimeError):
        watermark._get_generator()
    assert env.generator.is_symlink() and outside.read_bytes() == GOOD[:100]


def test_local_file_from_the_card_is_not_touched(env, watermark, monkeypatch, tmp_path):
    env.generator.write_bytes(GOOD[:100])
    monkeypatch.setattr(watermark, "_card_checkpoint", lambda card: str(env.generator))

    with pytest.raises(RuntimeError):
        watermark._get_generator()
    assert env.generator.exists()


def test_file_held_open_keeps_the_load_error(env, watermark, monkeypatch):
    env.generator.write_bytes(GOOD[:100])

    def locked(self, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(type(env.generator), "unlink", locked)
    with pytest.raises(RuntimeError, match="PytorchStreamReader"):
        watermark._get_generator()
    assert env.downloads == []


def test_two_threads_repair_once(env, watermark):
    env.generator.write_bytes(GOOD[:100])
    results: list = []
    threads = [
        threading.Thread(target=lambda: results.append(watermark._get_generator()))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 2 and results[0] is results[1]
    assert len(env.downloads) == 1


def test_cut_off_torch_checkpoint_is_classified_corrupt():
    assert is_corrupt_model_file_message(
        "PytorchStreamReader failed reading zip archive: failed finding central directory"
    )


@pytest.mark.parametrize("fails", [True, False])
def test_persona_preview_claims_a_mark_only_when_embedded(monkeypatch, watermark, fails):
    persona = importlib.import_module("services.persona_bundle")
    audio_io = importlib.import_module("services.audio_io")
    monkeypatch.setattr(watermark, "_audioseal_available", True)
    monkeypatch.setattr(persona, "_resolve_voice_file", lambda name: name)
    monkeypatch.setattr(audio_io, "load_audio", lambda path: (torch.zeros(1, 2400), 24000))
    embed = (lambda wav, sr: wav) if fails else (lambda wav, sr: wav.clone())

    _, watermarked, _ = persona._generate_preview({"ref_audio_path": "ref.wav"}, embed)

    assert watermarked is not fails


def test_chapter_whose_mark_failed_is_marked_from_cache(monkeypatch, tmp_path, watermark):
    audiobook = importlib.import_module("api.routers.audiobook")
    script = importlib.import_module("services.audiobook")
    audio_io = importlib.import_module("services.audio_io")
    works = [False]
    monkeypatch.setattr(watermark, "will_mark", lambda: True)
    monkeypatch.setattr(watermark, "_generator", object())  # The fake embedder is already loaded.
    monkeypatch.setattr(
        watermark, "mark_synthetic", lambda audio, sr, **kw: audio + 0.02 if works[0] else audio
    )
    synthesized = []

    def synth(text, voice_id, speed=None):
        synthesized.append(text)
        return torch.full((1, 24000), 0.1)

    def render():
        chapter = script.Chapter(
            title="One", spans=[script.Span(voice_id=None, text="Hello.", pause_ms_after=0)]
        )
        path, _, cached, _ = audiobook._render_chapter_cached(
            chapter, synth, 24000, "engine", lambda voice: {}, str(tmp_path)
        )
        return path, cached, float(audio_io.load_audio(path)[0].max())

    first, _, level = render()
    assert level == pytest.approx(0.1, abs=0.002)
    assert render()[2] == pytest.approx(0.1, abs=0.002)  # still broken

    works[0] = True
    for _ in range(2):  # marked once, then served as is
        path, cached, level = render()
        assert (path, cached) == (first, True)
        assert level == pytest.approx(0.12, abs=0.002)
    assert len(synthesized) == 1


@pytest.mark.asyncio
async def test_detect_route_does_not_return_a_negative_for_an_unavailable_detector(monkeypatch):
    from fastapi import HTTPException, UploadFile
    from api.routers import watermark as route
    from services import audio_io

    monkeypatch.setattr(route, "_check_available", lambda: True)
    monkeypatch.setattr(audio_io, "load_audio", lambda _: (torch.zeros(1, 8), 24000))
    verdict = {"is_watermarked": False, "confidence": 0}
    monkeypatch.setattr(route, "detect_watermark", lambda *_: verdict)

    def clip():
        content = io.BytesIO()
        with wave.open(content, "wb") as sound:
            sound.setparams((1, 2, 24000, 0, "NONE", ""))
            sound.writeframes(bytes(4800))
        content.seek(0)
        return UploadFile(file=content, filename="clip.wav")

    assert await route.detect_audio_watermark(clip()) == verdict
    verdict["error"] = "private cache path"
    with pytest.raises(HTTPException) as exc:
        await route.detect_audio_watermark(clip())
    assert exc.value.status_code == 503
    assert "private cache path" not in exc.value.detail


def test_detection_result_does_not_contain_exception_details(monkeypatch, watermark):
    def unavailable():
        raise RuntimeError("private cache path")

    monkeypatch.setattr(watermark, "_check_available", lambda: True)
    monkeypatch.setattr(watermark, "_get_detector", unavailable)
    result = watermark.detect_watermark(torch.zeros(1, 2400), 24000)
    assert result["error"] and "private cache path" not in result["error"]
