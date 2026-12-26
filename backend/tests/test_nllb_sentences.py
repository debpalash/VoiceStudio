"""NLLB translates one sentence at a time; given a whole line it often dropped the last ones."""
import asyncio

import pytest

from api.routers import dub_translate
from schemas.requests import TranslateRequest
from services import translation_engines

LINE = "The train leaves in 14 minutes. We sold 385 tickets yesterday. The bridge was built in 1967."


class Tokenizer:
    src_lang = None

    def __call__(self, texts, **_):
        return {"input_ids": list(texts)}

    def convert_tokens_to_ids(self, target):
        return target

    def batch_decode(self, tokens, **_):
        return list(tokens)


class Model:
    """Like NLLB: translates the first sentence and stops."""

    def __init__(self):
        self.seen = []

    def generate(self, *, input_ids, forced_bos_token_id, **_):
        self.seen += input_ids
        if any("fail" in text for text in input_ids):
            raise RuntimeError("no memory")
        return ["- " + text.split(". ")[0].rstrip(".").upper() + "." for text in input_ids]


@pytest.fixture
def translate(monkeypatch):
    model = Model()
    monkeypatch.setattr(dub_translate, "_nllb_tokenizer", Tokenizer())
    monkeypatch.setattr(dub_translate, "_nllb_model", model)
    monkeypatch.setattr(dub_translate, "_nllb_device", "cpu")
    monkeypatch.setattr(translation_engines, "is_installed", lambda _: True)
    monkeypatch.setattr(translation_engines, "is_ready", lambda _: True)
    monkeypatch.setattr("services.model_acceptance.ensure_accepted", lambda _: None)
    monkeypatch.setenv("OMNIVOICE_UNLOAD_NLLB", "0")

    def run(*texts):
        request = TranslateRequest(
            provider="nllb", source_lang="en", target_lang="de", quality="fast",
            segments=[{"id": str(i), "text": text} for i, text in enumerate(texts)])
        return asyncio.run(dub_translate.dub_translate(request))["translated"]

    run.model = model
    return run


def test_every_sentence_of_a_line_is_translated(translate):
    rows = translate(LINE, "", "One more sentence here.")
    assert rows == [
        {"id": "0", "text": LINE.upper()},
        {"id": "1", "text": ""},
        {"id": "2", "text": "ONE MORE SENTENCE HERE."},
    ]


def test_a_line_with_a_failed_sentence_is_reported_whole(translate):
    line = "The train leaves in 14 minutes. This sentence will fail. The bridge was built in 1967."
    good, bad = translate(LINE, line)
    assert good == {"id": "0", "text": LINE.upper()}
    assert bad["text"] == line and bad["error"] == "no memory"


@pytest.mark.parametrize("answer, error", [("- ", "empty translation"), ("-", "empty translation"),
                                           (MemoryError(), "MemoryError")])
def test_a_sentence_that_came_back_empty_or_failed_without_a_message(translate, monkeypatch, answer, error):
    def generate(*, input_ids, **_):
        if any("385" in text for text in input_ids) and isinstance(answer, Exception):
            raise answer
        return [answer if "385" in text else "Good." for text in input_ids]

    monkeypatch.setattr(translate.model, "generate", generate)
    row, = translate(LINE)
    assert row["text"] == LINE and row["error"] == error


def test_a_dash_the_line_has_itself_is_kept(translate):
    assert translate("- Please come in now.")[0]["text"].startswith("- ")


def test_short_sentences_are_translated_on_their_own(translate):
    """Kept with a neighbour, NLLB dropped "Stop!" and "Thanks!"."""
    translate("Stop! Come here now. Thanks!")
    assert translate.model.seen == ["Stop!", "Come here now.", "Thanks!"]


def test_no_space_after_a_full_width_stop(translate, monkeypatch):
    monkeypatch.setattr(translate.model, "generate", lambda *, input_ids, **_: ["\u597d\u3002"] * len(input_ids))
    assert translate("One is here. Two is here.")[0]["text"] == "\u597d\u3002\u597d\u3002"
