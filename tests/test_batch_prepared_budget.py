"""Queued dubbing budgets the text that its saved pronunciation will speak."""
import asyncio
import importlib

import pytest
import torch

from test_text_normalization_routes import (  # noqa: F401
    batch_env, fake_engine, saved_pronunciations,
)


@pytest.mark.usefixtures("asr_model_installed")
def test_batch_budget_uses_the_saved_respelling_sent_to_inference(
    batch_env, fake_engine, saved_pronunciations, monkeypatch,
):
    batch, make_job = batch_env
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-norm-route")
    db = importlib.import_module("core.db")
    replacement = " ".join(["kittens"] * 100)
    expected = f"Professor Smith has two {replacement}"
    with db.db_conn() as conn:
        conn.execute("UPDATE pronunciation_entries SET replacement=? WHERE id='1'", (replacement,))
    manager = importlib.import_module("services.model_manager")
    timeout = manager.generate_timeout_s
    budgeted = []

    def budget(text, **kwargs):
        budgeted.append(text)
        return timeout(text, **kwargs)

    monkeypatch.setattr(manager, "generate_timeout_s", budget)
    job = make_job("prepared-batch-budget")
    asyncio.run(batch._run_batch_pipeline(job["id"], job))
    assert "en" in job.get("outputs", {}), job
    assert [text for text, _kwargs in fake_engine.calls] == [expected]
    assert budgeted == [expected]


@pytest.mark.usefixtures("asr_model_installed")
@pytest.mark.parametrize("native", [False, True])
def test_batch_whole_line_deletion_never_dispatches_empty_speech(
    batch_env, fake_engine, saved_pronunciations, monkeypatch, native,
):
    batch, make_job = batch_env
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-norm-route")
    monkeypatch.setenv(batch.BATCH_WIDTH_ENV, "8")

    async def transcript(*_args, **_kwargs):
        return ([dict(id=str(i), start=float(i), end=float(i + 1), text=text)
                 for i, text in enumerate(["[[label|]]", "dogs"])], "en")

    monkeypatch.setattr("services.asr_backend.run_transcribe_guarded", transcript)
    batches = []

    def generate_batch(_self, texts, **_kwargs):
        batches.append(list(texts))
        return [torch.zeros(1, 24000) for _ in texts]

    if native:
        monkeypatch.setattr(fake_engine, "generate_batch", generate_batch)
    job = make_job("prepared-batch-deletion")
    asyncio.run(batch._run_batch_pipeline(job["id"], job))
    assert "en" in job.get("outputs", {}), job
    actual = [text for group in batches for text in group] + [text for text, _kw in fake_engine.calls]
    assert actual == ["dogs"]
    assert not job.get("warnings")


@pytest.mark.usefixtures("asr_model_installed")
def test_native_batch_forwards_the_voice_seed_to_seed_capable_engines(
    batch_env, monkeypatch,
):
    """A designed voice's seed must reach ``generate_batch`` (MLX ignores
    ``torch.manual_seed``), so one speaker holds across batches."""
    batch, make_job = batch_env
    tb = importlib.import_module("services.tts_backend")
    calls = []

    class _SeededBatchEngine(tb.TTSBackend):
        id = "omnivoice-mlx"  # the engine torch.manual_seed cannot reach
        display_name = "Fake Seeded Batch Engine"
        supports_cloning = True
        supports_generation_seed = True
        gpu_compat = ("cpu",)
        sample_rate = 24000
        supported_languages = ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kw):  # pragma: no cover
            raise AssertionError("native batch should not use single-item generate")

        def generate_batch(self, texts, **kw):
            calls.append(kw)
            return [torch.zeros(1, 24000) for _ in texts]

    monkeypatch.setitem(tb._REGISTRY, "fake-seeded-batch", _SeededBatchEngine)
    tb.reset_active_backend()
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-seeded-batch")
    monkeypatch.setenv(batch.BATCH_WIDTH_ENV, "4")
    real_voice = batch._batch_voice
    monkeypatch.setattr(
        batch, "_batch_voice", lambda vid: dict(real_voice(vid), seed=1234))

    async def transcript(*_a, **_k):
        return ([dict(id=str(i), start=float(i), end=float(i + 1), text=f"line {i}")
                 for i in range(4)], "en")

    monkeypatch.setattr("services.asr_backend.run_transcribe_guarded", transcript)
    job = make_job("native-batch-seed")
    asyncio.run(batch._run_batch_pipeline(job["id"], job))
    assert calls and all(kw.get("seed") == 1234 for kw in calls), calls
    assert not job.get("warnings"), job.get("warnings")


@pytest.fixture
def translate_module():
    """Loaded before ``batch_env`` fakes ``subprocess.run``; modules it imports
    would otherwise keep what the fake answered, for every later test."""
    return importlib.import_module("api.routers.dub_translate")


@pytest.mark.usefixtures("asr_model_installed")
def test_a_line_the_translator_copied_is_reported(translate_module, batch_env, fake_engine, monkeypatch):
    """The video looked complete while one line was spoken in the original language."""
    batch, make_job = batch_env
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-norm-route")
    lines = ["Good evening to all of you.", "We will meet at the station tomorrow."]

    async def transcript(*_a, **_k):
        return ([dict(id=str(i), start=float(i), end=float(i + 1), text=text)
                 for i, text in enumerate(lines)], "en")

    async def translate(request):
        return {"translated": [
            {"id": "0", "text": "Buenas noches a todos."},
            {"id": "1", "text": lines[1]},
        ]}

    monkeypatch.setattr("services.asr_backend.run_transcribe_guarded", transcript)
    monkeypatch.setattr(translate_module, "dub_translate", translate)
    job = make_job("copied-line")
    job["langs"] = ["es"]
    asyncio.run(batch._run_batch_pipeline(job["id"], job))
    assert "es" in job.get("outputs", {}), job
    assert [warning.split(":")[0] for warning in job["warnings"]] == [
        "Segment 2 of the es track may not be translated"]
    assert job["flagged_lines"] == [{"kind": "untranslated", "segment": 2, "total": 2, "lang": "es"}]


def _run_worker(batch, job, monkeypatch):
    async def run():
        monkeypatch.setattr(batch, "_queue", asyncio.Queue())
        batch._queue.put_nowait(job["id"])
        worker = asyncio.create_task(batch._worker())
        await asyncio.wait_for(batch._queue.join(), 60)
        worker.cancel()

    asyncio.run(run())


@pytest.mark.usefixtures("asr_model_installed")
@pytest.mark.parametrize("causes, message, topic", [
    # The most common cause is the one to act on.
    (["rate_limit", "empty", "rate_limit", None],
     "testmt translation failed for 3 of 4 lines. The provider rate limit was reached", None),
    (["DISK_FULL", None, None, None],
     "testmt translation failed for 1 of 4 lines. The disk is full", "DISK_FULL"),
    (["network"] * 4, "testmt translation failed for 4 of 4 lines. The translator could not be reached. Check the internet", None),
    (["empty"] * 4, "testmt translation failed for 4 of 4 lines. The translator returned no", None),
    (["error"] * 4, "testmt translation failed for 4 of 4 lines. The provider request failed", None),
    ([None, None], "testmt translation failed: it returned 2 of 4 lines", None),
])
def test_a_failed_translation_says_why(
    translate_module, batch_env, fake_engine, monkeypatch, caplog, causes, message, topic,
):
    batch, make_job = batch_env
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-norm-route")

    async def transcript(*_a, **_k):
        return ([dict(id=str(i), start=float(i), end=float(i + 1), text=f"line {i}")
                 for i in range(4)], "en")

    async def translate(request):
        return {"translated": [
            {"id": str(i), "text": f"linea {i}", **({"error": "/m?q=my+secret+line", "error_cause": cause} if cause else {})}
            for i, cause in enumerate(causes)
        ]}

    monkeypatch.setattr("services.asr_backend.run_transcribe_guarded", transcript)
    monkeypatch.setattr(translate_module, "dub_translate", translate)
    job = make_job("no-translation")
    job.update(langs=["es"], translation_provider="testmt")
    monkeypatch.setitem(batch._jobs, job["id"], job)

    _run_worker(batch, job, monkeypatch)
    assert (job["status"], job["docs_topic"]) == ("failed", topic)
    assert job["error"].startswith(message), job["error"]
    assert "Base URL" not in job["error"]  # most translators have none
    # Everyone using this backend sees the queue, and bug reports include the log.
    assert "secret" not in job["error"] + caplog.text


@pytest.mark.usefixtures("asr_model_installed")
def test_a_dropped_connection_is_not_blamed_on_a_video_download(batch_env, monkeypatch):
    """A batch only reads local files."""
    batch, make_job = batch_env

    async def pipeline(*_a):
        raise RuntimeError("Read timed out.")

    monkeypatch.setattr(batch, "_run_batch_pipeline", pipeline)
    job = make_job("dropped")
    monkeypatch.setitem(batch._jobs, job["id"], job)
    _run_worker(batch, job, monkeypatch)
    assert (job["status"], job["docs_topic"]) == ("failed", None)


@pytest.mark.usefixtures("asr_model_installed")
@pytest.mark.parametrize("speech_s, flagged", [(1.6, ["cut"]), (0.8, []), (1.2, []), (0, [])])
def test_speech_cut_off_at_the_end_of_its_place_is_reported(
    batch_env, fake_engine, monkeypatch, speech_s, flagged,
):
    """Two seconds of audio in a one-second place: only lost speech matters, not silence."""
    batch, make_job = batch_env
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "fake-norm-route")

    def generate(_self, text, **_kwargs):
        audio = torch.zeros(1, 48000)
        audio[:, : int(speech_s * 24000)] = 0.3 * torch.sin(torch.arange(int(speech_s * 24000)) / 20)
        return audio

    monkeypatch.setattr(fake_engine, "generate", generate)
    job = make_job("cut-line")
    asyncio.run(batch._run_batch_pipeline(job["id"], job))
    assert "en" in job.get("outputs", {}), job
    assert [line["kind"] for line in job.get("flagged_lines", [])] == flagged, job.get("warnings")
