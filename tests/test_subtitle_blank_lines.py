"""A blank line inside a dub line must not end its subtitle cue.

Players end a cue at the first blank line, so everything after it was missing
from the screen; ffmpeg also stops reading a WebVTT file there. The transcript
editor accepts blank lines, for example in pasted text.
"""
from __future__ import annotations

import asyncio
import io
import os
import time
import uuid

import pytest
from fastapi import UploadFile

os.environ.setdefault("OMNIVOICE_MODEL", "test")

_TEXTS = ["First part.\n\nSecond part.", "One.\r\n\r\nTwo.\n \t\n\n1984", "\n\n", "Two\n  lines", "End."]
_SHOWN = ["First part.\nSecond part.", "One.\nTwo.\n1984", "Two\n  lines", "End."]


def _cues(body: str) -> list[str]:
    """Each cue's text the way a player reads it: up to the first blank line."""
    lines = body.split("\n")
    return [
        "\n".join(lines[i + 1:lines.index("", i)])
        for i, line in enumerate(lines) if " --> " in line
    ]


@pytest.fixture()
def dub_job():
    from services.dub_pipeline import _dub_jobs

    job_id = str(uuid.uuid4())[:8]
    _dub_jobs[job_id] = {
        "video_path": "/nonexistent/original.mp4", "duration": 10.0, "filename": "clip.mp4",
        "segments": [
            {"id": i, "start": float(i), "end": i + 1.0, "text": text, "text_original": "Uno.\n\nDos."}
            for i, text in enumerate(_TEXTS) if text.strip()
        ],
    }
    yield job_id
    _dub_jobs.pop(job_id, None)


def _get(path: str, **params):
    from fastapi.testclient import TestClient
    from main import app

    response = TestClient(app, client=("127.0.0.1", 50000)).get(path, params=params)
    assert response.status_code == 200
    return response.text


@pytest.mark.parametrize("kind", ["srt", "vtt"])
def test_dub_subtitles_keep_the_text_after_a_blank_line(dub_job, kind):
    assert _cues(_get(f"/dub/{kind}/{dub_job}")) == _SHOWN


@pytest.mark.parametrize("kind", ["srt", "vtt"])
def test_dual_subtitles_keep_both_languages(dub_job, kind):
    cues = _cues(_get(f"/dub/{kind}/{dub_job}", dual="true"))
    assert cues == [f"{shown}\n<i>Uno.\nDos.</i>" for shown in _SHOWN]


def test_burned_in_subtitles_keep_the_text_after_a_blank_line(dub_job, tmp_path):
    from api.routers.dub_export import _write_burn_srt
    from services.dub_pipeline import _dub_jobs

    path = _write_burn_srt(_dub_jobs[dub_job], str(tmp_path), "stamp", dual=False)
    with open(path, encoding="utf-8") as file:
        assert _cues(file.read()) == _SHOWN


@pytest.mark.parametrize("imported, srt, vtt", [
    ("1\n00:00:01,000 --> 00:00:02,000\n<i>One</i>\n{\\an8}Two\n", "<i>One</i>\n{\\an8}Two", "<i>One</i>\nTwo"),
    # The reference is a line break in the text, but not in the cue.
    ("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<i>One&#13;Two</i>\n", "One\nTwo", "<i>One&#13;Two</i>"),
])
def test_an_unchanged_imported_cue_still_exports_its_markup(imported, srt, vtt):
    from services.dub_pipeline import _dub_jobs
    from services.srt_parser import parse_srt

    job_id = str(uuid.uuid4())[:8]
    _dub_jobs[job_id] = {"filename": "clip.mp4", "segments": parse_srt(imported).segments}
    try:
        assert _cues(_get(f"/dub/srt/{job_id}")) == [srt]
        assert _cues(_get(f"/dub/vtt/{job_id}")) == [vtt]
    finally:
        _dub_jobs.pop(job_id, None)


@pytest.mark.parametrize("kind", ["srt", "vtt"])
def test_openai_compat_transcription_keeps_the_text_after_a_blank_line(monkeypatch, kind):
    from api.routers import openai_compat
    from services import asr_backend

    async def fake_guarded(executor, fn, **kwargs):
        segments = [{"start": float(i), "end": i + 1.0, "text": text}
                    for i, text in enumerate(_TEXTS) if text.strip()]
        return {"segments": segments, "language": "en"}

    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda: None)
    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", fake_guarded)
    response = asyncio.run(openai_compat.create_transcription(
        file=UploadFile(file=io.BytesIO(b"RIFF"), filename="clip.wav"), model="whisper-1",
        language=None, prompt=None, response_format=kind, temperature=None,
    ))
    assert _cues(response.body.decode("utf-8")) == _SHOWN


def test_blank_lines_are_dropped_in_linear_time():
    from services.srt_parser import drop_blank_lines

    assert drop_blank_lines(None) == drop_blank_lines(" \n\n ") == ""
    started = time.perf_counter()
    assert drop_blank_lines("a" + "\n \t" * 500_000 + "\nb") == "a\nb"
    assert time.perf_counter() - started < 5
