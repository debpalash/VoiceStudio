"""A dub line with its own language is refined, fitted and planned in that one (#5129)."""
from __future__ import annotations

import asyncio

import pytest

from schemas.requests import TranslateRequest, TranslateSegment


@pytest.mark.parametrize("quality", ["cinematic", "autofit"])
def test_each_line_is_refined_and_fitted_in_its_own_language(monkeypatch, quality):
    from api.routers import dub_translate
    from services import duration_planner, speech_rate, translator

    refined, fitted, predicted, planned = {}, {}, {}, []

    def refine(src, lit, *, target_lang, dialect_hint=None, **_):
        refined[lit] = (target_lang, dialect_hint)
        return {"text": lit, "literal": lit}

    async def fit(items, **_):
        fitted.update({text: target for _, text, _, target, *_ in items})
        return {}

    real_ratio, real_plan = speech_rate.rate_ratio, duration_planner.classify_segments

    def ratio(text, slot, target, *rest):
        predicted[text] = target
        return real_ratio(text, slot, target, *rest)

    def plan(segs, target, **kwargs):
        planned.append(target)
        return real_plan(segs, target, **kwargs)

    monkeypatch.setattr(dub_translate, "cinematic_available", lambda: True)
    monkeypatch.setattr(translator, "cinematic_refine_sync", refine)
    monkeypatch.setattr(speech_rate, "adjust_for_slot_many", fit)
    monkeypatch.setattr(speech_rate, "rate_ratio", ratio)
    monkeypatch.setattr(duration_planner, "classify_segments", plan)
    segment = {"slot_seconds": 2.0}
    req = TranslateRequest(
        source_lang="de", target_lang="es", dialect="es-MX", quality=quality, provider="google",
        segments=[
            TranslateSegment(id="1", text="Hallo", start=0.0, end=2.0, **segment),
            TranslateSegment(id="2", text="Danke", start=2.0, end=4.0, target_lang="en", **segment),
        ])
    rows = [{"id": "1", "text": "Hola"}, {"id": "2", "text": "Thank you"}]

    async def run():
        return await dub_translate._maybe_cinematic(rows, req, "de", asyncio.get_running_loop())

    out = asyncio.run(run())
    want = {"Hola": "es", "Thank you": "en"}
    assert {text: target for text, (target, _) in refined.items()} == want
    assert refined["Hola"][1] and not refined["Thank you"][1]  # Mexican Spanish is not for English
    assert fitted == want and predicted == want
    assert sorted(planned) == ["en", "es"]
    assert all(row["plan"] for row in out["translated"])
