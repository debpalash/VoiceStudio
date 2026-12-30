"""User word replacements for transcripts (#4751)."""
from __future__ import annotations

import pytest

from services import word_replacements as wr


@pytest.fixture
def saved(monkeypatch):
    store: dict = {}

    from core import prefs

    monkeypatch.setattr(prefs, "get", lambda key, default=None: store.get(key, default))
    monkeypatch.setattr(prefs, "set_", lambda key, value: store.__setitem__(key, value))
    return store


def _apply(text, *pairs):
    return wr.apply_replacements(text, wr.normalize_entries([{"from": a, "to": b} for a, b in pairs]))


def test_case_insensitive_whole_word():
    assert _apply("Ich bin olaf haas.", ("Olaf Haas", "Olaf Hars")) == "Ich bin Olaf Hars."
    assert _apply("Frau Haase kommt.", ("Haas", "Hars")) == "Frau Haase kommt."


def test_phrase_spans_any_whitespace():
    assert _apply("Olaf\n  Haas", ("Olaf Haas", "Olaf Hars")) == "Olaf Hars"


def test_longest_first_and_no_chaining():
    # "AI" -> "AI assistant" must not re-match its own output, and the longer
    # phrase wins regardless of list order.
    assert _apply("AI is here", ("AI", "AI assistant")) == "AI assistant is here"
    assert _apply("open ai rocks", ("ai", "AI"), ("open ai", "OpenAI")) == "OpenAI rocks"


def test_replacement_keeps_its_casing():
    assert _apply("Iphone is great.", ("iphone", "iPhone")) == "iPhone is great."


def test_empty_replacement_deletes_and_tidies():
    assert _apply("So basically it works .", ("basically", "")) == "So it works ."


def test_unspaced_scripts_match_inside_text():
    # Functional CJK test data: escaped so the CJK scan stays clean.
    text = "我喜欢苹果手机"
    assert _apply(text, ("苹果", "Apple")) == "我喜欢Apple手机"


def test_normalize_drops_bad_rows_and_dedupes():
    rows = [
        {"from": "  a  b ", "to": " x "},
        {"from": "", "to": "y"},
        {"from": 3, "to": "z"},
        "nope",
        {"from": "A B", "to": "last"},
    ]
    assert wr.normalize_entries(rows) == [{"from": "A B", "to": "last"}]


def test_regex_metacharacters_are_literal():
    assert _apply("C++ and c.a.t", ("c++", "C plus plus"), ("c.a.t", "cat")) == "C plus plus and cat"


def test_dictation_final_gets_replacements(saved):
    from services.dictation_cleanup import polish_dictation

    wr.set_entries([{"from": "haas", "to": "Hars"}])
    assert polish_dictation("mein name ist olaf haas", "de") == "Mein name ist olaf Hars."


def test_saved_list_absent_is_a_no_op(saved):
    assert wr.apply_saved("hello haas") == "hello haas"


def test_settings_endpoint_round_trip(saved):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.dependencies import require_admin
    from api.routers import settings as settings_router

    app = FastAPI()
    app.include_router(settings_router.router)
    app.dependency_overrides[require_admin] = lambda: None
    client = TestClient(app)

    assert client.get("/api/settings/word-replacements").json() == {"entries": []}
    res = client.put(
        "/api/settings/word-replacements",
        json={"entries": [{"from": " Olaf  Haas ", "to": "Olaf Hars"}]},
    )
    assert res.status_code == 200
    assert res.json() == {"entries": [{"from": "Olaf Haas", "to": "Olaf Hars"}]}
    assert client.get("/api/settings/word-replacements").json()["entries"][0]["to"] == "Olaf Hars"
    assert client.put(
        "/api/settings/word-replacements", json={"entries": [{"from": "", "to": "x"}]},
    ).status_code == 422


@pytest.mark.usefixtures("asr_model_installed")
@pytest.mark.parametrize("desktop", [True, False])
def test_transcribe_endpoint_replaces_text_and_segments(saved, monkeypatch, desktop):
    import os

    from services import refinement

    monkeypatch.setattr(refinement, "maybe_refine", lambda text: text)

    os.environ.setdefault("OMNIVOICE_MODEL", "test")
    from fastapi.testclient import TestClient

    from main import app
    from services import asr_backend

    def transcribe(self, path, word_timestamps=False):
        return {
            "text": "ich heiße olaf haas",
            "segments": [{"start": 0.0, "end": 1.0, "text": "ich heiße olaf haas"}],
            "language": "de",
        }

    engine = type("Engine", (), {"id": "fake-asr", "transcribe": transcribe})()
    monkeypatch.setattr(asr_backend, "get_capture_asr_backend", lambda **_o: engine)
    monkeypatch.setattr(asr_backend, "load_active_asr_backend", lambda **_o: engine)
    wr.set_entries([{"from": "Olaf Haas", "to": "Olaf Hars"}, {"from": "Olaf Hars", "to": "wrong"}])

    monkeypatch.setattr("api.routers.capture.has_direct_desktop_authority", lambda _: desktop)
    reply = TestClient(app, client=("127.0.0.1", 50000)).post(
        "/transcribe", data={"mode": "accurate", "refine": "true"},
        files={"audio": ("clip.wav", b"RIFF0000WAVE", "audio/wav")},
    )
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert not body.get("refined_text")
    assert body["text"] == ("Ich heiße Olaf Hars." if desktop else "Ich heiße olaf haas.")
    assert body["segments"][0]["text"] == ("ich heiße Olaf Hars" if desktop else "ich heiße olaf haas")


def test_unicode_marks_rule_identity_and_spacing():
    assert _apply("का काम", ("क", "K")) == "का काम"
    assert _apply("İ  here  !", ("i", "I")) == "I  here  !"
    assert _apply("um bang", ("um", ""), ("bang", "!")) == "!"
    assert _apply("Basically.", ("basically", "")) == ""
    assert _apply("I", ("i", "first"), ("ı", "last")) == "last"
    assert _apply("a  b um c  d", ("um", "")) == "a  b c  d"


def test_replacements_across_cues():
    entries = [{"from": "Olaf Haas", "to": "Olaf Hars"}]
    assert wr.replace_segments(["Hi Olaf", "Haas here"], entries) == ["Hi Olaf", "Hars here"]


def test_unreadable_preferences_do_not_look_empty(monkeypatch):
    from core import prefs

    def broken(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(prefs, "get", broken)
    with pytest.raises(OSError):
        wr.get_entries()
    assert wr.apply_saved("original") == "original"


def test_rule_identity_respects_single_character_case_matching():
    assert _apply("Straße Strasse STRAẞE", ("Straße", "A"), ("Strasse", "B")) == "A B A"
    assert _apply("ß", ("ß", "first"), ("ẞ", "last")) == "last"


def test_combining_mark_rejects_longer_phrase_before_consuming_shorter_rule():
    assert _apply("foo bar\u0301", ("foo bar", "long"), ("foo", "short")) == "short bar\u0301"


def test_combining_mark_at_rule_edge_enforces_word_boundary():
    # Devanagari vowel sign (matra) at rule edge must not corrupt longer words.
    assert _apply("काम", ("का", "KA")) == "काम"
    assert _apply("कां", ("का", "KA")) == "कां"
    assert _apply("यह का है", ("का", "KA")) == "यह KA है"
    assert _apply("कीमत और की", ("की", "X")) == "कीमत और X"

    # NFD Latin accent at rule edge must not match inside inflected words.
    assert _apply("cafe\u0301s", ("cafe\u0301", "coffee")) == "cafe\u0301s"
    assert _apply("cafe\u0301", ("cafe\u0301", "coffee")) == "coffee"
    assert _apply("my cafe\u0301 is open", ("cafe\u0301", "coffee")) == "my coffee is open"

    # Rule starting with a combining mark also enforces its leading boundary.
    assert _apply("cafe\u0301", ("\u0301", "X")) == "cafe\u0301"

    # Direct compile_replacements without input text still protects combining-mark edges.
    pattern, _ = wr.compile_replacements([{"from": "का", "to": "KA"}])
    assert pattern.search("काम") is None
    assert pattern.search("का\u093e") is None
    assert pattern.search("यह का है") is not None


def test_japanese_nfd_combining_kana_mark_stays_unspaced():
    # U+3099 / U+309A (COMBINING KATAKANA-HIRAGANA VOICED / SEMI-VOICED SOUND MARK)
    # must stay unspaced so NFD Japanese phrases still match inside sentences.
    assert _apply("\u304a\u304b\u3099\u3044", ("\u304b\u3099", "GA")) == "\u304aGA\u3044"
    assert _apply("\u304a\u306f\u309a\u3088\u3046", ("\u306f\u309a", "PA")) == "\u304aPA\u3088\u3046"


def test_non_word_emoji_and_keycap_marks_do_not_act_as_word_chars():
    # Variation selectors (U+FE0F) and keycap enclosing marks (U+20E3) are not
    # letters: neither block adjacent words nor require word boundaries.
    assert _apply("\u2764\ufe0fcat", ("cat", "X")) == "\u2764\ufe0fX"
    assert _apply("1\ufe0f\u20e3cat", ("cat", "X")) == "1\ufe0f\u20e3X"
    assert _apply("\u2764\ufe0fcat", ("\u2764\ufe0f", "love")) == "lovecat"
    assert _apply("1\ufe0f\u20e3cat", ("1\ufe0f\u20e3", "one")) == "onecat"

