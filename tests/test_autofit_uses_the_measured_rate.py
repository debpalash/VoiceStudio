"""Autofit plans with how fast this voice really speaks, once a dub measured it."""

import asyncio
import importlib
from types import SimpleNamespace

import pytest

LINE = "This line has exactly fifty characters in it, yes."  # 50 characters
assert len(LINE) == 50


@pytest.fixture()
def fit(monkeypatch):
    translate = importlib.import_module("api.routers.dub_translate")
    speech_rate = importlib.import_module("services.speech_rate")
    prompts = []

    class _Llm:
        def chat(self, *, system, user, temperature):
            prompts.append(user)
            return "This line is now much shorter, yes."

    monkeypatch.setattr(speech_rate, "get_active_llm_backend", lambda: _Llm())
    llm_skills = importlib.import_module("services.llm_skills")
    monkeypatch.setattr(llm_skills, "skill_backend", lambda _id, active: active())

    monkeypatch.setattr(importlib.import_module("services.tts_backend"), "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(importlib.import_module("services.omnivoice_runner"), "effective_engine_id", lambda engine: engine)

    def run(*, slot, spoken_seconds, voice="v1", engine="omnivoice", **record):
        records = {str(i): {"chars": 50, "dur": spoken_seconds, "voice": "v1", "engine": engine, **record} for i in range(3)} if spoken_seconds else {}
        monkeypatch.setattr(translate, "_get_job", lambda _id: {"seg_natural_durs_by_lang": {"en": records}})
        req = SimpleNamespace(job_id="job", target_lang="en",
                              segments=[SimpleNamespace(id="1", slot_seconds=slot, text=LINE, profile_id=voice)])
        rows = [{"id": "1", "text": LINE}]
        translate._stamp_predicted_rate_ratio(rows, req)
        predicted = rows[0]["rate_ratio"]

        async def drive():
            await translate._apply_fit_pass(
                rows, req, {"1": slot}, {"1": LINE}, "autofit", asyncio.get_running_loop(), None)

        asyncio.run(drive())
        return predicted, rows[0]["text"], prompts

    return run


def test_a_slow_voice_gets_a_shorter_line(fit):
    # The table expects this line to fit; this voice needs six seconds for it.
    expected, text, _ = fit(slot=3.4, spoken_seconds=None)
    assert 0.9 < expected <= 1.0 and text == LINE
    measured, text, prompts = fit(slot=3.4, spoken_seconds=6.0)
    assert measured == pytest.approx(6.0 / 3.4, abs=0.001)
    assert text != LINE
    assert "~6.00s" in prompts[0]


def test_a_fast_voice_keeps_a_line_that_really_fits(fit):
    measured, text, prompts = fit(slot=3.0, spoken_seconds=2.9)
    assert measured == pytest.approx(2.9 / 3.0, abs=0.001)
    assert text == LINE and prompts == []


@pytest.mark.parametrize("other", [{"voice": "v2"}, {"voice": None}, {"engine": "kittentts"}, {"model": "other"}, {"forced": True}])
def test_another_voice_engine_or_forced_length_uses_the_language_average(fit, other):
    average, _, _ = fit(slot=3.4, spoken_seconds=None)
    expected, text, _ = fit(slot=3.4, spoken_seconds=6.0, **other)
    assert expected == average and text == LINE


def test_a_very_slow_voice_is_not_rounded_up():
    speech_rate = importlib.import_module("services.speech_rate")
    assert speech_rate.expected_duration("Wait", "en", 0.5) == 8.0
