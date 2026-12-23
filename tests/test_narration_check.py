"""Local-only narration review with a single optional second take."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest



@pytest.mark.parametrize("heard", ["go now", "go go home now", "go home 4", ""])
def test_check_only_keeps_audio_and_reports_timestamp(heard):
    from services.narration_check import NarrationCheck
    check = NarrationCheck(100, retake=False)
    check._listen = Mock(return_value=heard)
    first = SimpleNamespace(shape=(1, 100))
    retry = Mock()
    assert check.review("go home now", first, retry, start_s=2.5) is first
    retry.assert_not_called()
    assert check.report["examples"] == [
        {"expected": "go home now", "heard": heard, "start_s": 2.5}
    ]


@pytest.mark.parametrize("second", ["go now", "try again", "", RuntimeError("failed")])
def test_ties_worse_empty_or_failed_second_take_preserve_first(second):
    from services.narration_check import NarrationCheck
    check = NarrationCheck(100, retake=True)
    check._listen = Mock(side_effect=["go home", second])
    first = SimpleNamespace(shape=(100,))
    retry = Mock(return_value=SimpleNamespace(shape=(100,)))
    assert check.review("go home now", first, retry) is first
    retry.assert_called_once_with()
    assert check.report["flagged"] == 1
    assert check.report["replaced"] == 0


def test_partial_improvement_still_needs_review():
    from services.narration_check import NarrationCheck
    check = NarrationCheck(100, retake=True)
    check._listen = Mock(side_effect=["go", "go home"])
    candidate = SimpleNamespace(shape=(100,))
    assert (
        check.review("go home now", SimpleNamespace(shape=(100,)), lambda: candidate)
        is candidate
    )
    assert check.report["replaced"] == check.report["flagged"] == 1
    assert check.report["examples"][0]["heard"] == "go home"


@pytest.mark.parametrize("remote", [True, False])
def test_unavailable_recognizer_skips_remaining_passages(monkeypatch, remote):
    from services.narration_check import NarrationCheck
    from services import asr_backend
    check = NarrationCheck(100, retake=True)
    monkeypatch.setattr(
        asr_backend,
        "active_backend_id",
        lambda: "openai-compat-asr" if remote else "whisper",
    )
    load = Mock(side_effect=RuntimeError("not installed"))
    monkeypatch.setattr(asr_backend, "load_active_asr_backend", load)
    for _ in range(2):
        first = SimpleNamespace(shape=(100,))
        assert check.review("hello", first, None) is first
    if remote:
        load.assert_not_called()
    else:
        load.assert_called_once_with(require_installed=True, warm=True)
    assert check.report["skipped"] == 2


def test_bounds_and_cancellation():
    from services.narration_check import NarrationCheck
    from services.audiobook import ChapterRenderCancelled
    check = NarrationCheck(100, retake=True)
    check._listen = Mock(return_value="wrong")
    check.review("hello", SimpleNamespace(shape=(12001,)), None)
    check.review("a" * 2049, SimpleNamespace(shape=(100,)), None)
    check._listen.assert_not_called()
    with pytest.raises(ChapterRenderCancelled):
        check.review(
            "hello",
            SimpleNamespace(shape=(100,)),
            Mock(side_effect=ChapterRenderCancelled()),
        )


def test_snippet_shows_the_change_near_the_end_of_a_long_passage():
    from services.narration_check import NarrationCheck
    check = NarrationCheck(100, retake=False)
    intro = "We are ready. " * 25
    check._listen = Mock(return_value=intro.lower() + "Go at 15.")
    check.review(intro + "Go at 50.", SimpleNamespace(shape=(100,)), None)
    example = check.report["examples"][0]
    assert "50" in example["expected"] and "15" in example["heard"]


@pytest.mark.parametrize("engine", ["moonshine", "nemo-parakeet", "funasr"])
def test_optional_engines_require_local_files_for_narration(engine, tmp_path, monkeypatch):
    from services import asr_backend
    from api.routers.dictation import dictation_readiness

    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: engine)
    cls = asr_backend._REGISTRY[engine]
    monkeypatch.setattr(cls, "is_available", classmethod(lambda cls: (True, "ready")))
    if engine == "moonshine":
        import importlib.util
        original = importlib.util.find_spec
        monkeypatch.setattr(importlib.util, "find_spec",
                            lambda name: True if name == "moonshine_onnx" else original(name))
    monkeypatch.setenv("ASR_MODEL_MOONSHINE", str(tmp_path / "base"))
    monkeypatch.setenv("ASR_MODEL_NEMO", str(tmp_path / "model.nemo"))
    for name in ("ASR_MODEL_FUNASR", "ASR_FUNASR_VAD", "ASR_FUNASR_SPK"):
        monkeypatch.setenv(name, str(tmp_path / name))
    assert not dictation_readiness(purpose="narration")["ready"]
    for name in ("base/encoder_model.onnx", "base/decoder_model_merged.onnx", "model.nemo",
                 "ASR_MODEL_FUNASR/model.pt", "ASR_FUNASR_VAD/model.pt", "ASR_FUNASR_SPK/model.pt"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"fixture")
    assert dictation_readiness(purpose="narration")["ready"]
    assert asr_backend.asr_model_missing_error(backend_id=engine, require_installed=True) is None


def test_missing_optional_recognizer_does_not_suggest_whisper_cpp():
    from services import asr_backend
    from services.asr_backend import asr_model_missing_detail

    detail = asr_model_missing_detail({"reason": "manual_install", "missing_repo_id": "funasr"})
    assert "WHISPER_CPP" not in detail
    assert "funasr" in detail


def test_snapshot_disappearing_after_preflight_never_loads_by_name(monkeypatch):
    from services import asr_backend
    from services.narration_check import NarrationCheck
    from api.routers.setup import models

    monkeypatch.setattr(models, "installed_snapshot_path", lambda repo: None)
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "faster-whisper")
    calls = []

    def load(**kw):
        calls.append(asr_backend._local_model_source("base"))
        raise RuntimeError("would load by name")

    monkeypatch.setattr(asr_backend, "load_active_asr_backend", load)
    check = NarrationCheck(100, retake=False)
    audio = SimpleNamespace(shape=(1, 100))
    assert check.review("Hello", audio, Mock()) is audio
    assert check.report["skipped"] == 1
    assert calls == []
    assert asr_backend._local_model_source("base") == "base"


def test_funasr_tokenizer_uses_only_local_files(tmp_path):
    from services import asr_backend

    folder = str(tmp_path)
    backend = SimpleNamespace(id="funasr", _model_name=folder, _vad_model=folder, _spk_model="")
    (tmp_path / "model.pt").write_bytes(b"data")
    config = tmp_path / "config.yaml"
    for source, allowed in [("external/repo", False), (folder, True)]:
        (tmp_path / "tokenizer.json").write_text("{}")
        config.write_text(f"tokenizer: HuggingfaceTokenizer\ntokenizer_conf:\n  init_param_path: '{source}'\n")
        assert asr_backend._bind_installed_asr(backend) is allowed


@pytest.mark.parametrize("on_retry", [False, True])
def test_cancellation_propagates_from_either_pass(on_retry):
    from services.inference_cancellation import InferenceCancelled
    from services.narration_check import NarrationCheck

    check = NarrationCheck(100, retake=True)
    check._listen = Mock(side_effect=(["wrong"] if on_retry else []) + [InferenceCancelled()])
    audio = SimpleNamespace(shape=(1, 100))
    with pytest.raises(InferenceCancelled):
        check.review("hello", audio, lambda: audio)


def test_custom_cached_recognizer_uses_snapshot_path(monkeypatch, tmp_path):
    from services import asr_backend
    from services import model_catalogue as models
    monkeypatch.setattr(models, "_snapshot_dirs", lambda repo: [str(tmp_path)])
    monkeypatch.setattr(models, "snapshot_is_complete", lambda meta, path: True)
    with asr_backend.local_sources_only():
        assert asr_backend._local_model_source("my-org/custom") == str(tmp_path)


def test_local_whisper_load_requires_tokenizer(tmp_path):
    from services import asr_backend

    (tmp_path / "model.bin").write_bytes(b"weights")
    with asr_backend.local_sources_only():
        with pytest.raises(FileNotFoundError):
            asr_backend._whisper_source(str(tmp_path))
        (tmp_path / "tokenizer.json").write_text("{}")
        assert asr_backend._whisper_source(str(tmp_path)) == str(tmp_path)


def test_funasr_follows_configuration_metadata(tmp_path):
    from services import asr_backend

    folder = str(tmp_path)
    backend = SimpleNamespace(id="funasr", _model_name=folder, _vad_model=folder, _spk_model="")
    (tmp_path / "model.pt").write_bytes(b"weights")
    (tmp_path / "configuration.json").write_text('{"file_path_metas":{"config":"other.yaml"}}')
    (tmp_path / "other.yaml").write_text(
        "tokenizer: [HuggingfaceTokenizer]\ntokenizer_conf: [{init_param_path: remote/model}]\n"
    )
    assert not asr_backend._bind_installed_asr(backend)


def test_voice_pitch_review_is_per_delivery_and_never_auto_replaces():
    import numpy as np
    import torch

    from services.narration_check import NarrationCheck

    check = NarrationCheck(16000, retake=True)
    check._listen = Mock(return_value="same words")
    retry = Mock()

    def passage(hz, voice="a", speed=None, emotion=None):
        t = np.arange(32000) / 16000
        audio = torch.tensor(0.2 * np.sin(2 * np.pi * t * hz), dtype=torch.float32)[None, :]
        assert check.review(
            "same words", audio, retry, start_s=4.2, delivery=(voice, speed, emotion)
        ) is audio

    for pitch in [115, 120, 125]:
        passage(pitch)
    passage(0)
    passage(130)
    passage(190, voice="b")
    passage(190, speed=1.4)
    passage(190, emotion="excited")
    assert check.report["flagged"] == 0
    passage(190, speed=1.0)
    assert check.report["flagged"] == 1
    item = check.report["examples"][0]
    assert item["start_s"] == 4.2
    assert item["pitch_hz"] == pytest.approx([120, 190], abs=3)
    assert item["expected"] == item["heard"] == "same words"
    retry.assert_not_called()


def test_pitch_review_offers_a_manual_take_only(monkeypatch):
    import torch

    from services.narration_check import NarrationCheck

    takes = Mock(key="chapter")
    takes.save.return_value = "a" * 64
    check = NarrationCheck(16000, retake=False, takes=takes)
    check._listen = Mock(return_value="same words")
    monkeypatch.setattr(check, "_pitch_change", lambda *_: [120, 190])
    first = torch.zeros(16000)
    alternative = torch.ones(16000)
    assert check.review("same words", first, lambda: alternative) is first
    takes.save.assert_called_once_with(0, alternative)
    assert check.report["examples"][0]["take"] == "a" * 64
    assert check.report["replaced"] == 0


@pytest.mark.parametrize("seconds", [9, 123])
def test_pitch_change_inside_one_span_keeps_take_identity(seconds):
    import torch
    from services.narration_check import NarrationCheck

    rate = 16000
    t = torch.arange(rate * seconds, dtype=torch.float64) / rate
    frequency = torch.where(t < seconds - 3, 120, 190)
    audio = (0.2 * torch.sin(2 * torch.pi * t * frequency)).float()[None, :]
    takes = Mock(key="chapter")
    takes.save.return_value = "a" * 64
    check = NarrationCheck(rate, retake=False, takes=takes)
    check._listen = Mock(return_value="words")
    retry = Mock(return_value=audio)
    assert check.review("words", audio, retry, start_s=1.25) is audio
    assert check.index == 0
    assert check.report["flagged"] == 1
    example = check.report["examples"][0]
    assert example["pitch_hz"] == pytest.approx([120, 190], abs=3)
    assert example["start_s"] == seconds - 3 + 1.25
    if seconds > 120:
        retry.assert_not_called()
        check._listen.assert_not_called()
        assert check.report["skipped"] == 1
    else:
        takes.save.assert_called_once_with(0, audio)
        assert example["span"] == 0


def _speech():
    import torch
    return 0.15 * torch.sin(torch.arange(48000) * 0.06)


@pytest.mark.parametrize("defect", ["clipping", "silence"])
def test_audio_defect_only_retakes_bad_span(defect):
    import torch
    from services.narration_check import NarrationCheck

    clean = _speech()
    bad = clean.clone()
    bad[8000:40800] = 1 if defect == "clipping" else 0
    check = NarrationCheck(16000, retake=True)
    check._listen = Mock(return_value="hello")
    retry = Mock(return_value=clean)
    assert check.review("hello", clean, retry) is clean
    assert check.review("hello", bad, retry) is clean
    retry.assert_called_once()
    assert check.report["quality"] == 100
    assert check.report["replaced"] == 1
    assert check.report["flagged"] == 0

    check = NarrationCheck(16000, retake=False)
    check._listen = Mock(return_value="hello")
    assert check.review("hello", bad, retry, start_s=10) is bad
    assert check.report["quality"] < 100
    assert check.report["examples"][0]["issues"] == [defect]
    assert check.report["examples"][0]["start_s"] == 10.5
    padded = torch.cat([torch.zeros(40000), clean, torch.zeros(40000)])
    check.review("hello", padded, retry)
    assert check.report["flagged"] == 1


def test_better_words_do_not_win_with_new_clipping():
    from services.narration_check import NarrationCheck

    check = NarrationCheck(16000, retake=True)
    check._listen = Mock(side_effect=["good", "good day"])
    first = _speech()
    assert check.review("good day", first, lambda: first * 20) is first


@pytest.mark.parametrize("similarity,chosen", [(0.65, True), (None, False), (0.04, False)])
def test_voice_retry_requires_verified_improvement(similarity, chosen):
    from services.narration_check import NarrationCheck

    check = NarrationCheck(16000, retake=True, reference=lambda voice: "ref.wav")
    check._listen = Mock(return_value="hello")
    check.speaker.compare = Mock(side_effect=[0.02, similarity])
    first, second = _speech(), _speech()
    retry = Mock(return_value=second)
    assert check.review("hello", first, retry) is (second if chosen else first)
    retry.assert_called_once()
    assert check.report["voice_checked"] == 1
    if not chosen:
        assert check.report["examples"][0]["issues"] == ["voice"]


def test_voice_comparison_caches_reference_per_speaker(tmp_path, monkeypatch):
    import soundfile as sf
    import torch
    from services import speech_quality

    ref = tmp_path / "ref.wav"
    sf.write(ref, _speech().numpy(), 16000)
    resolve = Mock(return_value=str(ref))
    model = Mock(side_effect=[torch.tensor([[float(i), 1.]]) for i in [0, 0, 10, 0, 1]])
    monkeypatch.setattr(speech_quality, "_load_speaker", lambda: model)
    checker = speech_quality.SpeakerCheck(resolve)
    assert checker.compare("one", _speech(), 16000) == pytest.approx(1)
    assert checker.compare("one", _speech(), 16000) < 0.15
    assert checker.compare("two", _speech(), 16000) == pytest.approx(2 ** -.5)
    assert resolve.call_count == 2
    assert checker.compare("two", _speech()[:500], 16000) is None


def _rewrite_reference(path, content):
    import os

    # These mock encodes can finish inside a single filesystem clock tick.
    # Give same-size edits a distinct revision without sleeping.
    previous = path.stat()
    path.write_bytes(content)
    os.utime(path, (previous.st_atime, previous.st_mtime + 2))


@pytest.mark.parametrize("peer", [False, True])
def test_speaker_reference_rewrite_refreshes_cached_vector(tmp_path, monkeypatch, peer):
    import torch
    from pathlib import Path
    from services.speech_quality import SpeakerCheck

    first = tmp_path / "first.wav"
    other = tmp_path / "other.wav"
    first.write_bytes(b"a")
    other.write_bytes(b"b")
    vectors = {b"a": torch.tensor([1., 0.]), b"b": torch.tensor([0., 1.])}
    target = Mock(side_effect=lambda path: vectors[Path(path).read_bytes()])
    monkeypatch.setattr(SpeakerCheck, "_target", target)
    monkeypatch.setattr(SpeakerCheck, "_encode", lambda *_: vectors[b"b"])
    resolve = Mock(return_value=str(first))
    checker = SpeakerCheck(resolve, peers=(str(other),) if peer else ())
    checker.model = object()
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0)
    assert checker.conflict == peer
    assert target.call_count == (2 if peer else 1)

    # A chapter fork keeps unchanged anchors without accumulating a vector
    # per revision. A same-path edit still invalidates the appropriate anchor.
    checker = checker.fork(resolve)
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0)
    assert target.call_count == (2 if peer else 1)
    changed = other if peer else first
    _rewrite_reference(changed, b"a" if peer else b"b")
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0 if peer else 1)
    assert not checker.conflict
    assert target.call_count == (3 if peer else 2)
    changed.unlink()
    if peer:
        assert checker.compare("one", _speech(), 16000) == pytest.approx(0)
    else:
        assert checker.compare("one", _speech(), 16000) is None
    assert not checker.conflict
    assert target.call_count == (3 if peer else 2)
    changed.write_bytes(b"b")
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0 if peer else 1)
    assert checker.conflict == peer
    assert target.call_count == (4 if peer else 3)
    assert len(checker.targets) == len(checker.target_files) == 1
    assert len(checker.peer_targets) == len(checker.peer_files) == int(peer)
    assert resolve.call_count == 1


def test_speaker_reference_changed_during_encoding_is_discarded(tmp_path, monkeypatch):
    import torch
    from services.speech_quality import SpeakerCheck

    path = tmp_path / "ref.wav"
    path.write_bytes(b"old")
    checker = SpeakerCheck(lambda _: str(path))
    checker.model = object()
    old = torch.tensor([1., 0.])
    new = torch.tensor([0., 1.])

    def target(_path):
        if path.read_bytes() == b"old":
            path.write_bytes(b"new reference")
            return old
        return new

    monkeypatch.setattr(checker, "_target", target)
    monkeypatch.setattr(checker, "_encode", lambda *_: new)
    assert checker.compare("one", _speech(), 16000) is None
    assert checker.compare("one", _speech(), 16000) == pytest.approx(1)


@pytest.mark.parametrize("peer", [False, True])
@pytest.mark.parametrize("no_vector", [False, True])
def test_speaker_reference_refresh_retries_transient_decode_error(tmp_path, monkeypatch, peer, no_vector):
    import torch
    from pathlib import Path
    from services.speech_quality import SpeakerCheck

    first, other = tmp_path / "first.wav", tmp_path / "peer.wav"
    first.write_bytes(b"a")
    other.write_bytes(b"a")
    changed = other if peer else first
    a, b = torch.tensor([1., 0.]), torch.tensor([0., 1.])
    failed = False

    def target(path):
        nonlocal failed
        if Path(path).read_bytes() == b"new":
            if not failed:
                failed = True
                if no_vector:
                    return None
                raise RuntimeError("temporary decoder failure")
            return b
        return a

    checker = SpeakerCheck(lambda _: str(first), peers=(str(other),) if peer else ())
    checker.model = object()
    monkeypatch.setattr(checker, "_target", target)
    monkeypatch.setattr(checker, "_encode", lambda *_: b)
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0)
    assert not checker.conflict
    changed.write_bytes(b"new")
    failed_score = checker.compare("one", _speech(), 16000)
    if peer:
        assert failed_score == pytest.approx(0)
    else:
        assert failed_score is None
    assert not checker.conflict
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0 if peer else 1)
    assert checker.conflict == peer


@pytest.mark.parametrize("peer", [False, True])
def test_speaker_reference_changed_during_scoring_discards_score_and_conflict(tmp_path, monkeypatch, peer):
    import torch
    from pathlib import Path
    from services.speech_quality import SpeakerCheck

    first, other = tmp_path / "first.wav", tmp_path / "peer.wav"
    first.write_bytes(b"a")
    other.write_bytes(b"b")
    vectors = {b"a": torch.tensor([1., 0.]), b"b": torch.tensor([0., 1.])}
    changed = other if peer else first
    checker = SpeakerCheck(lambda _: str(first), peers=(str(other),))
    checker.model = object()
    monkeypatch.setattr(checker, "_target", lambda path: vectors[Path(path).read_bytes()])

    def encode(*_):
        _rewrite_reference(changed, b"a" if peer else b"b")
        return vectors[b"b"]

    monkeypatch.setattr(checker, "_encode", encode)
    assert checker.compare("one", _speech(), 16000) is None
    assert not checker.conflict
    assert checker.offset == 0
    monkeypatch.setattr(checker, "_encode", lambda *_: vectors[b"b"])
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0 if peer else 1)
    assert not checker.conflict


@pytest.mark.parametrize("suffix,codec", [("webm", "libopus"), ("m4a", "aac")])
def test_voice_comparison_reads_bounded_recorded_reference(tmp_path, monkeypatch, suffix, codec):
    import subprocess

    import soundfile as sf
    import torch
    from services import speech_quality
    from services.ffmpeg_utils import find_ffmpeg

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("requires installed ffmpeg")
    source = tmp_path / "ref.wav"
    sf.write(source, _speech().repeat(6).numpy(), 16000)
    recording = tmp_path / f"ref.{suffix}"
    encoded = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(source),
         "-c:a", codec, str(recording)],
        capture_output=True, timeout=30,
    )
    if encoded.returncode and b"Unknown encoder" in encoded.stderr:
        pytest.skip(f"{codec} encoder unavailable in installed FFmpeg")
    encoded.check_returncode()
    model = Mock(side_effect=[torch.tensor([[1., 0.]]), torch.tensor([[0., 1.]]),
                              torch.tensor([[1., 0.]])])
    monkeypatch.setattr(speech_quality, "_load_speaker", lambda: model)
    resolve = Mock(return_value=str(recording))
    checker = speech_quality.SpeakerCheck(resolve)
    checker._encode = Mock(wraps=checker._encode)

    # A saved recording supports detecting the wrong voice and reusing the
    # reference vector for later lines. The decoder never reads the full 18s.
    assert checker.compare("one", _speech(), 16000) == pytest.approx(0)
    samples, rate = checker._encode.call_args_list[0].args
    assert len(samples) == 15 * rate
    assert checker.compare("one", _speech(), 16000) == pytest.approx(1)
    assert resolve.call_count == 1


def test_timed_take_never_introduces_overflow_or_reseeds_design(monkeypatch):
    from services.narration_check import GenerationReview, NarrationCheck

    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: "wrong")
    original = _speech()
    generate = Mock(side_effect=[original, original.repeat(2), original])
    review = GenerationReview()
    assert review.render("hello", 16000, "ref.wav", 7, 1, generate, slot=4) is original
    assert review.render("hello", 16000, None, 7, 1, generate) is original
    assert generate.call_count == 3
    assert review.summary()["replaced"] == 0


def test_missing_embedding_bundle_is_local_only(monkeypatch, tmp_path):
    import huggingface_hub
    from services.speech_quality import SpeakerCheck

    get = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", get)
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"reference")
    checker = SpeakerCheck(lambda voice: str(ref))
    for voice in ["one", "two"]:
        assert checker.compare(voice, _speech(), 16000) is None
    get.assert_called_once()
    assert get.call_args.kwargs["local_files_only"] is True


def test_speaker_mismatch_uses_later_windows_and_cast_conflict(monkeypatch, tmp_path):
    import torch
    from services.speech_quality import SpeakerCheck, assess

    first, second = tmp_path / "speaker-a.wav", tmp_path / "speaker-b.wav"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    checker = SpeakerCheck(lambda _: str(first), peers=(str(second),))
    # Two orthogonal identities. The late passage also sounds like B despite
    # exceeding the absolute A threshold, which must still count as a mismatch.
    checker._target = Mock(side_effect=[torch.tensor([1., 0.]), torch.tensor([0., 1.])])
    checker._encode = Mock(side_effect=[torch.tensor([1., 0.]), torch.tensor([.3, .954])])
    audio = _speech().repeat(4)
    result = assess(audio, 16000, 0, checker, "a")
    assert result.similarity == pytest.approx(.3)
    assert result.issues == ("voice",)
    assert result.offset == 6


def test_book_checks_reuse_stable_voice_anchors_across_chapters(monkeypatch, tmp_path):
    import torch
    from api.routers.audiobook import _render_chapter_cached
    from services.audiobook import Chapter, Span
    from services.narration_check import NarrationCheck
    from services.speech_quality import SpeakerCheck

    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: "words")
    monkeypatch.setattr(NarrationCheck, "_pitch_change", lambda *_: None)
    monkeypatch.setattr("services.speech_quality._load_speaker", lambda: object())
    good = torch.tensor([1., 0.])
    wrong = torch.tensor([0., 1.])
    encode = Mock(side_effect=[good, good, good, wrong, good])
    monkeypatch.setattr(SpeakerCheck, "_encode", encode)
    resolve = lambda _: {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None}
    context = {}
    synth = Mock(return_value=_speech())
    for index in range(4):
        chapter = Chapter(title=str(index), spans=[Span(voice_id=None, text="words", pause_ms_after=0)])
        _, _, _, stats = _render_chapter_cached(
            chapter, synth, 16000, "eng", resolve, str(tmp_path), verification="retake",
            chapter_index=index, review_context=context,
        )
        assert stats["verification"]["replaced"] == int(index == 3)
    assert synth.call_args.kwargs == {"retake": True}
    assert stats["verification"]["voice_checked"] == 1
    assert stats["verification"]["flagged"] == 0


def test_voice_warning_is_kept_without_recognition():
    from services.narration_check import NarrationCheck

    check = NarrationCheck(16000, retake=True, reference=lambda _: "ref.wav")
    check._listen = Mock(side_effect=RuntimeError("not installed"))
    check.speaker.compare = Mock(return_value=.02)
    retry = Mock()
    check.review("hello", _speech(), retry, start_s=5)
    retry.assert_not_called()
    assert check.report["skipped"] == check.report["voice_checked"] == 1
    assert check.report["examples"] == [{"start_s": 5., "issues": ["voice"]}]


@pytest.mark.parametrize("reference_changed", [True, False])
def test_book_voice_replacement_resets_speaker_and_pitch_anchors(monkeypatch, tmp_path, reference_changed):
    import torch
    from api.routers.audiobook import _render_chapter_cached
    from services.audiobook import Chapter, Span
    from services.narration_check import NarrationCheck
    from services.speech_quality import SpeakerCheck

    old, new = torch.tensor([1., 0.]), torch.tensor([0., 1.])
    current = {"ref_audio": str(tmp_path / "old.wav") if reference_changed else None,
               "ref_text": None, "instruct": None, "seed": 1}
    if reference_changed:
        (tmp_path / "old.wav").write_bytes(b"old reference")
        (tmp_path / "new.wav").write_bytes(b"new reference")
    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: "words")
    monkeypatch.setattr("services.speech_quality._load_speaker", lambda: object())
    target = Mock(side_effect=[old, new])
    monkeypatch.setattr(SpeakerCheck, "_target", target)
    monkeypatch.setattr(SpeakerCheck, "_encode", Mock(side_effect=[old, old, old, new]))
    context = {}
    rate = 16000

    def render(index, hz):
        audio = .2 * torch.sin(2 * torch.pi * hz * torch.arange(2 * rate) / rate)
        chapter = Chapter(title=str(index), spans=[Span(voice_id=None, text="words", pause_ms_after=0)])
        synth = Mock(return_value=audio)
        _, _, _, stats = _render_chapter_cached(
            chapter, synth, rate, "eng", lambda _: current, str(tmp_path),
            verification="check", chapter_index=index, review_context=context,
        )
        return stats["verification"]

    for index in range(3):
        assert render(index, 120)["flagged"] == 0
    assert len(context["previous"].pitches[(None, 1.0, None)]) == 3
    if reference_changed:
        current["ref_audio"] = str(tmp_path / "new.wav")
    else:
        current["seed"] = 2
    report = render(3, 190)
    assert report["flagged"] == 0
    assert len(context["previous"].pitches[(None, 1.0, None)]) == 1
    if reference_changed:
        assert target.call_count == 2
        assert report["voice_checked"] == 1
    else:
        assert target.call_count == 0
        assert len(context["previous"].speaker.observations[None]) == 1


def test_chapter_change_retains_other_cast_anchors_even_if_they_are_absent():
    from services.narration_check import NarrationCheck

    first = NarrationCheck(16000, retake=False, voice_signatures={
        "a": ("eng", None, "voice-a-v1"), "b": ("eng", None, "voice-b-v1"),
    })
    first.speaker.targets.update({"a": "anchor-a", "b": "anchor-b"})
    first.pitches.update({("a", 1.0, None): [10., 10., 10.], ("b", 1.0, None): [12., 12., 12.]})
    second = NarrationCheck(16000, retake=False, previous=first, voice_signatures={
        "a": ("eng", None, "voice-a-v2"),
    })
    assert second.speaker.targets == {"b": "anchor-b"}
    assert second.pitches == {("b", 1.0, None): [12., 12., 12.]}
    assert first.speaker.targets == {"a": "anchor-a", "b": "anchor-b"}
    third = NarrationCheck(16000, retake=False, previous=second, voice_signatures={
        "b": ("eng", None, "voice-b-v1"),
    })
    assert third.speaker.targets == second.speaker.targets
    assert third.pitches == second.pitches


def test_delivery_annotations_are_not_compared_as_words():
    from services.narration_check import NarrationCheck

    check = NarrationCheck(16000, retake=True)
    check._listen = Mock(return_value="hello [laughs] there see appendix")
    retry = Mock()
    check.review("hello [laughs] there [pause 200ms] [see appendix]", _speech(), retry)
    assert check.report["quality"] == 100
    assert check.report["flagged"] == 0
    retry.assert_not_called()
