"""Phase 2 phoneme lowering, capability parity, and graceful respelling fallback.

Covers:
  * Capability parity across OmniVoice adapters (in-process, subprocess, MPS
    subprocess, GGUF) and ``list_backends()``.
  * Preserved Phase 1 baseline when ``engine`` is omitted or unsupported.
  * CMU lowering to ``[TOKEN1 TOKEN2]`` on OmniVoice engines (normalized case
    and whitespace, single-pass non-rescanning safety, malformed DB row guard).
  * Precedence with ``respelling`` fallbacks across scopes and contexts.
  * Contextual homographs (``preceded_by`` / ``followed_by``) paired with CMU
    entries and ``_MATCHER_CACHE`` key isolation across engines.
  * Synthesis routes (``/pronunciation/test``, ``/generate``,
    ``/v1/audio/speech``, ``/tools/incremental``, ``tts_stream``) and chunkers
    keeping ``[B EY1 S]`` intact.
"""
import asyncio
import importlib
import random
import time
import unicodedata
import pytest
import torch

from test_text_normalization_routes import client, fake_engine  # noqa: F401


@pytest.fixture(autouse=True)
def _switches_on(monkeypatch):
    """These tests describe the default switches, whatever the shell exports."""
    monkeypatch.setenv("OMNIVOICE_PRONUNCIATION", "1")
    monkeypatch.setenv("OMNIVOICE_TEXT_NORMALIZATION", "1")


def _use_isolated_db(monkeypatch, tmp_path, filename: str):
    db = importlib.import_module("core.db")
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / filename))
    db.ensure_schema()
    return db


def _row(
    term,
    replacement,
    etype="respelling",
    language="*",
    enabled=1,
    profile_id="",
    preceded_by="",
    followed_by="",
):
    return {
        "term": term,
        "replacement": replacement,
        "type": etype,
        "language": language,
        "enabled": enabled,
        "profile_id": profile_id,
        "preceded_by": preceded_by,
        "followed_by": followed_by,
    }


def test_omnivoice_variants_declare_cmu_and_match_list_backends():
    from engines.omnivoice_gguf.backend import OmniVoiceGGUFBackend
    from engines.omnivoice_subprocess import (
        OmniVoiceMPSSubprocessBackend,
        OmniVoiceSubprocessBackend,
    )
    from services import tts_backend
    from services.pronunciation import OMNIVOICE_PHONEME_FORMATS, phoneme_formats_for_engine

    by_id = {entry["id"]: entry for entry in tts_backend.list_backends(include_hidden=True)}
    for bid in ("omnivoice", "omnivoice-subprocess", "omnivoice-gguf"):
        assert by_id[bid]["phoneme_formats"] == list(OMNIVOICE_PHONEME_FORMATS)
        assert phoneme_formats_for_engine(bid) == ("cmu",)

    for cls in (
        tts_backend.OmniVoiceBackend,
        OmniVoiceSubprocessBackend,
        OmniVoiceMPSSubprocessBackend,
        OmniVoiceGGUFBackend,
    ):
        assert cls.phoneme_formats == OMNIVOICE_PHONEME_FORMATS
        assert phoneme_formats_for_engine(cls) == ("cmu",)

    for non_phoneme in ("kittentts", "cosyvoice", "voxcpm2", "sherpa-onnx", "gpt-sovits", "moss-tts-nano"):
        assert by_id[non_phoneme]["phoneme_formats"] == []
        assert phoneme_formats_for_engine(non_phoneme) == ()


@pytest.mark.parametrize(
    "engine",
    ["omnivoice", "omnivoice-subprocess", "omnivoice-mps-subprocess", "omnivoice-gguf"],
)
def test_cmu_lowers_to_omnivoice_brackets(engine):
    from services.pronunciation import (
        active_terms_for_language,
        apply_pronunciation,
        inert_entries_for_language,
    )

    rows = [_row("base", "  b ey1   s ", etype="cmu", language="en")]
    assert apply_pronunciation("Play the base guitar.", rows, "English", engine=engine) == (
        "Play the [B EY1 S] guitar."
    )
    assert active_terms_for_language(rows, "en", engine=engine) == ["base"]
    assert inert_entries_for_language(rows, "en", engine=engine) == []


def test_cmu_stays_inert_without_engine_or_on_non_phoneme_engine():
    from services.pronunciation import (
        active_terms_for_language,
        apply_pronunciation,
        inert_entries_for_language,
    )

    rows = [_row("base", "B EY1 S", etype="cmu", language="en")]
    for engine in (None, "kittentts", "cosyvoice", "voxcpm2", "sherpa-onnx"):
        assert apply_pronunciation("Play the base guitar.", rows, "en", engine=engine) == (
            "Play the base guitar."
        )
        assert active_terms_for_language(rows, "en", engine=engine) == []
        assert inert_entries_for_language(rows, "en", engine=engine) == [
            {"term": "base", "type": "cmu"}
        ]


def test_ipa_remains_inert_even_on_omnivoice():
    from services.pronunciation import apply_pronunciation, inert_entries_for_language

    rows = [
        _row("gif", "dʒɪf", etype="ipa", language="en"),
        _row("base", "B EY1 S", etype="cmu", language="en"),
    ]
    assert apply_pronunciation("a gif and base", rows, "en", engine="omnivoice") == (
        "a gif and [B EY1 S]"
    )
    assert inert_entries_for_language(rows, "en", engine="omnivoice") == [
        {"term": "gif", "type": "ipa"}
    ]


def test_respelling_fallback_with_cmu_across_order_and_scopes():
    from services.pronunciation import apply_pronunciation

    # Even when the respelling fallback is added AFTER CMU in the same scope,
    # OmniVoice picks CMU while non-phoneme engines fall back cleanly to respelling.
    rows = [
        _row("base", "B EY1 S", etype="cmu", language="en"),
        _row("base", "bayss", etype="respelling", language="en"),
    ]
    assert apply_pronunciation("the base", rows, "en", engine="omnivoice") == "the [B EY1 S]"
    assert apply_pronunciation("the base", rows, "en", engine="kittentts") == "the bayss"

    # A higher-specificity voice respelling still overrides a lower-scope global CMU row.
    scoped = [
        _row("base", "B EY1 S", etype="cmu", language="*"),
        _row("base", "custom-voice-bass", etype="respelling", language="en", profile_id="V1"),
    ]
    assert apply_pronunciation("the base", scoped, "en", profile_id="V1", engine="omnivoice") == (
        "the custom-voice-bass"
    )
    assert apply_pronunciation("the base", scoped, "en", profile_id="V2", engine="omnivoice") == (
        "the [B EY1 S]"
    )


def test_contextual_homograph_with_cmu_and_rescan_safety():
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "R IY1 D", etype="cmu", language="en", preceded_by="will, to"),
        _row("read", "R EH1 D", etype="cmu", language="en", preceded_by="have, had"),
        # Must never rescan tokens emitted inside [R IY1 D] or [R EH1 D].
        _row("IY1", "wrong", etype="respelling", language="en"),
        _row("D", "wrong", etype="respelling", language="en"),
    ]
    text = "I have read it and I will read it."
    assert apply_pronunciation(text, rows, "en", engine="omnivoice") == (
        "I have [R EH1 D] it and I will [R IY1 D] it."
    )
    assert apply_pronunciation(text, rows, "en", engine="cosyvoice") == text

    # Same-scope fallback: contextual respelling wins against unconditional CMU,
    # while contextual CMU wins against contextual respelling of equal specificity.
    mixed = [
        _row("read", "reed", etype="respelling", language="en", preceded_by="will"),
        _row("read", "R IY1 D", etype="cmu", language="en", preceded_by="will"),
        _row("read", "R EH1 D", etype="cmu", language="en"),
    ]
    assert apply_pronunciation("I will read and read", mixed, "en", engine="omnivoice") == (
        "I will [R IY1 D] and [R EH1 D]"
    )
    assert apply_pronunciation("I will read and read", mixed, "en", engine="kittentts") == (
        "I will reed and read"
    )


def test_matcher_cache_is_isolated_by_engine_phoneme_support():
    from services.pronunciation import apply_pronunciation

    rows = [_row("base", "B EY1 S", etype="cmu", language="en")]
    assert apply_pronunciation("the base", rows, "en", engine="omnivoice") == "the [B EY1 S]"
    assert apply_pronunciation("the base", rows, "en", engine="kittentts") == "the base"
    assert apply_pronunciation("the base", rows, "en", engine="omnivoice-gguf") == "the [B EY1 S]"


def test_malformed_stored_cmu_row_never_emits_garbage_brackets():
    from services.pronunciation import apply_pronunciation

    # Simulates a corrupted DB row bypassing /pronunciation POST validation.
    rows = [_row("base", "[bad|cmu!!]", etype="cmu", language="en")]
    assert apply_pronunciation("the base", rows, "en", engine="omnivoice") == "the base"


def test_lowered_cmu_brackets_survive_markup_and_chunkers():
    from services.chunked_tts import split_text_into_chunks
    from services.generate_markup import JoinOptions, plan_spans
    from services.pronunciation import apply_pronunciation
    from services.sentence_chunker import SentenceChunker
    from services.text_normalization import normalize_for_tts

    rows = [_row("base", "B EY1 S", etype="cmu", language="en")]
    normalized = normalize_for_tts("Play 2 base guitars cleanly.", "English")
    prepared = apply_pronunciation(normalized, rows, "English", engine="omnivoice")
    assert prepared == "Play two [B EY1 S] guitars cleanly."

    spans = plan_spans(prepared, JoinOptions())
    assert [s.text for s in spans] == ["Play two [B EY1 S] guitars cleanly."]

    # A bracketed phoneme near the chunk limit must never be split mid-bracket.
    long_text = "word " * 155 + "[B EY1 S] trailing sentence."
    chunks = split_text_into_chunks(long_text, max_chars=200)
    assert any("[B EY1 S]" in chunk for chunk in chunks)

    chunker = SentenceChunker(language="en")
    sents = chunker.push(prepared)
    sents.extend(chunker.flush())
    assert sents == ["Play two [B EY1 S] guitars cleanly."]


def test_pronunciation_test_endpoint_honors_engine_and_defaults_to_active(
    client, monkeypatch, tmp_path,
):
    _use_isolated_db(monkeypatch, tmp_path, "pronunciation_endpoint.db")
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    assert client.post(
        "/pronunciation",
        json={"term": "base", "replacement": "B EY1 S", "type": "cmu", "language": "en"},
    ).status_code == 200
    assert client.post(
        "/pronunciation",
        json={"term": "gif", "replacement": "dʒɪf", "type": "ipa", "language": "en"},
    ).status_code == 200

    # Active engine is omnivoice -> CMU applies, only IPA remains inert.
    default_res = client.post(
        "/pronunciation/test", json={"text": "base gif", "language": "en"}
    ).json()
    assert default_res["engine"] == "omnivoice"
    assert default_res["phoneme_formats"] == ["cmu"]
    assert default_res["substituted"] == "[B EY1 S] gif"
    assert default_res["changed"] is True
    assert default_res["applied_terms"] == ["base"]
    assert default_res["inert_entries"] == [{"term": "gif", "type": "ipa"}]

    # Selecting a non-CMU engine keeps text untouched and reports both IPA and CMU inert.
    kitten_res = client.post(
        "/pronunciation/test", json={"text": "base gif", "language": "en", "engine": "kittentts"}
    ).json()
    assert kitten_res["engine"] == "kittentts"
    assert kitten_res["phoneme_formats"] == []
    assert kitten_res["substituted"] == "base gif"
    assert kitten_res["changed"] is False
    assert kitten_res["applied_terms"] == []
    assert kitten_res["inert_entries"] == [
        {"term": "base", "type": "cmu"},
        {"term": "gif", "type": "ipa"},
    ]


def test_synthesis_routes_lower_cmu_only_for_phoneme_capable_engines(
    client, fake_engine, monkeypatch, tmp_path,
):
    _use_isolated_db(monkeypatch, tmp_path, "pronunciation_synthesis.db")
    tts_backend = importlib.import_module("services.tts_backend")
    tools_router = importlib.import_module("api.routers.tools")

    assert client.post(
        "/pronunciation",
        json={"term": "base", "replacement": "B EY1 S", "type": "cmu", "language": "en"},
    ).status_code == 200
    assert client.post(
        "/pronunciation",
        json={"term": "base", "replacement": "bayss", "type": "respelling", "language": "en"},
    ).status_code == 200

    generated = tmp_path / "generated"
    generated.mkdir()
    monkeypatch.setattr("api.routers.generation.OUTPUTS_DIR", str(generated))

    # Give one fake backend class CMU support and another none to assert both paths on real routes.
    class FakeCmuEngine(fake_engine):
        id = "fake-cmu-route"
        phoneme_formats = ("cmu",)

    monkeypatch.setitem(tts_backend._REGISTRY, "fake-cmu-route", FakeCmuEngine)

    res_cmu = client.post("/generate", data={
        "engine": "fake-cmu-route",
        "language": "English",
        "text": "Play the base guitar",
        "seed": "42",
    })
    assert res_cmu.status_code == 200, res_cmu.text
    assert fake_engine.calls[-1][0] == "Play the [B EY1 S] guitar"

    # Route without phoneme support falls back cleanly to respelling.
    res_plain = client.post("/generate", data={
        "engine": "fake-norm-route",
        "language": "English",
        "text": "Play the base guitar",
        "seed": "42",
    })
    assert res_plain.status_code == 200, res_plain.text
    assert fake_engine.calls[-1][0] == "Play the bayss guitar"

    # OpenAI-compatible route also lowers CMU when engine honors it.
    res_oai = client.post("/v1/audio/speech", json={
        "model": "fake-cmu-route",
        "input": "Play the base guitar",
        "language": "en",
        "response_format": "wav",
    })
    assert res_oai.status_code == 200, res_oai.text
    assert fake_engine.calls[-1][0] == "Play the [B EY1 S] guitar"

    # Streaming route lowers CMU before splitting sentences.
    stream_mod = importlib.import_module("api.routers.tts_stream")

    async def stream_run():
        return [chunk async for chunk in stream_mod.synthesize_stream(
            "Play the base guitar.", language="en", engine="fake-cmu-route",
        )]

    assert asyncio.run(stream_run())
    assert fake_engine.calls[-1][0] == "Play the [B EY1 S] guitar."

    # Incremental planning hashes reflect whether active engine honors CMU.
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    plan_omni = tools_router.plan_incremental(
        tools_router.IncrementalReq(segments=[{"id": "s1", "text": "the base"}], lang="en")
    )
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "kittentts")
    plan_kitten = tools_router.plan_incremental(
        tools_router.IncrementalReq(segments=[{"id": "s1", "text": "the base"}], lang="en")
    )
    assert plan_omni["fingerprints"]["s1"] != plan_kitten["fingerprints"]["s1"]


def test_chunked_tts_never_splits_inside_phoneme_or_tag_brackets():
    from services.chunked_tts import split_text_into_chunks

    prefix = "word " * 8
    tag = "[B EY1 S]"
    text = prefix + tag + " tail"

    # Space fallback inside a tag that finishes at max_chars must step outside '['.
    chunks_fit = split_text_into_chunks(text, max_chars=49)
    assert chunks_fit == ["word word word word word word word word", "[B EY1 S] tail"]

    # Tag straddling max_chars (closing ']' beyond max_chars) must stay intact too.
    chunks_straddle = split_text_into_chunks(text, max_chars=46)
    assert chunks_straddle == ["word word word word word word word word", "[B EY1 S] tail"]

    # Hard cut without spaces still steps before '[' when a prefix exists.
    hard_chunks = split_text_into_chunks("aaaaaaaaaa[B EY1 S]", max_chars=15)
    assert hard_chunks == ["aaaaaaaaaa", "[B EY1 S]"]


def test_pronunciation_test_filters_inert_entries_to_matching_text_and_context(
    client, monkeypatch, tmp_path,
):
    _use_isolated_db(monkeypatch, tmp_path, "pronunciation_inert_filter.db")
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")

    assert client.post(
        "/pronunciation",
        json={"term": "base", "replacement": "B EY1 S", "type": "cmu", "language": "en"},
    ).status_code == 200
    assert client.post(
        "/pronunciation",
        json={"term": "gif", "replacement": "dʒɪf", "type": "ipa", "language": "en"},
    ).status_code == 200
    assert client.post(
        "/pronunciation",
        json={"term": "read", "replacement": "ɹɛd", "type": "ipa", "language": "en", "preceded_by": "will"},
    ).status_code == 200

    # Sentence without 'gif' or 'read' must not warn about them.
    res_base = client.post(
        "/pronunciation/test", json={"text": "The base is ready.", "language": "en"}
    ).json()
    assert res_base["substituted"] == "The [B EY1 S] is ready."
    assert res_base["inert_entries"] == []

    # Contextual IPA entry stays silent when preceded_by is absent.
    res_no_ctx = client.post(
        "/pronunciation/test", json={"text": "I read it.", "language": "en"}
    ).json()
    assert res_no_ctx["inert_entries"] == []

    # Matching preceded_by reports 'read', while inline [[gif|jiff]] does not trigger 'gif'.
    res_ctx = client.post(
        "/pronunciation/test", json={"text": "I will read the [[gif|jiff]].", "language": "en"}
    ).json()
    assert res_ctx["substituted"] == "I will read the jiff."
    assert res_ctx["inert_entries"] == [{"term": "read", "type": "ipa"}]


def test_strict_cmu_arpabet_validation_rejects_bogus_tokens(client, monkeypatch, tmp_path):
    _use_isolated_db(monkeypatch, tmp_path, "pronunciation_cmu_validation.db")
    from services.pronunciation import format_phoneme_markup
    from services.pronunciation_pls import phonemes_ok

    for valid in ("AA0 L P HH AA0 N", "b ey1 s", "jh ih1 f", "N AH0 V", "DH AH0"):
        assert phonemes_ok("cmu", valid) is True
        assert format_phoneme_markup("cmu", valid) is not None

    for bogus in ("FOO", "B1", "XYZ2", "GH", "B EY1 S FOO"):
        assert phonemes_ok("cmu", bogus) is False
        assert format_phoneme_markup("cmu", bogus) is None
        res = client.post(
            "/pronunciation",
            json={"term": "x", "replacement": bogus, "type": "cmu", "language": "en"},
        )
        assert res.status_code == 400
        assert bogus.split()[-1] in res.json()["detail"]


def test_inert_entries_deduplicates_overlapping_scopes():
    from services.pronunciation import inert_entries_for_language

    rows = [
        _row("gif", "dʒɪf", etype="ipa", language="*"),
        _row("gif", "ɡɪf", etype="ipa", language="en"),
        _row("GIF", "dʒɪf", etype="ipa", language="en"),
    ]
    assert inert_entries_for_language(rows, "en") == [{"term": "gif", "type": "ipa"}]
    assert inert_entries_for_language(rows, "en", text="Send a GIF.") == [{"term": "gif", "type": "ipa"}]


def test_telephony_speech_key_and_load_dict_honor_engine(client, monkeypatch, tmp_path):
    from services.pronunciation import load_dict_for_request
    from services.telephony.session import _speech_key

    _use_isolated_db(monkeypatch, tmp_path, "pronunciation_telephony.db")

    entry = client.post(
        "/pronunciation",
        json={"term": "timbre", "replacement": "T AE1 M B ER0", "type": "cmu", "language": "en"},
    ).json()
    assert load_dict_for_request("en").get("timbre") is None
    assert load_dict_for_request("en", engine="omnivoice").get("timbre") == "[T AE1 M B ER0]"

    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    key_omni = _speech_key("Rich timbre", "", "", "en")
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "kittentts")
    key_kitten = _speech_key("Rich timbre", "", "", "en")
    assert key_omni[0] == "Rich [T AE1 M B ER0]"
    assert key_kitten[0] == "Rich timbre"
    assert key_omni != key_kitten

    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    client.put(f"/pronunciation/{entry['id']}", json={"replacement": "T IH1 M B ER0"})
    key_omni_updated = _speech_key("Rich timbre", "", "", "en")
    assert key_omni_updated[0] == "Rich [T IH1 M B ER0]"
    assert key_omni_updated != key_omni


def test_unicode_scripts_multilingual_pronunciation_and_inert_boundaries():
    from services.pronunciation import apply_pronunciation, inert_entries_for_language

    cjk_word = chr(0x4E2D) + chr(0x6587)
    kana_word = chr(0x3053) + chr(0x3093)
    hangul_word = chr(0xD55C) + chr(0xAE00)

    # Global loanword CMU + per-language contextual respellings & IPA inert probes.
    rows = [
        _row("base", "B EY1 S", etype="cmu", language="*"),
        _row("غالب", "غَالِب", etype="respelling", language="ur", preceded_by="حضرت"),
        _row("غالب", "ghaalib", etype="respelling", language="ur"),
        _row("می\u200cخواهم", "می\u200cخاهَم", etype="respelling", language="fa"),
        _row("\u0915\u0940", "k iː", etype="ipa", language="hi"),
        _row("বাংলা", "baŋla", etype="ipa", language="bn"),
        _row("தமிழ்", "t̪amiɻ", etype="ipa", language="ta"),
        _row("สวัสดี", "sa.wat.diː", etype="ipa", language="th"),
        _row("привет", "prʲɪˈvʲet", etype="ipa", language="ru"),
        _row("λόγος", "loɣos", etype="ipa", language="el"),
        _row("café", "kafe", etype="ipa", language="fr"),
        _row("cafe\u0301", "kafe", etype="ipa", language="fr"),
        _row("GIF", "dʒɪf", etype="ipa", language="*"),
        _row("gıf", "ɡɪf", etype="ipa", language="tr"),
        _row("Straße", "ʃtʁaːsə", etype="ipa", language="de"),
        _row("STRASSE", "ʃtʁasə", etype="ipa", language="de"),
        _row(cjk_word, "ʈʂʊŋwən", etype="ipa", language="zh"),
        _row(kana_word, "kon", etype="ipa", language="ja"),
        _row(hangul_word, "hanɡɯl", etype="ipa", language="ko"),
    ]

    # Urdu contextual disambiguation + Arabic punctuation + global CMU loanword.
    ur_text = "حضرت غالب کا شعر، اور base بھی دیکھیں۔"
    assert apply_pronunciation(ur_text, rows, "ur", engine="omnivoice") == (
        "حضرت غَالِب کا شعر، اور [B EY1 S] بھی دیکھیں۔"
    )
    assert apply_pronunciation("غالب اور base", rows, "ur", engine="omnivoice") == (
        "ghaalib اور [B EY1 S]"
    )
    # Non-OmniVoice keeps respelling and ignores CMU cleanly across scripts.
    assert apply_pronunciation("من می\u200cخواهم base", rows, "fa", engine="kittentts") == (
        "من می\u200cخاهَم base"
    )
    assert apply_pronunciation("\u0915\u0902\u092a\u094d\u092f\u0942\u091f\u0930 base", rows, "hi", engine="omnivoice") == (
        "\u0915\u0902\u092a\u094d\u092f\u0942\u091f\u0930 [B EY1 S]"
    )

    # Hindi combining-mark word boundary: "\u0915\u0940" inside "\u0915\u0940\u092e\u0924" must NOT trigger inert!
    assert inert_entries_for_language(rows, "hi", engine="omnivoice", text="\u0907\u0938\u0915\u0940 \u0915\u0940\u092e\u0924 \u0915\u092e \u0939\u0948\u0964") == []
    assert inert_entries_for_language(rows, "hi", engine="omnivoice", text="\u092f\u0939 \u0915\u0940 \u0915\u093f\u0924\u093e\u092c \u0939\u0948\u0964") == [
        {"term": "\u0915\u0940", "type": "ipa"}
    ]

    # NFD combining accent boundary: "cafe\u0301" must not match inside "cafe\u0301s".
    assert inert_entries_for_language(rows, "fr", engine="omnivoice", text="Les cafe\u0301s.") == []
    assert [e["term"].lower() for e in inert_entries_for_language(rows, "fr", engine="omnivoice", text="Un café.")] == ["café"]

    # Turkish regex case equivalence deduplicates GIF vs gıf.
    tr_inert = inert_entries_for_language(rows, "tr", engine="omnivoice", text="Bir gıf")
    assert len(tr_inert) == 1

    # German sharp-s distinction: Straße vs STRASSE remain distinct in inert reporting.
    de_inert = inert_entries_for_language(rows, "de", engine="omnivoice", text="Straße STRASSE")
    assert de_inert == [
        {"term": "Straße", "type": "ipa"},
        {"term": "STRASSE", "type": "ipa"},
    ]

    # Bengali, Tamil, Thai, Russian, Greek, CJK, Kana, Hangul all match cleanly without corrupting scripts.
    assert inert_entries_for_language(rows, "bn", engine="omnivoice", text="আমরা বাংলা বলি\u0964") == [{"term": "বাংলা", "type": "ipa"}]
    assert inert_entries_for_language(rows, "ta", engine="omnivoice", text="தமிழ் அழகு") == [{"term": "தமிழ்", "type": "ipa"}]
    assert inert_entries_for_language(rows, "th", engine="omnivoice", text="พูดสวัสดีครับ") == [{"term": "สวัสดี", "type": "ipa"}]
    assert inert_entries_for_language(rows, "ru", engine="omnivoice", text="Скажи привет.") == [{"term": "привет", "type": "ipa"}]
    assert inert_entries_for_language(rows, "el", engine="omnivoice", text="Ο λόγος είναι.") == [{"term": "λόγος", "type": "ipa"}]
    assert inert_entries_for_language(rows, "zh", engine="omnivoice", text=f"\u5b66{cjk_word}") == [{"term": cjk_word, "type": "ipa"}]
    assert inert_entries_for_language(rows, "ja", engine="omnivoice", text=kana_word) == [{"term": kana_word, "type": "ipa"}]
    assert inert_entries_for_language(rows, "ko", engine="omnivoice", text=f"{hangul_word} \uacf5\ubd80") == [{"term": hangul_word, "type": "ipa"}]


def test_chunked_tts_unicode_hard_cut_brackets_and_combining_marks():
    from services.chunked_tts import split_text_into_chunks

    # Off-by-one: '[' right at index max_chars - 1 steps before '[' cleanly.
    chunks_open = split_text_into_chunks("aaaaaaaaa[B EY1 S]", max_chars=10)
    assert chunks_open == ["aaaaaaaaa", "[B EY1 S]"]

    # Off-by-one: ']' right at index max_chars - 1 keeps the tag whole in chunk 1.
    chunks_close = split_text_into_chunks("aaaaaaaaa[B EY1 S]tail", max_chars=18)
    assert chunks_close == ["aaaaaaaaa[B EY1 S]", "tail"]

    # Unicode whitespace (NBSP \u00a0, fullwidth space \u3000) splits cleanly around [B EY1 S].
    nbsp_text = ("aaaa\u00a0" * 5) + "[B EY1 S]\u3000tail"
    nbsp_chunks = split_text_into_chunks(nbsp_text, max_chars=30)
    assert any("[B EY1 S]" in c for c in nbsp_chunks)

    # Hard cuts on combining-mark runs (Urdu harakat, Hindi matra, NFD accents) never orphan M* marks.
    for sample in (
        "ق\u064eل\u064eم\u064f" * 8,
        "\u0915\u0940\u092e\u0924" * 8,
        "e\u0301a\u0300" * 12,
    ):
        for limit in (5, 7, 11):
            chunks = split_text_into_chunks(sample, max_chars=limit)
            assert "".join(chunks) == sample
            for c in chunks:
                assert not unicodedata.category(c[0]).startswith("M")


def test_multilingual_chunk_and_phoneme_fuzz_1000_cases():
    from services.chunked_tts import split_text_into_chunks
    from services.pronunciation import apply_pronunciation

    rng = random.Random(2026)
    cjk_tok = chr(0x6D4B) + chr(0x8BD5)
    rows = [
        _row("base", "B EY1 S", etype="cmu", language="*"),
        _row("data", "D EY1 T AH0", etype="cmu", language="*"),
        _row("غالب", "غَالِب", etype="respelling", language="*"),
        _row("می\u200cخواهم", "می\u200cخاهَم", etype="respelling", language="*"),
    ]
    tokens = [
        "قاری", "غالب", "کا", "کلام۔", "اور", "بیس", "می\u200cخواهم", "أَسَاسُ",
        "\u0936\u092c\u094d\u0926", "\u0915\u0940\u092e\u0924", "বাংলা", "தமிழ்", "İNDEX", "gıf", "Straße", "café",
        "cafe\u0301", "привет", "λόγος", cjk_tok, "base", "data", "[[gif|jiff]]",
        "[pause 300ms]", "3,5", "e.g.", "3.5",
    ]
    protected = ("[B EY1 S]", "[D EY1 T AH0]", "[pause 300ms]")
    seps = [" ", " ", "\u00a0", "، ", "۔ ", "\u0964 "]

    for _ in range(1000):
        parts = [rng.choice(tokens) for _ in range(rng.randint(8, 28))]
        raw = "".join(t + (rng.choice(seps) if idx < len(parts) - 1 else "") for idx, t in enumerate(parts))
        spoken = apply_pronunciation(raw, rows, "Auto", engine="omnivoice")
        assert "[[" not in spoken and "]]" not in spoken
        expected_counts = {tag: spoken.count(tag) for tag in protected}
        for max_chars in (45, 90):
            chunks = split_text_into_chunks(spoken, max_chars=max_chars)
            # Per chunk: rejoining would repair a tag split at its own space.
            for tag, count in expected_counts.items():
                assert sum(c.count(tag) for c in chunks) == count
            for c in chunks:
                assert not unicodedata.category(c[0]).startswith("M")


def test_language_scoped_native_respelling_overrides_global_cmu():
    from services.pronunciation import apply_pronunciation

    flat_rows = [
        _row("base", "B EY1 S", etype="cmu", language="*"),
        _row("data", "D EY1 T AH0", etype="cmu", language="*"),
        # Language-scoped native retroflex respellings override global CMU cleanly.
        _row("data", "ڈیٹا", etype="respelling", language="ur"),
        _row("data", "\u0921\u0947\u091f\u093e", etype="respelling", language="hi"),
        _row("data", "ডেটা", etype="respelling", language="bn"),
    ]
    # Also exercise contextual matcher path alongside the flat path above.
    ctx_rows = [*flat_rows, _row("read", "red", etype="respelling", language="en", preceded_by="yesterday")]

    for rows in (flat_rows, ctx_rows):
        assert apply_pronunciation("Yesterday read the base data.", rows, "en", engine="omnivoice") == (
            "Yesterday red the [B EY1 S] [D EY1 T AH0]."
            if rows is ctx_rows
            else "Yesterday read the [B EY1 S] [D EY1 T AH0]."
        )
        assert apply_pronunciation("base اور data سمجھایا۔", rows, "ur", engine="omnivoice") == (
            "[B EY1 S] اور ڈیٹا سمجھایا۔"
        )
        assert apply_pronunciation("base \u0914\u0930 data \u0938\u092e\u091d\u093e \u0939\u0948\u0964", rows, "hi", engine="omnivoice") == (
            "[B EY1 S] \u0914\u0930 \u0921\u0947\u091f\u093e \u0938\u092e\u091d\u093e \u0939\u0948\u0964"
        )
        assert apply_pronunciation("base এবং data নিয়ে\u0964", rows, "bn", engine="omnivoice") == (
            "[B EY1 S] এবং ডেটা নিয়ে\u0964"
        )


def test_legacy_malformed_cmu_row_falls_back_and_surfaces_as_inert():
    from services.pronunciation import apply_pronunciation, inert_entries_for_language

    # Rows saved before strict ARPABET validation fall back cleanly and remain visible as inert.
    literal_only = [_row("foo", "FOO", etype="cmu", language="en")]
    assert apply_pronunciation("foo", literal_only, "en", engine="omnivoice") == "foo"
    assert inert_entries_for_language(literal_only, "en", engine="omnivoice", text="foo") == [
        {"term": "foo", "type": "cmu"}
    ]

    with_respelling = [
        _row("foo", "B1", etype="cmu", language="en"),
        _row("foo", "fooo", etype="respelling", language="en"),
    ]
    assert apply_pronunciation("say foo", with_respelling, "en", engine="omnivoice") == "say fooo"
    assert inert_entries_for_language(with_respelling, "en", engine="omnivoice", text="say foo") == [
        {"term": "foo", "type": "cmu"}
    ]


def test_inert_prefilter_large_dictionary_exact_and_no_overlap_hiding():
    from services.pronunciation import inert_entries_for_language

    rows = [_row(f"unmatched{i}", "tɛst", etype="ipa", language="en") for i in range(1000)]
    rows.extend([
        _row("Dr", "dɒktər", etype="ipa", language="en"),
        _row("Dr. Smith", "dɒktər smɪθ", etype="ipa", language="en"),
        _row("lead", "lɛd", etype="ipa", language="en", followed_by="pipe"),
        _row("alpha", "ælfə", etype="ipa", language="en"),
    ])
    assert inert_entries_for_language(
        rows, "en", engine="omnivoice", text="Call Dr. Smith and lead singer about alpha."
    ) == [
        {"term": "Dr", "type": "ipa"},
        {"term": "Dr. Smith", "type": "ipa"},
        {"term": "alpha", "type": "ipa"},
    ]


def test_phoneme_formats_for_engine_set_order_is_deterministic():
    from services.pronunciation import phoneme_formats_for_engine

    class SetAdapter:
        phoneme_formats = frozenset({"cmu", "ipa", " CMU "})

    assert phoneme_formats_for_engine(SetAdapter) == ("cmu", "ipa")


def test_pronunciation_modules_have_acyclic_imports_and_preserve_reexports():
    import ast
    from pathlib import Path
    from services import pronunciation, pronunciation_pls

    assert pronunciation_pls.CMU_TOKEN is pronunciation.CMU_TOKEN
    assert pronunciation_pls.IPA_BAD is pronunciation.IPA_BAD
    assert pronunciation_pls.phonemes_ok is pronunciation.phonemes_ok

    src = Path(pronunciation.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and "pronunciation_pls" in node.module
    ] + [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if "pronunciation_pls" in alias.name
    ]
    assert imported == []


def test_chunked_tts_protects_long_cmu_bracket_tags_past_256_chars():
    from services.chunked_tts import split_text_into_chunks

    long_tag = "[" + " ".join(["B EY1 S"] * 55) + "]"  # 331 chars (> 160 and > 256)
    assert len(long_tag) > 300

    # Straddling a hard cut (no whitespace): tag must stay intact in its own chunk.
    hard_cut_text = ("a" * 760) + long_tag + " tail"
    chunks = split_text_into_chunks(hard_cut_text, max_chars=800)
    assert chunks == ["a" * 760, f"{long_tag} tail"]
    assert all(len(c) <= 800 for c in chunks)
    assert all(c.count("[") == c.count("]") for c in chunks)

    # Straddling with spaces inside the tag: must split before the tag, not at an internal space.
    spaced_text = ("word " * 150) + long_tag + " end."
    spaced_chunks = split_text_into_chunks(spaced_text, max_chars=800)
    assert sum(c.count(long_tag) for c in spaced_chunks) == 1
    assert all(len(c) <= 800 for c in spaced_chunks)
    assert all(c.count("[") == c.count("]") for c in spaced_chunks)

    # A stray unclosed '[' does not swallow a subsequent real CMU tag.
    stray = ("a" * 30) + " [unclosed " + ("b" * 30) + " [B EY1 S] tail."
    stray_chunks = split_text_into_chunks(stray, max_chars=50)
    assert any("[B EY1 S]" in c for c in stray_chunks)

    # A valid lowered CMU tag longer than max_chars still stays whole (never split mid-tag).
    oversize_cmu = "[" + " ".join(["B EY1 S"] * 14) + "]"  # 85 chars > max_chars=50
    assert len(oversize_cmu) > 50
    for text in (f"Hello {oversize_cmu}. world", f"{oversize_cmu} world"):
        over_chunks = split_text_into_chunks(text, max_chars=50)
        assert any(oversize_cmu in c for c in over_chunks)
        assert all(c.count("[") == c.count("]") for c in over_chunks)

    # Adjacent tags after an oversize CMU tag never have their '[' absorbed.
    adj_tag = "[" + " ".join(["B EY1 S"] * 101) + "]"  # > 800 chars
    assert len(adj_tag) > 800
    for suffix in ("[laugh] tail", "-[B EY1 S] tail"):
        adj_chunks = split_text_into_chunks(f"{adj_tag}{suffix}", max_chars=800)
        assert adj_chunks[0].startswith(adj_tag) and not adj_chunks[0].endswith("[")
        assert all(c.count("[") == c.count("]") for c in adj_chunks)

    # Ultra-long CMU tags (> 4096 chars) stay whole both at offset 0 and after a prefix.
    tag_4097 = "[" + " ".join(["AH0"] * 1024) + "]"
    assert len(tag_4097) > 4096
    for text in (f"{tag_4097} tail", f"Hello {tag_4097} tail"):
        huge_chunks = split_text_into_chunks(text, max_chars=800)
        assert any(tag_4097 in c for c in huge_chunks)
        assert all(c.count("[") == c.count("]") for c in huge_chunks)


def test_entries_for_language_duplicate_case_variant_latest_wins():
    from services.pronunciation import apply_pronunciation, entries_for_language

    # 1) Layer 0 respelling (no _overlay): latest entry must still sit last in insertion order.
    global_respelling = [
        _row("Base", "Bayss", etype="respelling", language="*"),
        _row("base", "Bass", etype="respelling", language="*"),
        _row("Base", "Beece", etype="respelling", language="*"),
    ]
    merged_resp = entries_for_language(global_respelling, "en", engine="omnivoice")
    assert list(merged_resp.keys()) == ["base", "Base"]
    assert apply_pronunciation("Base", global_respelling, "en", engine="omnivoice") == "Beece"

    # 2) Phoneme layer (merged via _overlay): latest entry survives and beats earlier case variant.
    for lang in ("*", "en"):
        rows = [
            _row("Base", "B EY1 S", etype="cmu", language=lang),
            _row("base", "B AE1 S", etype="cmu", language=lang),
            _row("Base", "B IH1 S", etype="cmu", language=lang),
        ]
        merged = entries_for_language(rows, "en", engine="omnivoice")
        assert merged == {"Base": "[B IH1 S]"}
        assert apply_pronunciation("Base", rows, "en", engine="omnivoice") == "[B IH1 S]"

        with_ctx = [*rows, _row("read", "red", etype="respelling", language="en", preceded_by="yesterday")]
        assert apply_pronunciation("Base", with_ctx, "en", engine="omnivoice") == "[B IH1 S]"


def test_spell_tag_skips_phoneme_lowering_but_preserves_outside_and_respelling(tmp_path, monkeypatch):
    from services.generate_markup import plan_spans
    from services.pronunciation import apply_pronunciation, prepare_speech_text

    db = _use_isolated_db(monkeypatch, tmp_path, "pronunciation_spell.db")

    rows = [
        _row("read", "R EH1 D", etype="cmu", language="en"),
        _row("USA", "U.S.A.", etype="respelling", language="en"),
    ]
    out = apply_pronunciation(
        "Please read [spell]read[/spell], then [slow][spell]read[/spell][/slow] and [spell]USA[/spell].",
        rows, "en", engine="omnivoice",
    )
    assert out == (
        "Please [R EH1 D] [spell]read[/spell], then [slow][spell]read[/spell][/slow] and [spell]U.S.A.[/spell]."
    )
    spans = plan_spans(out)
    # Spelled runs stay in their surrounding speech unless the speed changes.
    assert [s.text for s in spans] == [
        "Please [R EH1 D] r e a d, then ",
        "r e a d",
        " and U . S . A ..",
    ]

    # prepare_speech_text path (used by /generate and telephony) also respects [spell] even with CMU-only DB.
    cmu_only_rows = [_row("read", "R EH1 D", etype="cmu", language="en")]
    with db.db_conn() as conn:
        conn.execute("DELETE FROM pronunciation_entries")
        for idx, r in enumerate(cmu_only_rows):
            conn.execute(
                "INSERT INTO pronunciation_entries "
                "(id, term, replacement, type, language, enabled, created_at, profile_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (f"id-{idx}", r["term"], r["replacement"], r["type"], r["language"], r["enabled"], idx + 1, ""),
            )
    prepared = prepare_speech_text("read [spell]read [[read|red]][/spell] and read", "en", engine="omnivoice")
    assert prepared == "[R EH1 D] [spell]read red[/spell] and [R EH1 D]"
    unclosed = prepare_speech_text("[spell]read", "en", engine="omnivoice")
    assert unclosed == "[spell]read"


def test_merge_unspeakable_preserves_phoneme_bracket_tags():
    from services.chunked_tts import _SPEAKABLE_RE, _merge_unspeakable, split_text_into_chunks

    # 1) Trailing unspeakable punctuation overflowing max_chars must borrow [B EY1 S] whole, not "S]".
    trailing_text = ("word " * 158) + "[B EY1 S] ..."
    chunks = split_text_into_chunks(trailing_text, max_chars=800)
    assert any("[B EY1 S]" in c for c in chunks)
    assert all(len(c) <= 800 for c in chunks)
    assert all(c.count("[") == c.count("]") for c in chunks)
    assert all(_SPEAKABLE_RE.search(c) for c in chunks)

    # 2) Leading unspeakable punctuation overflowing max_chars keeps leading [B EY1 S] intact.
    leading_text = "... [B EY1 S] " + ("word " * 158).strip()
    lead_chunks = split_text_into_chunks(leading_text, max_chars=800)
    assert "[B EY1 S]" in lead_chunks[0]
    assert all(len(c) <= 800 for c in lead_chunks)
    assert all(c.count("[") == c.count("]") for c in lead_chunks)
    assert all(_SPEAKABLE_RE.search(c) for c in lead_chunks)

    merged_lead = _merge_unspeakable(["...", "[B EY1 S] " + ("word " * 158).strip()], max_chars=800)
    assert merged_lead[0] == "... [B EY1 S]"
    assert all(c.count("[") == c.count("]") for c in merged_lead)

    # 3) Single-tag chunk with no outer space folds cleanly without splitting inside [B EY1 S].
    assert _merge_unspeakable(["[B EY1 S]", "..."], max_chars=10) == ["[B EY1 S] ..."]
    assert _merge_unspeakable(["...", "[B EY1 S]"], max_chars=10) == ["... [B EY1 S]"]


def test_merge_unspeakable_never_leaves_a_silent_remainder_when_borrowing():
    """Borrowing a word to fold punctuation must not leave a punctuation-only chunk behind."""
    from services.chunked_tts import _SPEAKABLE_RE, _merge_unspeakable, split_text_into_chunks

    # Leading fold: borrowing "[B EY1 S]" would leave 790 commas as their own chunk.
    chunks = split_text_into_chunks("... [B EY1 S] " + "," * 790, max_chars=800)
    assert all(_SPEAKABLE_RE.search(c) for c in chunks)
    assert all(c.count("[") == c.count("]") for c in chunks)
    assert _merge_unspeakable(["...", "[B EY1 S] " + "," * 790], max_chars=800) == [
        "... [B EY1 S] " + "," * 790
    ]

    # Trailing fold, mirrored: borrowing "[B EY1 S]" would leave the commas behind.
    assert _merge_unspeakable(["," * 790 + " [B EY1 S]", "..."], max_chars=800) == [
        "," * 790 + " [B EY1 S] ..."
    ]


def test_pronunciation_preserves_speech_control_and_bracket_tags():
    """Dictionary matching must skip bracketed controls while translating spoken text between them."""
    from services.generate_markup import Span, plan_spans
    from services.pronunciation import (
        apply_lexicon_and_overrides,
        apply_pronunciation,
        inert_entries_for_language,
    )

    rows = [
        _row("slow", "S L OW1", etype="cmu", language="en"),
        _row("go", "G OW1", etype="cmu", language="en"),
        _row("pause", "pawz", etype="respelling", language="en"),
        _row("Sam", "SAAM", etype="respelling", language="en"),
        _row("quiet", "kwy-et", etype="respelling", language="en"),
        _row("tense", "tenss", etype="respelling", language="en"),
        _row("laughter", "LAF-ter", etype="respelling", language="en"),
    ]

    # Exact Greptile P1 scenario: [slow]go[/slow] must keep [slow]/[/slow] intact for plan_spans.
    out = apply_pronunciation("[slow]go[/slow]", rows, "en", engine="omnivoice")
    assert out == "[slow][G OW1][/slow]"
    assert plan_spans(out) == [Span(text="[G OW1]", pause_ms=0, speed_factor=0.85)]

    # Same term both as a speech-control tag name and as spoken text between tags.
    mixed = apply_pronunciation("[slow]go slow[/slow]", rows, "en", engine="omnivoice")
    assert mixed == "[slow][G OW1] [S L OW1][/slow]"
    assert plan_spans(mixed) == [Span(text="[G OW1] [S L OW1]", pause_ms=0, speed_factor=0.85)]

    # Context-aware rules must also skip bracketed control tags (pause, voice, emotion, laughter, phonemes).
    ctx_rows = rows + [_row("go", "G OW1", etype="cmu", language="en", preceded_by="now")]
    scene = "[voice:Sam] [pause 500ms] [emotion:quiet\nand tense] now go [laughter] pause [B EY1 S]"
    ctx_out = apply_pronunciation(scene, ctx_rows, "en", engine="omnivoice")
    assert ctx_out == "[voice:Sam] [pause 500ms] [emotion:quiet\nand tense] now [G OW1] [laughter] pawz [B EY1 S]"

    # Nested [slow][spell]...[/spell] slow[/slow] preserves all tags, skips CMU inside [spell],
    # and applies CMU outside [spell].
    nested = apply_pronunciation("[slow][spell]slow[/spell] slow[/slow]", rows, "en", engine="omnivoice")
    assert nested == "[slow][spell]slow[/spell] [S L OW1][/slow]"
    assert plan_spans(nested) == [Span(text="s l o w [S L OW1]", pause_ms=0, speed_factor=0.85)]

    # Inline overrides (including empty [[]]) inside tagged text resolve without touching tags.
    inline_out = apply_pronunciation("a [[]] [slow][[slow|sloh]] slow[/slow]", rows, "en", engine="omnivoice")
    assert inline_out == "a  [slow]sloh [S L OW1][/slow]"

    # Lexicon-only path (audiobook chapters) also preserves bracketed speech controls.
    assert apply_lexicon_and_overrides("[slow]go slow[/slow]", {"slow": "sloh", "go": "goh"}) == "[slow]goh sloh[/slow]"

    # Inert entry detection ignores tag names and still matches spoken occurrences between tags.
    ipa_rows = [_row("slow", "sloʊ", etype="ipa", language="en")]
    assert inert_entries_for_language(ipa_rows, "en", engine="omnivoice", text="[slow]go[/slow]") == []
    assert inert_entries_for_language(ipa_rows, "en", engine="omnivoice", text="[slow]go slow[/slow]") == [
        {"term": "slow", "type": "ipa"}
    ]

    # ReDoS guard: long runs of unclosed brackets stay strictly linear.
    t0 = time.thread_time()
    for malicious in (
        "[[oops " * 2000 + "[slow]go[/slow]",
        "[emotion:" * 2000 + "[slow]go[/slow]",
        "[unclosed " * 2000 + "[slow]go[/slow]",
    ):
        res = apply_pronunciation(malicious, rows, "en", engine="omnivoice")
        assert res.endswith("[slow][G OW1][/slow]")
    assert time.thread_time() - t0 < 2.0


def test_entries_for_language_large_overlay_is_linear_and_preserves_case_precedence():
    """Merging thousands of language/voice/phoneme entries stays O(N) without losing case rules."""
    from services.pronunciation import _overlay, apply_pronunciation, entries_for_language

    # 8,000 language-scoped entries plus global/voice/CMU overlays and Unicode edge cases.
    rows = [_row(f"langterm{i:05d}", f"spoken{i}", etype="respelling", language="en") for i in range(8000)]
    rows.extend([
        _row("GIF", "jif", etype="respelling", language="*"),
        _row("gif", "jiff-en", etype="respelling", language="en"),
        _row("Base", "Bayss", etype="respelling", language="en"),
        _row("base", "B EY1 S", etype="cmu", language="en"),
        _row("STRASSE", "shtrah-seh", etype="respelling", language="*"),
        _row("Straße", "shtrah-seh-ess", etype="respelling", language="en"),
        _row("gif", "G IH1 F", etype="cmu", language="en", profile_id="voiceA"),
        _row("sigmatest", "s1", etype="respelling", language="*"),
        _row("SIGMATEST", "s2", etype="respelling", language="en"),
    ])

    t0 = time.thread_time()
    merged = entries_for_language(rows, "en", profile_id="voiceA", engine="omnivoice")
    elapsed = time.thread_time() - t0
    assert elapsed < 2.5, f"8,000-entry overlay took too long: {elapsed:.2f}s"

    assert len(merged) >= 8004
    assert merged["gif"] == "[G IH1 F]"
    assert "GIF" not in merged
    assert merged["base"] == "[B EY1 S]"
    assert "Base" not in merged
    assert merged["STRASSE"] == "shtrah-seh"
    assert merged["Straße"] == "shtrah-seh-ess"
    assert merged["SIGMATEST"] == "s2"
    assert "sigmatest" not in merged
    assert apply_pronunciation("Base gif STRASSE Straße langterm07999", rows, "en", profile_id="voiceA", engine="omnivoice") == (
        "[B EY1 S] [G IH1 F] shtrah-seh shtrah-seh-ess spoken7999"
    )

    # Standalone _overlay without shared buckets preserves insertion-order move-to-end and Unicode distinctness.
    base = {"GIF": "first", "STRASSE": "street", "other": "x"}
    _overlay(base, {"gif": "second", "Straße": "eszet", "GIF": "final"})
    assert list(base.items()) == [
        ("STRASSE", "street"),
        ("other", "x"),
        ("Straße", "eszet"),
        ("GIF", "final"),
    ]


def test_legacy_invalid_cmu_row_can_be_disabled_via_put(client, monkeypatch, tmp_path):
    """PUT must allow toggling/re-scoping legacy pre-validation CMU rows while still validating edits."""
    db = _use_isolated_db(monkeypatch, tmp_path, "pronunciation_legacy_disable.db")
    with db.db_conn() as conn:
        conn.execute(
            "INSERT INTO pronunciation_entries "
            "(id, term, replacement, type, language, enabled, created_at, profile_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("legacy-cmu-1", "foo", "FOO", "cmu", "en", 1, 1.0, ""),
        )
        conn.execute(
            "INSERT INTO pronunciation_entries "
            "(id, term, replacement, type, language, enabled, created_at, profile_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("legacy-resp-1", "bar", "BAR", "respelling", "en", 1, 2.0, ""),
        )

    # Disabling and re-enabling a legacy invalid CMU row succeeds.
    off_res = client.put("/pronunciation/legacy-cmu-1", json={"enabled": False})
    assert off_res.status_code == 200, off_res.text
    assert off_res.json()["enabled"] is False

    on_res = client.put("/pronunciation/legacy-cmu-1", json={"enabled": True})
    assert on_res.status_code == 200, on_res.text
    assert on_res.json()["enabled"] is True

    # Editing replacement or switching type to CMU still validates strictly.
    bad_rep = client.put("/pronunciation/legacy-cmu-1", json={"replacement": "BAZ"})
    assert bad_rep.status_code == 400
    assert "BAZ" in bad_rep.json()["detail"]

    bad_type = client.put("/pronunciation/legacy-resp-1", json={"type": "cmu"})
    assert bad_type.status_code == 400
    assert "BAR" in bad_type.json()["detail"]


@pytest.mark.parametrize("inactive", [
    {"enabled": 0}, {"language": "de"}, {"profile_id": "another-voice"},
])
def test_an_inactive_entry_named_like_spell_leaves_the_control_alone(inactive):
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "R EH1 D", etype="cmu", language="en"),
            _row("[spell]", "spelled", **inactive)]
    assert apply_pronunciation("[spell]read[/spell] read", rows, "en", engine="omnivoice") == (
        "[spell]read[/spell] [R EH1 D]")


def test_a_term_around_ordinary_brackets_still_matches_with_phonemes():
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "R EH1 D", etype="cmu", language="en"),
            _row("Vitamin [B12]", "vitamin bee twelve")]
    text = "read vitamin [B12], then [read] this"
    assert apply_pronunciation(text, rows, "en", engine="omnivoice") == (
        "[R EH1 D] vitamin bee twelve, then [read] this")


@pytest.mark.parametrize("phrase", [
    dict(etype="ipa", replacement="riːd"),                        # not usable here
    dict(replacement="please reed", followed_by="now"),            # context fails
])
def test_a_bracket_phrase_that_does_not_apply_leaves_the_brackets_protected(phrase):
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "R EH1 D", etype="cmu", language="en"),
            _row("Please [read]", phrase.pop("replacement"), **phrase)]
    text = "Please [read] this, read"
    assert apply_pronunciation(text, rows, "en", engine="omnivoice") == (
        "Please [read] this, [R EH1 D]")


def test_a_bracket_phrase_applies_where_its_context_holds():
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "R EH1 D", etype="cmu", language="en"),
            _row("Please [read]", "please reed", followed_by="now")]
    text = "Please [read] now, please [read] this"
    assert apply_pronunciation(text, rows, "en", engine="omnivoice") == (
        "please reed now, please [read] this")


def test_bracket_protection_stays_linear_on_long_text():
    from time import process_time

    from services.pronunciation import apply_pronunciation

    count = 12_000
    rows = [_row("read", "R EH1 D", etype="cmu", language="en"),
            _row("Vitamin [B12]", "bee twelve")]
    start = process_time()
    spoken = apply_pronunciation("Vitamin [B12] [read] " * count, rows, "en", engine="omnivoice")
    # About 0.1 s; checking every replacement for every bracket takes many seconds.
    assert process_time() - start < 2
    assert spoken == "bee twelve [read] " * count


@pytest.mark.parametrize("engine", ["omnivoice", None])
def test_bracketed_text_still_counts_as_context(engine):
    from services.pronunciation import apply_pronunciation

    after = [_row("read", "reed", followed_by="[B12]")]
    before = [_row("read", "reed", preceded_by="[B12]")]
    assert apply_pronunciation("read [B12], read", after, "en", engine=engine) == "reed [B12], read"
    assert apply_pronunciation("read, [B12] read", before, "en", engine=engine) == "read, [B12] reed"
