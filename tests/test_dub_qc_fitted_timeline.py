"""Dub QC scores each line in the window where the dubbed track plays it.

Smart Fit and Stretch Video lay the dubbed audio out on a fitted timeline:
once a line slows the video, every later line starts later in the track than
in the source. The recognized speech is timed on that track, so scoring it
against the original segment times paired lines with their neighbours'
speech and flagged clean lines as drifted.
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest
from fastapi import HTTPException

os.environ.setdefault("OMNIVOICE_MODEL", "test")

TEXTS = {
    "a": "wir sehen uns morgen früh am bahnhof",
    "b": "vergiss bitte deine fahrkarte nicht",
    "c": "der zug fährt pünktlich um acht uhr ab",
}
# Source timeline (seconds).
ORIGINAL = {"a": (0.0, 2.0), "b": (2.2, 4.0), "c": (4.2, 6.0)}
# Where a Smart Fit render placed each line (plan_fit for German speech that
# runs ~1.5x the source slots: every line is slowed, later ones start later).
FITTED = {"a": (0.0, 2.7037), "b": (2.7537, 5.1724), "c": (5.2224, 7.9353)}


@pytest.fixture
def qc_env(tmp_path, monkeypatch):
    from api.routers import dub_export
    from services import asr_backend, dub_pipeline

    job_id = "job-qc-fit"
    job_dir = tmp_path / job_id
    job_dir.mkdir()
    (job_dir / "dubbed_de.wav").write_bytes(b"RIFF")
    job = {
        "id": job_id,
        "dubbed_tracks": {"de": {"path": str(job_dir / "dubbed_de.wav")}},
        "segments": [
            {"id": key, "start": start, "end": end, "text": TEXTS[key]}
            for key, (start, end) in ORIGINAL.items()
        ],
    }
    heard: list[dict] = []

    async def _guarded(_pool, fn, **_kw):
        return fn()

    class _Backend:
        id = "fake-asr"

        def transcribe(self, path, **_kw):
            return {"segments": heard}

    monkeypatch.setattr(dub_export, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(dub_export, "_get_job", lambda jid: job if jid == job_id else None)
    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda: None)
    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", _guarded)
    monkeypatch.setattr(asr_backend, "load_active_asr_backend", lambda: _Backend())
    monkeypatch.setattr(dub_pipeline, "put_job", lambda *a: None)
    monkeypatch.setattr(dub_pipeline, "save_job", lambda *a: None)
    import services.model_manager as model_manager
    monkeypatch.setattr(model_manager, "_get_gpu_pool", lambda: None)
    return {"module": dub_export, "job_id": job_id, "job": job, "heard": heard}


def _hear_at(env, placement):
    env["heard"][:] = [
        {"start": start, "end": end, "text": TEXTS[key]} for key, (start, end) in placement.items()
    ]


def _qc(env, publication=None):
    return asyncio.run(env["module"].dub_qc_pass(
        env["job_id"], lang="de", drift_threshold=0.5, publication=publication,
    ))


def test_smart_fit_track_is_scored_on_its_fitted_cues(qc_env):
    job = qc_env["job"]
    job["dubbed_tracks"]["de"]["timing_strategy"] = "smart_fit"
    job["fit_plans"] = {"de": {
        "plan": [{"orig_start": 0.0, "orig_end": 2.15, "new_start": 0.0, "new_end": 2.7037}],
        "fitted_segments": [
            {"id": key, "start": start, "end": end} for key, (start, end) in FITTED.items()
        ],
    }}
    _hear_at(qc_env, FITTED)

    playback = asyncio.run(qc_env["module"].dub_list_tracks(qc_env["job_id"], playback=True))
    legacy = json.loads(playback.body)["tracks"]["de"]
    assert legacy["revision"].startswith("legacy-")
    assert legacy["cues"] == {key: {"start": a, "end": b} for key, (a, b) in FITTED.items()}
    res = _qc(qc_env, legacy["revision"])

    assert res["flagged_count"] == 0
    assert [s["recognized_text"] for s in res["segments"]] == list(TEXTS.values())
    assert [s["input"] for s in res["segments"]] == [
        {"text": TEXTS[key], "start": start, "end": end} for key, (start, end) in ORIGINAL.items()
    ]
    # Annotations only: the stored source timing is untouched.
    assert [(s["start"], s["end"]) for s in job["segments"]] == list(ORIGINAL.values())


def test_stretch_video_track_is_scored_on_its_stretched_timeline(qc_env):
    job = qc_env["job"]
    job["timing_strategy"] = "stretch_video"
    stretched = {"a": (0.0, 2.7), "b": (2.9, 5.4), "c": (5.6, 8.4)}
    job["video_stretch_plans"] = {"de": {"plan": [
        {"orig_start": ORIGINAL[key][0], "orig_end": ORIGINAL[key][1],
         "new_start": start, "new_end": end}
        for key, (start, end) in stretched.items()
    ]}}
    _hear_at(qc_env, stretched)

    res = _qc(qc_env)

    assert res["flagged_count"] == 0
    assert [s["recognized_text"] for s in res["segments"]] == list(TEXTS.values())


def test_unfitted_track_keeps_original_windows(qc_env):
    # Strict Slot / Concise renders play every line at its source time.
    _hear_at(qc_env, ORIGINAL)
    assert _qc(qc_env)["flagged_count"] == 0

    # An earlier Smart Fit plan cannot move a track rendered in another mode.
    qc_env["job"]["fit_plans"] = {"de": {"plan": [], "fitted_segments": [
        {"id": key, "start": start, "end": end} for key, (start, end) in FITTED.items()
    ]}}
    assert _qc(qc_env)["flagged_count"] == 0

def test_qc_rejects_a_replaced_publication_before_annotating(qc_env, monkeypatch):
    from services import asr_backend

    job = qc_env["job"]
    track = job["dubbed_tracks"]["de"]
    track["publication"] = "expected"
    _hear_at(qc_env, ORIGINAL)

    async def replace_during_transcription(_pool, fn, **_kw):
        result = fn()
        track["publication"] = "replacement"
        return result

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", replace_during_transcription)
    with pytest.raises(HTTPException) as initial:
        _qc(qc_env, "stale")
    assert initial.value.status_code == 409
    assert track["publication"] == "expected"
    with pytest.raises(HTTPException) as superseded:
        _qc(qc_env, "expected")
    assert superseded.value.status_code == 409
    assert track["publication"] == "replacement"
    assert all("qc_drift" not in segment for segment in job["segments"])


def test_qc_scores_published_cues_after_the_working_script_changes(qc_env):
    job = qc_env["job"]
    track = job["dubbed_tracks"]["de"]
    track["publication"] = "published"
    track["qc_inputs"] = {
        key: {"text": TEXTS[key], "start": start, "end": end}
        for key, (start, end) in ORIGINAL.items()
    }
    track["playback_cues"] = {key: {"start": start, "end": end} for key, (start, end) in FITTED.items()}
    job["segments"][0]["text"] = "New script"
    job["segments"].reverse()
    _hear_at(qc_env, FITTED)

    result = _qc(qc_env, "published")

    assert result["flagged_count"] == 0
    assert [row["input"]["text"] for row in result["segments"]] == list(TEXTS.values())
    assert "qc_drift" not in next(row for row in job["segments"] if row["id"] == "a")
    assert next(row for row in job["segments"] if row["id"] == "b")["qc_recognized"] == TEXTS["b"]


def test_legacy_playback_keeps_the_track_source_timing(qc_env):
    job = qc_env["job"]
    track = job["dubbed_tracks"]["de"]
    job["seg_order_by_lang"] = {"de": list(ORIGINAL)}
    track["source_segments"] = [{"start": start, "end": end} for start, end in ORIGINAL.values()]
    job["segments"][0].update(start=10.0, end=12.0)
    job["segments"].reverse()
    result = asyncio.run(qc_env["module"].dub_list_tracks(qc_env["job_id"], playback=True))
    assert json.loads(result.body)["tracks"]["de"]["cues"] == {
        key: {"start": start, "end": end} for key, (start, end) in ORIGINAL.items()
    }


def test_qc_annotates_the_current_matching_rows_after_script_replacement(qc_env, monkeypatch):
    from services import asr_backend

    old_rows = qc_env["job"]["segments"]
    _hear_at(qc_env, ORIGINAL)

    async def replace_while_transcribing(_pool, fn, **_kw):
        result = fn()
        qc_env["job"]["segments"] = [
            dict(old_rows[1]),
            dict(old_rows[0], text="Edited during verification"),
            dict(old_rows[2]),
        ]
        return result

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", replace_while_transcribing)
    assert _qc(qc_env)["flagged_count"] == 0
    assert all("qc_drift" not in row for row in old_rows)
    assert "qc_drift" not in qc_env["job"]["segments"][1]
    assert qc_env["job"]["segments"][0]["qc_recognized"] == TEXTS["b"]


def test_qc_does_not_write_to_another_tracks_working_script(qc_env, monkeypatch):
    from services import asr_backend

    job = qc_env["job"]
    job["language_code"] = "de"
    track = job["dubbed_tracks"]["de"]
    track["publication"] = "published"
    track["qc_inputs"] = {
        key: {"text": TEXTS[key], "start": start, "end": end}
        for key, (start, end) in ORIGINAL.items()
    }
    _hear_at(qc_env, ORIGINAL)

    async def publish_another_track(_pool, fn, **_kw):
        result = fn()
        job["language_code"] = "fr"
        return result

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", publish_another_track)
    result = _qc(qc_env, "published")
    assert [row["recognized_text"] for row in result["segments"]] == list(TEXTS.values())
    assert all("qc_drift" not in row for row in job["segments"])


def test_unversioned_qc_rejects_a_replacement_with_identical_rows(qc_env, monkeypatch):
    from services import asr_backend

    job = qc_env["job"]
    track = job["dubbed_tracks"]["de"]
    track["publication"] = "first"
    _hear_at(qc_env, ORIGINAL)

    async def replace_while_transcribing(_pool, fn, **_kw):
        result = fn()
        track["publication"] = "second"
        return result

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", replace_while_transcribing)
    with pytest.raises(HTTPException) as caught:
        _qc(qc_env)
    assert caught.value.status_code == 409
    assert all("qc_drift" not in row for row in job["segments"])


def test_legacy_track_does_not_borrow_another_languages_cue_order(qc_env):
    job = qc_env["job"]
    job["seg_order"] = ["fr-a", "fr-b"]
    job["seg_order_by_lang"] = {"fr": ["fr-a", "fr-b"]}
    speech_order = qc_env["module"]._speech_order
    assert speech_order(job, "de") == []
    assert speech_order(job, "fr") == ["fr-a", "fr-b"]
    job["seg_order_by_lang"] = {}
    assert speech_order(job, "de") == ["fr-a", "fr-b"]


def test_a_line_with_no_speech_loses_the_timing_of_the_last_check(qc_env):
    _hear_at(qc_env, ORIGINAL)
    _qc(qc_env)
    row = next(row for row in qc_env["job"]["segments"] if row["id"] == "b")
    assert row["qc_measured_start"] == ORIGINAL["b"][0]
    _hear_at(qc_env, {key: span for key, span in ORIGINAL.items() if key != "b"})
    _qc(qc_env)
    row = next(row for row in qc_env["job"]["segments"] if row["id"] == "b")
    assert row["qc_flagged"] and not row["qc_recognized"]
    assert "qc_measured_start" not in row and "qc_measured_end" not in row
