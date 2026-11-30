"""#2574: dub QC scores the recognized audio against the SELECTED track's text.

`job["segments"]` holds whichever language was generated last; QC of another
track must compare that track's speech with that track's text
(`job["segments_i18n"]`), not with a different language.
"""
from __future__ import annotations

import asyncio
import os

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")


@pytest.fixture
def qc_env(tmp_path, monkeypatch):
    from api.routers import dub_export
    from services import asr_backend, dub_pipeline

    job_id = "job-qc"
    job_dir = tmp_path / job_id
    job_dir.mkdir()
    for lang in ("es", "fr"):
        (job_dir / f"dubbed_{lang}.wav").write_bytes(b"RIFF")
    job = {
        "id": job_id,
        "dubbed_tracks": {
            "es": {"path": str(job_dir / "dubbed_es.wav")},
            "fr": {"path": str(job_dir / "dubbed_fr.wav")},
        },
        # French was generated last, so the flat segments carry French text.
        "segments": [
            {"id": "a", "start": 0.0, "end": 1.0, "text": "bonjour le monde"},
            {"id": "b", "start": 1.0, "end": 2.0, "text": "merci beaucoup"},
        ],
        "segments_i18n": {
            "es": {"a": "hola mundo", "b": "muchas gracias"},
            "fr": {"a": "bonjour le monde", "b": "merci beaucoup"},
        },
    }
    heard: dict[str, list] = {}
    transcribed: list[str] = []

    async def _guarded(_pool, fn, **_kw):
        return fn()

    class _Backend:
        id = "fake-asr"

        def transcribe(self, path, **_kw):
            transcribed.append(os.path.basename(path))
            return {"segments": heard[os.path.basename(path)]}

    monkeypatch.setattr(dub_export, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(dub_export, "_get_job", lambda jid: job if jid == job_id else None)
    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda: None)
    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", _guarded)
    monkeypatch.setattr(asr_backend, "load_active_asr_backend", lambda: _Backend())
    monkeypatch.setattr(dub_pipeline, "put_job", lambda *a: None)
    monkeypatch.setattr(dub_pipeline, "save_job", lambda *a: None)
    import services.model_manager as model_manager
    monkeypatch.setattr(model_manager, "_get_gpu_pool", lambda: None)
    heard["dubbed_es.wav"] = [
        {"start": 0.0, "end": 1.0, "text": "hola mundo"},
        {"start": 1.0, "end": 2.0, "text": "muchas gracias"},
    ]
    heard["dubbed_fr.wav"] = [
        {"start": 0.0, "end": 1.0, "text": "bonjour le monde"},
        {"start": 1.0, "end": 2.0, "text": "merci beaucoup"},
    ]
    return {"module": dub_export, "job_id": job_id, "job": job, "transcribed": transcribed}


def _qc(env, lang):
    return asyncio.run(env["module"].dub_qc_pass(env["job_id"], lang=lang, drift_threshold=0.5))


def test_selected_track_is_scored_against_its_own_language(qc_env):
    res = _qc(qc_env, "es")
    assert qc_env["transcribed"] == ["dubbed_es.wav"]
    assert res["flagged_count"] == 0
    segs = qc_env["job"]["segments"]
    assert [s["qc_drift"] for s in segs] == [0.0, 0.0]
    # Annotations only — the stored text is untouched.
    assert segs[0]["text"] == "bonjour le monde"


def test_default_track_uses_its_own_language_text(qc_env):
    # No (or an unknown) language falls back to the first track: Spanish here.
    for lang in (None, "de"):
        assert _qc(qc_env, lang)["flagged_count"] == 0
    assert qc_env["transcribed"] == ["dubbed_es.wav", "dubbed_es.wav"]


def test_last_generated_track_and_legacy_jobs_keep_flat_text(qc_env):
    assert _qc(qc_env, "fr")["flagged_count"] == 0
    del qc_env["job"]["segments_i18n"]
    # A job predating per-language text can only score the flat text.
    assert _qc(qc_env, "es")["flagged_count"] == 2


def test_idless_segments_use_index_keys(qc_env):
    job = qc_env["job"]
    for seg in job["segments"]:
        del seg["id"]
    job["segments_i18n"]["es"] = {"0": "hola mundo", "1": "muchas gracias"}
    assert _qc(qc_env, "es")["flagged_count"] == 0


def test_narration_qc_annotates_speech_blocks_without_changing_captions(qc_env):
    import copy
    job = qc_env['job']
    captions = copy.deepcopy(job['segments'])
    blocks = [dict(start=0, end=1, id='speech-a', text='hola mundo'),
              dict(start=1, end=2, id='speech-b', text='muchas gracias')]
    job['narration_scripts'] = {'es': {'version': 2, 'blocks': blocks}}
    job['seg_order_by_lang'] = {'es': ['speech-a', 'speech-b']}
    result = _qc(qc_env, 'es')
    assert result['flagged_count'] == 0
    assert [row['qc_drift'] for row in blocks] == [0.0, 0.0]
    assert job['segments'] == captions


def test_qc_snapshot_lease_outlives_a_timed_out_asr_worker(qc_env, monkeypatch):
    """A timed-out QC must keep its published snapshot until the abandoned
    worker stops reading it; on_abandon releases it exactly once."""
    import threading

    from services import asr_backend

    dub_export = qc_env["module"]
    snapshot = "/nonexistent/published_audio_es_x.wav"
    monkeypatch.setattr(dub_export, "_require_current_dub_publication", lambda *a, **k: None)

    async def _published(*_a, **_k):
        dub_export._mix_readers[snapshot] = dub_export._mix_readers.get(snapshot, 0) + 1
        return snapshot

    monkeypatch.setattr(dub_export, "_published_dub_audio", _published)
    monkeypatch.setattr(dub_export, "_dub_track_revision", lambda *a, **k: "rev")
    gate = threading.Event()
    entered = threading.Event()
    worker_done = threading.Event()

    class _Slow:
        id = "fake-asr"

        def transcribe(self, path, **_kw):
            entered.set()
            gate.wait(5)
            return {"segments": []}

    monkeypatch.setattr(asr_backend, "load_active_asr_backend", lambda: _Slow())

    async def _guarded(_pool, fn, on_abandon=None, **_kw):
        def _run():
            try:
                fn()
            finally:
                worker_done.set()

        threading.Thread(target=_run, daemon=True).start()
        await asyncio.to_thread(entered.wait, 5)
        # Deadline hit while the worker still holds the file open.
        raise asr_backend.ASRTimeoutError("too slow")

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", _guarded)
    dub_export._mix_readers.pop(snapshot, None)

    async def _run():
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await dub_export.dub_qc_pass(
                qc_env["job_id"], lang="es", drift_threshold=0.5, publication="rev",
            )
        assert exc.value.status_code == 504
        assert dub_export._mix_readers.get(snapshot) == 1  # still leased
        return asyncio.get_running_loop()

    # Capture the on_abandon the endpoint registered.
    captured = {}
    orig = asr_backend.run_transcribe_guarded

    async def _capture(pool, fn, on_abandon=None, **kw):
        captured["cb"] = on_abandon
        return await orig(pool, fn, on_abandon=on_abandon, **kw)

    monkeypatch.setattr(asr_backend, "run_transcribe_guarded", _capture)

    async def _main():
        await _run()
        assert captured["cb"] is not None
        gate.set()
        await asyncio.to_thread(worker_done.wait, 5)
        captured["cb"]()
        captured["cb"]()  # idempotent
        # call_soon_threadsafe callbacks run FIFO: once this barrier callback
        # has run, both release callbacks queued above have completed.
        barrier = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(barrier.set_result, None)
        await barrier
        assert snapshot not in dub_export._mix_readers

    asyncio.run(_main())


def test_original_audio_keeps_registered_media_language_tag():
    from api.routers.dub_export import _original_audio_mp4_language as tag

    assert tag({"media_language": "fil"}) == "fil"  # not tl -> tgl
    assert tag({"media_language": "estonian"}) == "est"
    assert tag({"media_language": "pt-BR"}) == "por"
    assert tag({"source_lang_override": "es", "media_language": "fil"}) == "spa"
    assert tag({}) == "und"


def test_legacy_render_with_generated_segment_ids_keeps_spoken_text(qc_env):
    """segment_ids omitted -> manifest ids seg_0/seg_1 while rows kept a/b."""
    job = qc_env["job"]
    job["seg_order_by_lang"] = {"es": ["seg_0", "seg_1"]}
    job["dubbed_tracks"]["es"]["source_segments"] = [
        {"start": 0.0, "end": 1.0}, {"start": 1.0, "end": 2.0},
    ]

    res = _qc(qc_env, "es")

    assert [s["input"]["text"] for s in res["segments"]] == ["hola mundo", "muchas gracias"]
    assert res["flagged_count"] == 0
    assert [s["seg_id"] for s in res["segments"]] == ["seg_0", "seg_1"]
    # Annotation reaches the saved rows even though the ids differ.
    assert [row.get("qc_recognized") for row in job["segments"]] == ["hola mundo", "muchas gracias"]


def test_published_qc_inputs_with_generated_ids_annotate_unchanged_rows(qc_env):
    job = qc_env["job"]
    job["language_code"] = "es"
    job["segments"] = [
        {"id": "a", "start": 0.0, "end": 1.0, "text": "hola mundo"},
        {"id": "b", "start": 1.0, "end": 2.0, "text": "muchas gracias"},
    ]
    job["dubbed_tracks"]["es"]["qc_inputs"] = {
        "seg_0": {"text": "hola mundo", "start": 0.0, "end": 1.0},
        "seg_1": {"text": "muchas gracias", "start": 1.0, "end": 2.0},
    }

    _qc(qc_env, "es")

    assert [row.get("qc_recognized") for row in job["segments"]] == ["hola mundo", "muchas gracias"]


def test_generated_ids_pair_by_snapshot_after_source_rows_reorder(qc_env):
    job = qc_env["job"]
    job["language_code"] = "es"
    job["seg_order_by_lang"] = {"es": ["seg_0", "seg_1"]}
    job["dubbed_tracks"]["es"]["source_segments"] = [
        {"start": 0.0, "end": 1.0}, {"start": 1.0, "end": 2.0},
    ]
    job["dubbed_tracks"]["es"]["qc_inputs"] = {
        "seg_0": {"text": "hola mundo", "start": 0.0, "end": 1.0},
        "seg_1": {"text": "muchas gracias", "start": 1.0, "end": 2.0},
    }
    # A source edit reordered the saved rows after the render.
    job["segments"] = [
        {"id": "b", "start": 1.0, "end": 2.0, "text": "muchas gracias"},
        {"id": "a", "start": 0.0, "end": 1.0, "text": "hola mundo"},
    ]

    from api.routers import dub_export

    cues = dub_export._published_source_speech_segments(job, "es")
    assert [c["text"] for c in cues] == ["hola mundo", "muchas gracias"]


def test_generated_ids_without_a_stable_match_are_not_guessed(qc_env):
    job = qc_env["job"]
    job["language_code"] = "es"
    job["seg_order_by_lang"] = {"es": ["seg_0", "seg_1"]}
    job["dubbed_tracks"]["es"]["source_segments"] = [
        {"start": 0.0, "end": 1.0}, {"start": 1.0, "end": 2.0},
    ]
    job["segments"] = [
        {"id": "b", "start": 1.0, "end": 2.0, "text": "muchas gracias"},
        {"id": "a", "start": 0.0, "end": 1.0, "text": "hola mundo"},
    ]

    from api.routers import dub_export

    cues = dub_export._published_source_speech_segments(job, "es")
    assert [c["text"] for c in cues] == ["", ""]
