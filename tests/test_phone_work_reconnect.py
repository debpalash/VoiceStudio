"""A phone that lost its connection picks up its dub step instead of redoing it."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from core import phone_work

pytest_plugins = ["whisper_cpp_fixtures"]

PHONE = SimpleNamespace(headers={"user-agent": "okhttp/5.1.0"})
DESKTOP = SimpleNamespace(headers={"user-agent": "Mozilla/5.0 Electron/40"})


@pytest.fixture(autouse=True)
def _empty():
    phone_work._running.clear()
    phone_work._kept.clear()
    yield
    phone_work._running.clear()
    phone_work._kept.clear()


class Work:
    def __init__(self, seconds=0.05, error=None):
        self.runs, self.seconds, self.error = 0, seconds, error

    async def __call__(self):
        self.runs += 1
        mine = self.runs
        await asyncio.sleep(self.seconds)
        if self.error:
            raise self.error
        return {"run": mine}


def test_a_repeated_phone_request_joins_the_run_in_progress():
    async def scenario():
        work = Work()
        first = asyncio.ensure_future(phone_work.run_once(PHONE, lambda: "k", work, keep_s=60))
        await asyncio.sleep(0.01)
        first.cancel()  # its connection is gone
        assert await phone_work.run_once(PHONE, lambda: "k", work, keep_s=60) == {"run": 1}
        assert work.runs == 1

    asyncio.run(scenario())


def test_a_result_finished_while_the_phone_was_away_is_collected():
    async def scenario():
        work = Work(0)
        await phone_work.run_once(PHONE, lambda: "k", work, keep_s=60)
        assert await phone_work.run_once(PHONE, lambda: "k", work, keep_s=60) == {"run": 1}
        # Edited since: the kept result no longer matches what is stored.
        assert await phone_work.run_once(
            PHONE, lambda: "k", work, keep_s=60, fresh=lambda _r: False) == {"run": 2}

    asyncio.run(scenario())


def test_kept_results_expire_and_stay_bounded():
    async def scenario():
        work = Work(0)
        await phone_work.run_once(PHONE, lambda: "k", work, keep_s=0)
        await phone_work.run_once(PHONE, lambda: "k", work, keep_s=0)
        assert work.runs == 2
        for n in range(phone_work.MAX_KEPT + 5):
            await phone_work.run_once(PHONE, lambda n=n: f"k{n}", work, keep_s=60)
        await asyncio.sleep(0)
        assert len(phone_work._kept) == phone_work.MAX_KEPT

    asyncio.run(scenario())


def test_failed_stopped_and_unwanted_work_starts_again():
    async def scenario():
        failing = Work(0, RuntimeError("no memory"))
        for _ in range(2):
            with pytest.raises(RuntimeError, match="no memory"):
                await phone_work.run_once(PHONE, lambda: "k", failing, keep_s=60)
        assert failing.runs == 2

        stopped, work = [], Work()
        first = asyncio.ensure_future(phone_work.run_once(
            PHONE, lambda: "s", work, keep_s=60, joinable=lambda: not stopped))
        await asyncio.sleep(0.01)
        stopped.append(True)
        assert await phone_work.run_once(PHONE, lambda: "s", work, keep_s=60) == {"run": 2}
        await first

    asyncio.run(scenario())


@pytest.mark.parametrize("request_", [DESKTOP, None])
def test_other_clients_still_run_every_request(request_):
    async def scenario():
        work = Work(0)
        await phone_work.run_once(request_, lambda: "k", work, keep_s=60)
        await phone_work.run_once(request_, lambda: "k", work, keep_s=60)
        assert work.runs == 2

    asyncio.run(scenario())


@pytest.fixture()
def dub(tmp_path, monkeypatch, m):
    """The real transcription route over a slow, counting speech recognizer."""
    import numpy as np
    from api.routers import dub_core as dc

    (tmp_path / "input.wav").write_bytes(b"")
    job = {"audio_path": str(tmp_path / "input.wav"), "duration": 2}
    monkeypatch.setattr(dc, "_get_job", lambda _: job)
    monkeypatch.setattr(dc, "_save_job", lambda *args: None)
    monkeypatch.setattr(dc, "should_preload_tts_asr", lambda: False)
    monkeypatch.setattr(dc, "_ensure_diarisation_accepted", lambda: None)
    monkeypatch.setattr(dc, "get_diarization_pipeline", lambda: None)
    monkeypatch.setattr(dc, "release_device_cache", lambda: None)
    monkeypatch.setattr(dc, "snap_segment_starts", lambda *a, **k: None)
    monkeypatch.setattr(dc, "trim_segment_ends", lambda *a, **k: None)
    monkeypatch.setattr(dc.sf, "read", lambda *a, **k: (np.zeros(32000), 16000))
    monkeypatch.setattr(m.ab, "asr_model_missing_error", lambda *a, **k: None)
    calls = []

    def recognize(*_a, **_k):
        calls.append(True)
        time.sleep(0.3)
        return {"chunks": [{"text": "Good morning", "timestamp": (0, 2)}], "language": "en"}

    monkeypatch.setattr(m.ab, "load_active_asr_backend", lambda **k: SimpleNamespace(
        id="slow", transcribe=recognize, unload=lambda: None))

    async def guarded(_pool, fn, **_kwargs):
        return await asyncio.to_thread(fn)

    monkeypatch.setattr(dc, "run_transcribe_guarded", guarded)
    return SimpleNamespace(dc=dc, job=job, calls=calls)


def test_a_phone_that_reconnects_does_not_restart_its_transcription(dub):
    async def scenario():
        first = asyncio.ensure_future(dub.dc.dub_transcribe("job-1", request=PHONE))
        await asyncio.sleep(0.15)
        again = await dub.dc.dub_transcribe("job-1", request=PHONE)
        assert (await first) == again
        assert again["segments"] and again["source_lang"] == "en"
        # Asking once more after it finished collects the same transcript.
        assert await dub.dc.dub_transcribe("job-1", request=PHONE) == again
        assert len(dub.calls) == 1
        # Edited meanwhile: transcribe for real.
        dub.job["segments"] = [{**again["segments"][0], "text": "Edited"}]
        await dub.dc.dub_transcribe("job-1", request=PHONE)
        assert len(dub.calls) == 2

    asyncio.run(scenario())


def test_a_cancelled_transcription_is_not_joined(dub):
    async def scenario():
        from fastapi import HTTPException

        first = asyncio.ensure_future(dub.dc.dub_transcribe("job-1", request=PHONE))
        await asyncio.sleep(0.15)
        dub.job["aborted"] = True
        again = await dub.dc.dub_transcribe("job-1", request=PHONE)
        assert again["segments"] and len(dub.calls) == 2
        with pytest.raises(HTTPException):
            await first

    asyncio.run(scenario())


def test_a_repeated_phone_translation_runs_once_unless_a_line_failed(monkeypatch):
    from api.routers import dub_translate as dt

    runs = []

    async def translate(req):
        runs.append(req.target_lang)
        row = {"id": "s0", "text": "Hola"}
        if req.target_lang == "fr":
            row["error"] = "offline"
        return {"translated": [row], "target_lang": req.target_lang}

    monkeypatch.setattr(dt, "_translate_dub", translate)

    def ask(lang):
        return dt.dub_translate(dt.TranslateRequest(
            segments=[{"id": "s0", "text": "Hello"}], target_lang=lang), PHONE)

    async def scenario():
        assert await ask("es") == await ask("es")
        await ask("fr")
        await ask("fr")
        assert runs == ["es", "fr", "fr"]

    asyncio.run(scenario())


def test_a_translation_is_not_reused_after_a_cancel_or_a_changed_setting(monkeypatch):
    from api.routers import dub_core, dub_translate as dt
    from services import llm_providers, llm_skills

    model = ["small-model"]
    monkeypatch.setattr(llm_skills, "resolve_skill", lambda _skill: SimpleNamespace(
        ready=True, provider=SimpleNamespace(id="local")))
    monkeypatch.setattr(llm_providers, "resolve_model", lambda _p: model[0])
    monkeypatch.setattr(llm_providers, "resolve_base_url", lambda _p: "http://127.0.0.1:1/v1")
    monkeypatch.setattr(dub_core, "_ABORT_TIMES", {})
    runs = []

    async def translate(req):
        runs.append(model[0])
        return {"translated": [{"id": "s0", "text": "Hola"}]}

    monkeypatch.setattr(dt, "_translate_dub", translate)

    async def scenario():
        async def ask():
            await dt.dub_translate(dt.TranslateRequest(
                segments=[{"id": "s0", "text": "Hello"}], target_lang="es", job_id="job-1"), PHONE)

        await ask()
        await ask()
        assert len(runs) == 1
        model[0] = "better-model"
        await ask()
        assert runs == ["small-model", "better-model"]
        dub_core._ABORT_TIMES["job-1"] = 12.5
        await ask()
        assert len(runs) == 3
        # Settings that cannot be read never block the translation.
        monkeypatch.setattr(llm_skills, "resolve_skill", lambda _skill: 1 / 0)
        await ask()
        await ask()
        assert len(runs) == 5

    asyncio.run(scenario())
