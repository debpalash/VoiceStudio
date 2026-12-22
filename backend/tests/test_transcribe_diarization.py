"""`POST /transcribe` identifies speakers on request (accurate mode).

Before this, file transcription never ran diarization — only the dub pipeline
did — so the transcription UI could not label speakers at all.
"""
from __future__ import annotations

import os
import sys
import threading
import time
import types

import pytest

from services import transcript_diarization as td

from .test_asr_request_path_degrades import _client, _tiny_wav, asr  # noqa: F401

pytestmark = pytest.mark.usefixtures("asr_model_installed")


class _Sortformer:
    """Stands in for NativeSortformer: rejects an exact speaker count."""

    def __call__(self, path, *, num_speakers=None, **_kw):
        assert num_speakers is None
        return "sortformer-result"


@pytest.fixture
def fakes(monkeypatch):
    """Inject the heavy collaborators `diarize_segments` imports lazily."""
    state = {"pipeline": None, "error": None, "calls": []}

    def get_pipeline(return_error=False):
        return state["pipeline"], state["error"]

    def assign(segments, diarization):
        # Speaker by midpoint: before 1.0s -> Speaker 1, otherwise Speaker 2.
        for s in segments:
            s["speaker_id"] = "Speaker 1" if (s["start"] + s["end"]) / 2 < 1.0 else "Speaker 2"
        return segments

    for name, attrs in {
        "services.model_manager": {"get_diarization_pipeline": get_pipeline},
        "services.segmentation": {"assign_speakers_from_diarization": assign},
        "services.diarization_native": {"NativeSortformer": _Sortformer},
    }.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    return state


SEGMENTS = [
    {"start": 0.0, "end": 1.0, "text": "hi"},
    {"start": 1.5, "end": 2.5, "text": "hello"},
    {"start": None, "end": None, "text": "untimed"},
]


def test_speaker_hint_is_bounded():
    assert td.parse_speaker_hint("2") == 2
    assert td.parse_speaker_hint(" 3 ") == 3
    assert [td.parse_speaker_hint(v) for v in (None, "", "0", "-1", "99", "two")] == [None] * 6


def test_labels_follow_segments_and_skip_untimed(fakes):
    seen = {}

    def pipeline(path, num_speakers=None):
        seen["hint"] = num_speakers
        return "diar"

    fakes["pipeline"] = pipeline
    labels, error = td.diarize_segments("a.wav", SEGMENTS, num_speakers=2)
    assert (labels, error) == (["Speaker 1", "Speaker 2", None], None)
    assert seen["hint"] == 2


def test_missing_model_degrades_with_its_error_code(fakes):
    fakes["error"] = "MODEL_MISSING"
    labels, error = td.diarize_segments("a.wav", SEGMENTS)
    assert labels == [None, None, None]
    assert error == "MODEL_MISSING"


def test_pipeline_crash_never_raises(fakes):
    def boom(path, **_kw):
        raise RuntimeError("cuda oom")

    fakes["pipeline"] = boom
    assert td.diarize_segments("a.wav", SEGMENTS) == ([None, None, None], "DIARIZATION_FAILED")


def test_sortformer_never_receives_an_exact_count(fakes):
    fakes["pipeline"] = _Sortformer()
    labels, error = td.diarize_segments("a.wav", SEGMENTS, num_speakers=2)
    assert error is None and labels[0] == "Speaker 1"


def test_no_timed_segments_skips_the_model(fakes):
    fakes["pipeline"] = lambda *a, **k: pytest.fail("must not load a model with nothing to label")
    assert td.diarize_segments("a.wav", [SEGMENTS[2]]) == ([None], None)


@pytest.fixture
def transcript(asr, monkeypatch):  # noqa: F811
    """A healthy engine returning two timed segments."""
    monkeypatch.setattr(asr.WhisperXBackend, "ensure_loaded", lambda self: None)
    monkeypatch.setattr(
        asr.WhisperXBackend, "transcribe",
        lambda self, path, **kw: {
            "text": "hi hello",
            "segments": [
                {"text": "hi", "start": 0.0, "end": 1.0},
                {"text": "hello", "start": 1.5, "end": 2.5},
            ],
            "language": "en",
        },
    )


def _post(client, **data):
    return client.post(
        "/transcribe",
        files={"audio": ("a.wav", _tiny_wav(), "audio/wav")},
        data={"mode": "accurate", **data},
    )


def test_accurate_diarize_labels_segments(transcript, monkeypatch):
    monkeypatch.setattr(td, "diarize_segments", lambda *a, **k: (["Speaker 1", "Speaker 2"], None))
    body = _post(_client("api.routers.capture"), diarize="true").json()
    assert [s["speaker"] for s in body["segments"]] == ["Speaker 1", "Speaker 2"]
    assert body["speakers"] == ["Speaker 1", "Speaker 2"]
    assert "diarization_error" not in body


def test_diarize_is_off_unless_requested(transcript, monkeypatch):
    monkeypatch.setattr(td, "diarize_segments", lambda *a, **k: pytest.fail("not requested"))
    body = _post(_client("api.routers.capture")).json()
    assert all("speaker" not in s for s in body["segments"])
    assert "speakers" not in body


def test_diarization_failure_still_returns_the_transcript(transcript, monkeypatch):
    monkeypatch.setattr(td, "diarize_segments", lambda *a, **k: ([None, None], "MODEL_MISSING"))
    r = _post(_client("api.routers.capture"), diarize="true")
    assert r.status_code == 200
    assert r.json()["text"].lower().startswith("hi hello")
    assert r.json()["diarization_error"] == "MODEL_MISSING"
    assert "speakers" not in r.json()


def test_sortformer_receives_the_request_cancellation(fakes):
    """An abandoned request must be able to stop Sortformer's child process."""
    from services.inference_cancellation import InferenceCancellation

    seen = {}

    class Recording(_Sortformer):
        def __call__(self, path, *, cancel_check=None, **_kw):
            seen["check"] = cancel_check
            return "result"

    fakes["pipeline"] = Recording()
    td.diarize_segments("a.wav", SEGMENTS)
    assert seen["check"] is None  # no active request scope, nothing to wire

    cancellation = InferenceCancellation()
    with cancellation.activate():
        td.diarize_segments("a.wav", SEGMENTS)
    assert seen["check"]() is False
    cancellation.cancel()
    assert seen["check"]() is True


def test_timed_out_diarization_keeps_the_upload_until_the_worker_exits(transcript, asr, monkeypatch):
    """The abandoned worker is still reading the file, so it is deleted only once
    the worker exits, not when the request returns."""
    real = asr.run_transcribe_guarded

    async def short_diarization_timeout(executor, fn, **kw):
        if kw.get("what") == "Speaker identification":
            kw["timeout"] = 0.2
        return await real(executor, fn, **kw)

    monkeypatch.setattr(asr, "run_transcribe_guarded", short_diarization_timeout)
    release, seen = threading.Event(), {}

    def stuck(path, *_a, **_k):
        seen["path"] = path
        release.wait(10)
        return [None, None], None

    monkeypatch.setattr(td, "diarize_segments", stuck)
    r = _post(_client("api.routers.capture"), diarize="true")

    assert r.status_code == 200
    assert r.json()["diarization_error"] == "DIARIZATION_TIMEOUT"
    assert os.path.exists(seen["path"])  # worker still running: file must remain
    release.set()
    deadline = time.monotonic() + 5
    while os.path.exists(seen["path"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not os.path.exists(seen["path"])  # and is cleaned up afterwards


def test_an_m4a_upload_is_decoded_to_wav_for_the_pipeline(fakes, tmp_path):
    """#4337: libsndfile cannot open M4A/AAC, so diarizing an M4A upload failed
    even though transcription (which decodes through ffmpeg) succeeded."""
    import shutil
    import subprocess

    import numpy as np
    import soundfile as sf

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is needed to build the M4A fixture")
    wav = tmp_path / "source.wav"
    sf.write(wav, (np.sin(np.linspace(0, 400, 16000)) * 0.2).astype("float32"), 16000)
    m4a = tmp_path / "upload.m4a"
    subprocess.run([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-i", str(wav), "-c:a", "aac", str(m4a)], check=True)
    with pytest.raises(Exception):
        sf.info(str(m4a))  # the precondition: libsndfile cannot read it

    seen = {}

    def pipeline(path, num_speakers=None):
        seen["path"] = path
        seen["readable"] = sf.info(path).samplerate > 0
        return "diar"

    fakes["pipeline"] = pipeline
    labels, error = td.diarize_segments(str(m4a), SEGMENTS)
    assert error is None and labels[0] == "Speaker 1"
    assert seen["path"] != str(m4a) and seen["path"].endswith(".wav")
    assert seen["readable"] is True
    assert not os.path.exists(seen["path"])  # the temporary WAV is removed


def test_pyannote_stops_at_the_next_batch_once_the_request_is_cancelled(fakes):
    """Cancel must stop speaker identification, not let it run to the end (#4900)."""
    from services.inference_cancellation import InferenceCancellation

    batches = []
    cancellation = InferenceCancellation()

    def pyannote(path, *, hook=None, **_kw):
        for batch in range(100):
            batches.append(batch)
            if batch == 2:
                cancellation.cancel()  # the user pressed Cancel mid-run
            hook("embeddings", None, total=100, completed=batch)
        return "finished"

    fakes["pipeline"] = pyannote
    with cancellation.activate():
        labels, error = td.diarize_segments("a.wav", SEGMENTS)
    assert batches == [0, 1, 2]
    assert error == "DIARIZATION_FAILED" and labels == [None, None, None]


def test_pyannote_without_a_cancellation_runs_to_the_end(fakes):
    def pyannote(path, *, hook=None, num_speakers=None, **_kw):
        for batch in range(3):
            hook("segmentation", None, total=3, completed=batch)
        assert num_speakers == 2
        return "finished"

    fakes["pipeline"] = pyannote
    labels, error = td.diarize_segments("a.wav", SEGMENTS, num_speakers=2)
    assert error is None and labels[:2] == ["Speaker 1", "Speaker 2"]
