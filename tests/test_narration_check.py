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
