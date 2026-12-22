"""Regressions for the review of CMU phoneme lowering (#4727)."""
import time

import pytest

from test_dub_complete_audio import render_dub  # noqa: F401
from test_pronunciation_phonemes import _row, _switches_on, _use_isolated_db  # noqa: F401
from test_text_normalization_routes import client, fake_engine  # noqa: F401


def _add(client, term, replacement, etype="respelling", **extra):
    res = client.post("/pronunciation", json={
        "term": term, "replacement": replacement, "type": etype, **extra,
    })
    assert res.status_code == 200, res.text


def _cmu_engine(fake_engine, monkeypatch, name="fake-cmu-review"):
    from services import tts_backend

    class FakeCmuEngine(fake_engine):
        id = name
        phoneme_formats = ("cmu",)

    monkeypatch.setitem(tts_backend._REGISTRY, name, FakeCmuEngine)
    return FakeCmuEngine


@pytest.mark.parametrize("engine", [None, "omnivoice"])
def test_unknown_bracket_text_stays_eligible_for_the_dictionary(engine):
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "red"), _row("laughter", "haha"), _row("pause", "pawz")]
    assert apply_pronunciation(
        "[read] [laughter] [pause 500ms] [B EY1 S] read", rows, "en", engine=engine,
    ) == "[red] [laughter] [pause 500ms] [B EY1 S] red"


def test_phonemes_never_nest_inside_unknown_brackets():
    from services.pronunciation import apply_pronunciation

    cmu = _row("read", "R EH1 D", "cmu")
    assert apply_pronunciation("[read] read", [cmu], "en", engine="omnivoice") == "[read] [R EH1 D]"
    both = [cmu, _row("read", "red")]
    assert apply_pronunciation("[read] read", both, "en", engine="omnivoice") == "[red] [R EH1 D]"


def test_saved_terms_naming_a_tag_keep_working():
    from services.pronunciation import apply_pronunciation

    rows = [_row("[breath]", ""), _row("[sic]", "S IH1 K", "cmu")]
    assert apply_pronunciation("a [breath] [sic]", rows, "en", engine="omnivoice") == "a  [S IH1 K]"
    assert apply_pronunciation("a [breath] b", rows, "en") == "a  b"


def test_inert_entries_look_inside_unknown_brackets():
    from services.pronunciation import inert_entries_for_language

    rows = [_row("read", "rɛd", "ipa")]
    assert inert_entries_for_language(rows, "en", engine="omnivoice", text="[read]") == [
        {"term": "read", "type": "ipa"}
    ]


@pytest.mark.parametrize("token", ["\u0130H1", "\u017f", "\u212a"])
def test_cmu_tokens_are_ascii_only(token):
    from services.pronunciation import format_phoneme_markup, phonemes_ok

    assert not phonemes_ok("cmu", token)
    assert format_phoneme_markup("cmu", token) is None
    assert format_phoneme_markup("cmu", "b ey1 s") == "[B EY1 S]"


def test_engine_id_resolves_through_the_synthesis_registry(monkeypatch):
    from services import tts_backend
    from services.pronunciation import phoneme_formats_for_engine

    class NoPhonemes(tts_backend.OmniVoiceBackend):
        phoneme_formats = ()

    # An id the static table also knows: the registered class wins.
    monkeypatch.setitem(tts_backend._REGISTRY, "omnivoice-gguf", NoPhonemes)
    assert phoneme_formats_for_engine("omnivoice-gguf") == ()


def test_preview_honours_the_dictionary_switch(client, monkeypatch, tmp_path):
    _use_isolated_db(monkeypatch, tmp_path, "switch.db")
    _add(client, "gif", "jiff")
    monkeypatch.setenv("OMNIVOICE_PRONUNCIATION", "0")
    res = client.post("/pronunciation/test", json={"text": "gif [[x|yes]]"}).json()
    assert res["substituted"] == "gif yes"
    assert res["applied_terms"] == [] and res["inert_entries"] == []


def test_preview_normalizes_before_the_dictionary(client, monkeypatch, tmp_path):
    _use_isolated_db(monkeypatch, tmp_path, "normalize.db")
    _add(client, "Doctor", "Dok-ter", language="en")
    res = client.post(
        "/pronunciation/test", json={"text": " Dr. Smith ", "language": "en"},
    ).json()
    assert res["substituted"] == "Dok-ter Smith"
    assert res["changed"] is True
    plain = client.post("/pronunciation/test", json={"text": " hi "}).json()
    assert plain["substituted"] == "hi" and plain["changed"] is False


def test_history_and_locked_transcript_hold_words_not_phonemes(
    client, fake_engine, monkeypatch, tmp_path,
):
    db = _use_isolated_db(monkeypatch, tmp_path, "history.db")
    _cmu_engine(fake_engine, monkeypatch)
    monkeypatch.setattr("api.routers.generation.OUTPUTS_DIR", str(tmp_path))
    _add(client, "base", "B EY1 S", "cmu")
    _add(client, "gif", "jiff")
    for stream in ("false", "true"):
        res = client.post("/generate", data={
            "engine": "fake-cmu-review", "language": "English",
            "text": "Play the base gif", "stream": stream,
        })
        assert res.status_code == 200, res.text
        assert fake_engine.calls[-1][0] == "Play the [B EY1 S] jiff"
    with db.db_conn() as conn:
        saved = [r["text"] for r in conn.execute("SELECT text FROM generation_history")]
    assert saved == ["Play the base jiff"] * 2


def test_typed_phoneme_markup_is_never_a_reference_transcript():
    from services.reference_transcript import take_reference_transcript

    assert take_reference_transcript("Play [B EY1 S] now") == ""
    assert take_reference_transcript("Play [laughter] now") == "Play [laughter] now"


def test_prepared_text_exposes_the_readable_words():
    from services.pronunciation import speech_text_preparer, transcript_of

    rows = [_row("base", "B EY1 S", "cmu")]
    prepared = speech_text_preparer(engine="omnivoice", rows=rows)("the base", "en")
    assert (str(prepared), transcript_of(prepared)) == ("the [B EY1 S]", "the base")
    plain = speech_text_preparer(rows=rows)("the base", "en")
    assert type(plain) is str and transcript_of(plain) == "the base"


def test_backup_with_a_pre_validation_cmu_row_still_restores(client, monkeypatch, tmp_path):
    _use_isolated_db(monkeypatch, tmp_path, "restore.db")
    res = client.post("/pronunciation/import", json={
        "entries": [{"term": "foo", "replacement": "FOO", "type": "cmu"}],
    })
    assert res.status_code == 200, res.text
    preview = client.post("/pronunciation/test", json={"text": "foo"}).json()
    assert preview["substituted"] == "foo"
    assert client.post("/pronunciation/import", json={
        "entries": [{"term": "foo", "replacement": "[x]", "type": "cmu"}],
    }).status_code == 400


def test_multiline_emotion_tag_is_not_split():
    from services.chunked_tts import split_text_into_chunks

    tag = "[emotion:very quiet, and\nquite. tense]"
    chunks = split_text_into_chunks("word " * 30 + tag + " word" * 30, max_chars=170)
    assert sum(chunk.count(tag) for chunk in chunks) == 1


@pytest.mark.parametrize("space", ["\u00a0", "\u202f", "\u2007"])
def test_chunks_prefer_a_breaking_space(space):
    from services.chunked_tts import split_text_into_chunks

    number = f"10{space}000"
    chunks = split_text_into_chunks("a" * 30 + " " + number + "b" * 20, max_chars=36)
    assert chunks[0] == "a" * 30
    assert number in chunks[1]


def test_a_run_of_combining_marks_stays_fast():
    from services.chunked_tts import split_text_into_chunks

    started = time.monotonic()
    chunks = split_text_into_chunks("e" + "\u0301" * 100_000, max_chars=800)
    assert "".join(chunks).count("\u0301") == 100_000
    assert time.monotonic() - started < 5.0


def test_short_cue_check_and_render_share_one_engine(render_dub, monkeypatch):
    """The dub resolves its engine once, and judges short cues with that one."""
    from api.routers import dub_generate as dg
    from services import pronunciation

    real_resolve, real_preparer = dg._resolve_dub_execution, pronunciation.speech_text_preparer
    resolved, engines = [], []

    async def resolve():
        resolved.append(await real_resolve())
        return resolved[-1]

    def preparer(**kwargs):
        engines.append(kwargs.get("engine"))
        return real_preparer(**kwargs)

    monkeypatch.setattr(dg, "_resolve_dub_execution", resolve)
    monkeypatch.setattr(pronunciation, "speech_text_preparer", preparer)
    events = render_dub.run(
        segments=[dict(start=0, end=1, text="Hello"), dict(start=1, end=1.02, text="[[label|]]")],
        segment_ids=["first", "gone"],
    )
    assert events[-1]["type"] == "done"
    assert len(resolved) == 1
    backend = resolved[0][1]
    assert engines and all(engine is backend for engine in engines)
