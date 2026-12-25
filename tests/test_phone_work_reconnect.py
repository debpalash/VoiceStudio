"""A phone that lost its connection picks up its dub step instead of redoing it."""
import asyncio
import threading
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


@pytest.fixture()
def waiting(monkeypatch):
    """``await waiting(n)`` returns once ``n`` requests wait on a run."""
    count, changed = [0], []
    shield = asyncio.shield

    def counted(task):
        count[0] += 1
        for event in changed:
            event.set()
        return shield(task)

    async def reached(n):
        event = asyncio.Event()
        changed.append(event)
        while count[0] < n:
            await asyncio.wait_for(event.wait(), 30)
            event.clear()

    monkeypatch.setattr(phone_work, "asyncio", SimpleNamespace(
        Task=asyncio.Task, ensure_future=asyncio.ensure_future, shield=counted))
    return reached


class Work:
    """Counts its runs; with ``held`` each waits until the test releases it."""

    def __init__(self, held=False, error=None):
        self.runs, self.error = 0, error
        self.started, self.release = asyncio.Event(), asyncio.Event()
        if not held:
            self.release.set()

    async def __call__(self):
        self.runs += 1
        mine = self.runs
        self.started.set()
        await self.release.wait()
        if self.error:
            raise self.error
        return {"run": mine}


def test_a_repeated_phone_request_joins_the_run_in_progress(waiting):
    async def scenario():
        work = Work(held=True)
        first = asyncio.ensure_future(phone_work.run_once(PHONE, lambda: "k", work, keep_s=60))
        await work.started.wait()
        first.cancel()  # its connection is gone
        again = asyncio.ensure_future(phone_work.run_once(PHONE, lambda: "k", work, keep_s=60))
        await waiting(2)
        assert not phone_work._kept
        work.release.set()
        assert await again == {"run": 1}
        assert work.runs == 1

    asyncio.run(scenario())


def test_a_result_finished_while_the_phone_was_away_is_collected():
    async def scenario():
        work = Work()
        await phone_work.run_once(PHONE, lambda: "k", work, keep_s=60)
        assert await phone_work.run_once(PHONE, lambda: "k", work, keep_s=60) == {"run": 1}
        # Edited since: the kept result no longer matches what is stored.
        assert await phone_work.run_once(
            PHONE, lambda: "k", work, keep_s=60, fresh=lambda _r: False) == {"run": 2}

    asyncio.run(scenario())


def test_kept_results_expire_and_stay_bounded():
    async def scenario():
        work = Work()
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
        failing = Work(error=RuntimeError("no memory"))
        for _ in range(2):
            with pytest.raises(RuntimeError, match="no memory"):
                await phone_work.run_once(PHONE, lambda: "k", failing, keep_s=60)
        assert failing.runs == 2

        stopped, work = [], Work(held=True)
        first = asyncio.ensure_future(phone_work.run_once(
            PHONE, lambda: "s", work, keep_s=60, joinable=lambda: not stopped))
        await work.started.wait()
        stopped.append(True)
        work.release.set()
        assert await phone_work.run_once(PHONE, lambda: "s", work, keep_s=60) == {"run": 2}
        await first

    asyncio.run(scenario())


@pytest.mark.parametrize("request_", [DESKTOP, None])
def test_other_clients_still_run_every_request(request_):
    async def scenario():
        work = Work()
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
    started, release = threading.Event(), threading.Event()

    def recognize(*_a, **_k):
        calls.append(True)
        started.set()
        assert release.wait(30)
        return {"chunks": [{"text": "Good morning", "timestamp": (0, 2)}], "language": "en"}

    monkeypatch.setattr(m.ab, "load_active_asr_backend", lambda **k: SimpleNamespace(
        id="slow", transcribe=recognize, unload=lambda: None))

    async def guarded(_pool, fn, **_kwargs):
        return await asyncio.to_thread(fn)

    monkeypatch.setattr(dc, "run_transcribe_guarded", guarded)
    return SimpleNamespace(dc=dc, job=job, calls=calls, started=started, release=release)


def test_a_phone_that_reconnects_does_not_restart_its_transcription(dub, waiting):
    async def scenario():
        first = asyncio.ensure_future(dub.dc.dub_transcribe("job-1", request=PHONE))
        assert await asyncio.to_thread(dub.started.wait, 30)
        retry = asyncio.ensure_future(dub.dc.dub_transcribe("job-1", request=PHONE))
        await waiting(2)
        dub.release.set()
        again = await retry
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


def test_choosing_another_speech_model_transcribes_again(dub, monkeypatch, tmp_path):
    from core import prefs
    from services import asr_backend

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    dub.release.set()

    async def ask():
        await dub.dc.dub_transcribe("job-1", request=PHONE)
        return len(dub.calls)

    async def scenario():
        assert await ask() == 1
        prefs.set_("theme", "dark")
        assert await ask() == 1  # nothing to do with speech
        prefs.set_("asr_model_faster", "org/another-model")
        assert await ask() == 2
        monkeypatch.setenv("ASR_MODEL_FASTER", "org/pinned-model")
        assert await ask() == 3
        prefs.set_("performance_profile", {"asr": "quality"})
        assert await ask() == 4
        monkeypatch.setattr(asr_backend, "resolve_openai_compat_asr_model", lambda: "other")
        assert await ask() == 5

    asyncio.run(scenario())


def test_a_cancelled_transcription_is_not_joined(dub):
    async def scenario():
        from fastapi import HTTPException

        first = asyncio.ensure_future(dub.dc.dub_transcribe("job-1", request=PHONE))
        assert await asyncio.to_thread(dub.started.wait, 30)
        dub.job["aborted"] = True
        dub.release.set()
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


@pytest.fixture()
def translation(monkeypatch, tmp_path):
    """The real translate route over a counting translator, for one dub."""
    from api.routers import dub_core, dub_translate as dt
    from core import prefs

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(dub_core, "_ABORT_TIMES", {})
    monkeypatch.setattr(dub_core, "_ABORT_COUNTS", {})
    monkeypatch.setitem(dub_core._dub_jobs, "job-1", {})
    monkeypatch.setattr(dt, "_measured_rates", lambda _req: {})
    runs = []

    async def translate(req):
        runs.append(True)
        return {"translated": [{"id": "s0", "text": "Hola"}]}

    monkeypatch.setattr(dt, "_translate_dub", translate)

    def ask():
        asyncio.run(dt.dub_translate(dt.TranslateRequest(
            segments=[{"id": "s0", "text": "Hello"}], target_lang="es", job_id="job-1"), PHONE))
        return len(runs)

    assert ask() == ask() == 1  # reused while nothing changed
    return SimpleNamespace(ask=ask, dc=dub_core, dt=dt)


@pytest.mark.parametrize("change", [
    # Which skill, model or speed preset it was does not matter: all are writes.
    lambda: __import__("core.prefs").prefs.set_("performance_profile", {"translation": "max"}),
    lambda: __import__("core.change_hooks").change_hooks.notify("settings", "llm_skill"),
    lambda: __import__("core.change_hooks").change_hooks.bump(),
])
def test_a_translation_runs_again_after_any_settings_write(translation, change):
    change()
    assert translation.ask() == 2
    assert translation.ask() == 2


def test_changing_only_the_cinematic_skill_translates_again(translation):
    from services import llm_skills

    llm_skills.configure_skill("cinematic_translation", enabled=False)
    try:
        assert translation.ask() == 2
    finally:
        llm_skills.configure_skill("cinematic_translation", enabled=True)


def test_speaking_rates_are_found_when_the_request_names_a_dialect(monkeypatch):
    from api.routers import dub_translate as dt
    from services import omnivoice_runner, tts_backend

    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(omnivoice_runner, "effective_engine_id", lambda engine: engine)
    model = tts_backend.get_backend_class("omnivoice").configured_identity()
    record = {"engine": "omnivoice", "model": model, "voice": None, "chars": 60, "dur": 4.0}
    monkeypatch.setattr(dt, "_get_job", lambda _id: {
        "seg_natural_durs_by_lang": {"pt": {str(n): record for n in range(8)}}})

    def rates(lang):
        return dt._measured_rates(dt.TranslateRequest(
            segments=[{"id": "s0", "text": "Hello"}], target_lang=lang, job_id="job-1"))

    assert rates("pt") and rates("pt-PT") == rates("pt")


def test_a_setting_pulled_by_cloud_sync_counts_as_a_write():
    from core import change_hooks

    before, heard = change_hooks.revision(), []
    unsubscribe = change_hooks.subscribe(lambda *seen: heard.append(seen))
    with change_hooks.from_sync():
        change_hooks.notify("prefs", "x")
    unsubscribe()
    assert change_hooks.revision() > before and heard == []


def test_a_saved_provider_key_counts_as_a_write():
    from core import change_hooks
    from services import settings_store

    before = change_hooks.revision()
    settings_store.set_secret("phone_work_test", "value")
    saved = change_hooks.revision()
    settings_store.clear_secret("phone_work_test")
    assert before < saved < change_hooks.revision()


def test_a_cancelled_translation_stays_cancelled_after_transcribing_again(translation):
    translation.dc.dub_abort("job-1")
    # A new transcription clears the stop itself; the old translation is still stale.
    translation.dc._clear_stale_abort("job-1", translation.dc._dub_jobs["job-1"], float("inf"))
    assert translation.dc._ABORT_TIMES == {}
    assert translation.ask() == 2


def test_new_speaking_rates_translate_again(translation, monkeypatch):
    monkeypatch.setattr(translation.dt, "_measured_rates", lambda _req: {"s0": 14.2})
    assert translation.ask() == 2
