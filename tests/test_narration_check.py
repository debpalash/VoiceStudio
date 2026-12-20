"""Local-only narration review with a single optional second take."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import asr_backend
from services.audiobook import ChapterRenderCancelled
from services.narration_check import NarrationCheck


@pytest.mark.parametrize("heard", ["go now", "go go home now", "go home 4", ""])
def test_check_only_keeps_audio_and_reports_timestamp(heard):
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
    check = NarrationCheck(100, retake=True)
    check._listen = Mock(side_effect=["go home", second])
    first = SimpleNamespace(shape=(100,))
    retry = Mock(return_value=SimpleNamespace(shape=(100,)))
    assert check.review("go home now", first, retry) is first
    retry.assert_called_once_with()
    assert check.report["flagged"] == 1
    assert check.report["replaced"] == 0


def test_partial_improvement_still_needs_review():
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
    check = NarrationCheck(100, retake=False)
    intro = "We are ready. " * 25
    check._listen = Mock(return_value=intro.lower() + "Go at 15.")
    check.review(intro + "Go at 50.", SimpleNamespace(shape=(100,)), None)
    example = check.report["examples"][0]
    assert "50" in example["expected"] and "15" in example["heard"]
