"""Contextual homograph disambiguation — core matcher, schema convergence, API, and PLS."""
from __future__ import annotations

import logging
import os
import sqlite3
import sys
import time

import pytest


# CPU time of this thread leaves out waiting for a busy CI runner. Windows only
# counts it in steps of about 16 ms, too coarse here.
_clock = time.perf_counter if sys.platform == "win32" else time.thread_time


def _repo_root() -> str:
    root = os.path.abspath(os.path.dirname(__file__))
    while root and root != "/" and not os.path.isfile(os.path.join(root, "alembic.ini")):
        root = os.path.dirname(root)
    assert os.path.isfile(os.path.join(root, "alembic.ini")), "alembic.ini not found"
    return root


def _ensure_backend_on_path() -> None:
    backend = os.path.join(_repo_root(), "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)


def _row(
    term: str,
    replacement: str,
    *,
    language: str = "*",
    profile_id: str = "",
    preceded_by: str = "",
    followed_by: str = "",
    enabled: int = 1,
    etype: str = "respelling",
) -> dict:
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


# ── Core contextual matcher ──────────────────────────────────────────────────


def test_english_homographs_read_lead_saint_live():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "red", preceded_by="have, has, had"),
        _row("read", "reed", preceded_by="will, to, can"),
        _row("lead", "led", followed_by="pipe, pipes, paint, weight"),
        _row("lead", "leed"),
        _row("St.", "Saint", followed_by="Louis, Paul, Patrick"),
        _row("St.", "Street", preceded_by="Main, Elm, Oak"),
        _row("live", "lyve", followed_by="concert, show, broadcast"),
        _row("live", "liv"),
    ]
    assert apply_pronunciation("I have read it", rows, "en") == "I have red it"
    assert apply_pronunciation("I will read it", rows, "en") == "I will reed it"
    assert apply_pronunciation("a lead pipe vs team lead", rows, "en") == "a led pipe vs team leed"
    assert apply_pronunciation("Meet at Main St. or St. Louis", rows, "en") == "Meet at Main Street or Saint Louis"
    assert apply_pronunciation("Watch the live concert where we live", rows, "en") == "Watch the lyve concert where we liv"


def test_contextual_rule_beats_unconditional_default_regardless_of_entry_order():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "reed"),
        _row("read", "red", preceded_by="have, had"),
    ]
    assert apply_pronunciation("I had read it, now read more", rows, "en") == "I had red it, now reed more"

    reversed_rows = list(reversed(rows))
    assert apply_pronunciation("I had read it, now read more", reversed_rows, "en") == "I had red it, now reed more"


def test_two_sided_and_longer_phrases_win_over_shorter_context():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "reed"),
        _row("read", "red-past", preceded_by="have"),
        _row("read", "red-future-perfect", preceded_by="will have"),
        _row("read", "red-book", preceded_by="have", followed_by="books"),
    ]
    assert apply_pronunciation("I will have read it", rows, "en") == "I will have red-future-perfect it"
    assert apply_pronunciation("I have read books", rows, "en") == "I have red-book books"


def test_word_boundaries_prevent_partial_neighbor_matches():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "reed", preceded_by="to"),
        _row("lead", "led", followed_by="pipe"),
    ]
    assert apply_pronunciation("into read", rows, "en") == "into read"
    assert apply_pronunciation("photo read", rows, "en") == "photo read"
    assert apply_pronunciation("to read", rows, "en") == "to reed"
    assert apply_pronunciation("a lead piper", rows, "en") == "a lead piper"
    assert apply_pronunciation("a lead pipe", rows, "en") == "a led pipe"


def test_sentence_and_clause_punctuation_blocks_context_bleed_while_quotes_pass():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "red", preceded_by="had"),
        _row("read", "reed"),
    ]
    assert apply_pronunciation("That was all I had. Read page two.", rows, "en") == "That was all I had. reed page two."
    assert apply_pronunciation("What I had, read slowly.", rows, "en") == "What I had, reed slowly."
    assert apply_pronunciation('I had "read" page two.', rows, "en") == 'I had "red" page two.'
    assert apply_pronunciation("What I had (read carefully).", rows, "en") == "What I had (red carefully)."


def test_adjacent_contextual_terms_see_original_neighbors_and_no_rescan():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("lead", "led", followed_by="pipe"),
        _row("pipe", "pype", preceded_by="lead"),
        _row("NY", "New York", followed_by="times"),
        _row("York", "Yorkshire"),
    ]
    assert apply_pronunciation("a lead pipe", rows, "en") == "a led pype"
    assert apply_pronunciation("NY times", rows, "en") == "New York times"


def test_rtl_arabic_urdu_homographs_and_nospace_cjk_neighbors():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rtl_rows = [
        _row("ملک", "مَلِک", language="ur", followed_by="صاحب, برادران"),
        _row("ملک", "مُلک", language="ur"),
        _row("行", "こう", language="ja", preceded_by="銀"),
        _row("行", "い", language="ja", followed_by="く"),
    ]
    assert apply_pronunciation("ملک صاحب اپنے ملک آئے", rtl_rows, "ur") == "مَلِک صاحب اپنے مُلک آئے"
    assert apply_pronunciation("銀行へ行く", rtl_rows, "ja") == "銀こうへいく"


def test_longer_unmatched_contextual_phrase_falls_back_to_shorter_term():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read aloud", "red uh-lowd", preceded_by="please"),
        _row("read", "reed"),
    ]
    assert apply_pronunciation("they read aloud", rows, "en") == "they reed aloud"
    assert apply_pronunciation("please read aloud", rows, "en") == "please red uh-lowd"


def test_scope_precedence_inline_override_and_project_lexicon_overlay():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("read", "global-red", language="*", preceded_by="have"),
        _row("read", "lang-red", language="en", preceded_by="have"),
        _row("read", "voice-red", language="en", profile_id="v1", preceded_by="have"),
    ]
    assert apply_pronunciation("I have read [[read|literal-read]]", rows, "en", profile_id="v1") == "I have voice-red literal-read"
    assert apply_pronunciation("I have read it", rows, "en", lexicon={"read": "book-override"}) == "I have book-override it"


def test_case_variant_equivalence_preserves_strasse_vs_strasse():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("STRASSE", "shtrah-seh-upper", preceded_by="die"),
        _row("Straße", "shtrah-seh-eszett"),
    ]
    assert apply_pronunciation("die STRASSE and Straße", rows, "de") == "die shtrah-seh-upper and shtrah-seh-eszett"


def test_linear_time_performance_on_large_document():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [_row(f"word{i}", f"spoken{i}", preceded_by="prev", followed_by="next") for i in range(100)]

    def best_time(repeats: int) -> float:
        text = ("prev word0 next filler text " * repeats).strip()
        best = float("inf")
        for _ in range(3):
            t0 = _clock()
            out = apply_pronunciation(text, rows, "en")
            best = min(best, _clock() - t0)
        assert "prev spoken0 next" in out
        return best

    best_time(50)  # warm the lazy imports and pattern caches
    # 8x the text: linear work grows ~8x, quadratic ~64x, so 24 is far from both.
    # Thread time leaves out waiting for a busy CI runner.
    small, large = best_time(1000), best_time(8000)
    assert large / small < 24, f"Contextual substitution scales super-linearly: {small:.3f}s -> {large:.3f}s"


def test_repeated_wrapper_terms_scan_in_linear_time():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    # A rule whose term is itself a wrapper character re-scans the same run
    # of wrappers for every candidate unless the scan is bounded.
    rows = [_row("'", "apostrophe", preceded_by="x")]
    assert apply_pronunciation("x '", rows, "en") == "x apostrophe"

    def best_time(count: int) -> float:
        text = "'" * count
        best = float("inf")
        for _ in range(3):
            t0 = _clock()
            apply_pronunciation(text, rows, "en")
            best = min(best, _clock() - t0)
        return best

    best_time(100)
    # 8x the input: linear work grows ~8x, quadratic ~64x. A threshold far
    # from both keeps a loaded CI runner's timing noise from failing it.
    small, large = best_time(1000), best_time(8000)
    assert large / small < 24, f"Wrapper runs scale super-linearly: {small:.3f}s -> {large:.3f}s"


def test_malformed_context_logs_warning_and_degrades_safely(caplog):
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation, normalize_context_phrases

    with caplog.at_level(logging.WARNING, logger="omnivoice.pronunciation"):
        assert normalize_context_phrases(12345) == ()  # type: ignore[arg-type]
    assert any("non-string" in rec.message for rec in caplog.records)

    bad_rows = [{"term": "read", "replacement": "red", "type": "respelling", "language": "*", "enabled": 1, "preceded_by": 99}]
    assert apply_pronunciation("read", bad_rows, "en") == "red"


# ── Migration 0020 & schema reconcile ────────────────────────────────────────


def test_migration_0020_and_base_schema_converge_and_reconcile(tmp_path):
    _ensure_backend_on_path()
    from alembic import command
    from alembic.config import Config
    from core import db as core_db

    cfg = Config(os.path.join(_repo_root(), "alembic.ini"))
    mig = tmp_path / "mig.db"
    with sqlite3.connect(str(mig)) as conn:
        conn.executescript("""
            CREATE TABLE pronunciation_entries (
                id TEXT PRIMARY KEY, term TEXT NOT NULL, replacement TEXT NOT NULL DEFAULT '',
                type TEXT NOT NULL DEFAULT 'respelling', language TEXT NOT NULL DEFAULT '*',
                enabled INTEGER NOT NULL DEFAULT 1, created_at REAL, profile_id TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO pronunciation_entries (id, term, replacement, type, language, enabled, created_at, profile_id)
            VALUES ('old1', 'GIF', 'jiff', 'respelling', '*', 1, 1.0, '');
        """)
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{mig}")
    command.stamp(cfg, "0018_pronunciation_profile_scope")
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")  # idempotent
    with sqlite3.connect(str(mig)) as conn:
        cols_after = {r[1] for r in conn.execute("PRAGMA table_info(pronunciation_entries)")}
        assert {"preceded_by", "followed_by"} <= cols_after
        assert conn.execute(
            "SELECT term, preceded_by, followed_by FROM pronunciation_entries WHERE id='old1'"
        ).fetchone() == ("GIF", "", "")

    # Dual-path convergence against _BASE_SCHEMA
    fresh = tmp_path / "fresh.db"
    with sqlite3.connect(str(fresh)) as conn:
        conn.executescript(core_db._BASE_SCHEMA)
        fresh_cols = {r[1] for r in conn.execute("PRAGMA table_info(pronunciation_entries)")}
    assert cols_after == fresh_cols

    # Reconcile additive path when alembic cannot run
    rec = tmp_path / "rec.db"
    with sqlite3.connect(str(rec)) as conn:
        conn.executescript("""
            CREATE TABLE pronunciation_entries (
                id TEXT PRIMARY KEY, term TEXT NOT NULL, replacement TEXT NOT NULL DEFAULT '',
                type TEXT NOT NULL DEFAULT 'respelling', language TEXT NOT NULL DEFAULT '*',
                enabled INTEGER NOT NULL DEFAULT 1, created_at REAL, profile_id TEXT NOT NULL DEFAULT ''
            );
        """)
        core_db._reconcile_additive_columns(conn)
        rec_cols = {r[1] for r in conn.execute("PRAGMA table_info(pronunciation_entries)")}
    assert rec_cols == fresh_cols


def test_load_entries_from_db_logs_warning_and_falls_back_on_unmigrated_table(tmp_path, monkeypatch, caplog):
    _ensure_backend_on_path()
    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(str(legacy_db)) as conn:
        conn.executescript("""
            CREATE TABLE pronunciation_entries (
                id TEXT PRIMARY KEY, term TEXT NOT NULL, replacement TEXT NOT NULL DEFAULT '',
                type TEXT NOT NULL DEFAULT 'respelling', language TEXT NOT NULL DEFAULT '*',
                enabled INTEGER NOT NULL DEFAULT 1, created_at REAL, profile_id TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO pronunciation_entries VALUES ('r1', 'GIF', 'jiff', 'respelling', '*', 1, 1.0, '');
        """)
    monkeypatch.setenv("OMNIVOICE_DATA_DIR", str(tmp_path))
    import importlib
    import core.config as cfg_mod
    import core.db as db_mod
    from contextlib import contextmanager

    @contextmanager
    def _legacy_conn():
        conn = sqlite3.connect(str(legacy_db))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(db_mod, "db_conn", _legacy_conn)
    from services.pronunciation import load_entries_from_db

    with caplog.at_level(logging.WARNING, logger="omnivoice.pronunciation"):
        rows = load_entries_from_db()
    assert rows == [{
        "id": "r1",
        "term": "GIF",
        "replacement": "jiff",
        "type": "respelling",
        "language": "*",
        "enabled": 1,
        "created_at": 1.0,
        "profile_id": "",
        "preceded_by": "",
        "followed_by": "",
    }]
    assert any("falling back to flat query" in rec.message for rec in caplog.records)
    _ = (cfg_mod, importlib)


# ── REST API & W3C PLS round-trip ────────────────────────────────────────────


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_DATA_DIR", str(tmp_path))
    import importlib
    for m in ("core.config", "core.db"):
        if m in sys.modules:
            importlib.reload(importlib.import_module(m))
    import core.db as _db
    _db.init_db()
    import main as _main
    importlib.reload(_main)
    from fastapi.testclient import TestClient
    try:
        yield TestClient(_main.app, client=("127.0.0.1", 50000))
    finally:
        monkeypatch.undo()
        importlib.reload(importlib.import_module("core.config"))
        restored_db = importlib.reload(importlib.import_module("core.db"))
        importlib.reload(_main)
        restored_db.init_db()


def test_api_crud_test_json_and_pls_roundtrip_with_context(client):
    r1 = client.post("/pronunciation", json={
        "term": "read",
        "replacement": "red",
        "language": "en",
        "preceded_by": "  have ,  had | have ",
    })
    assert r1.status_code == 200, r1.text
    assert r1.json()["preceded_by"] == "have, had"
    eid = r1.json()["id"]

    r2 = client.post("/pronunciation", json={
        "term": "read",
        "replacement": "reed",
        "language": "en",
    })
    assert r2.status_code == 200

    res = client.post("/pronunciation/test", json={"text": "I had read it; I will read it.", "language": "en"})
    assert res.status_code == 200
    assert res.json()["substituted"] == "I had red it; I will reed it."
    assert "read" in res.json()["applied_terms"]

    upd = client.put(f"/pronunciation/{eid}", json={"followed_by": "yesterday"})
    assert upd.status_code == 200
    assert upd.json()["followed_by"] == "yesterday"
    assert client.post("/pronunciation/test", json={"text": "I had read yesterday vs I had read today", "language": "en"}).json()["substituted"] == "I had red yesterday vs I had reed today"

    # JSON backup round-trip
    backup = client.get("/pronunciation/export").json()["entries"]
    assert any(e.get("preceded_by") == "have, had" and e.get("followed_by") == "yesterday" for e in backup)
    assert client.post("/pronunciation/import", json={"entries": backup, "replace": True}).status_code == 200
    assert client.post("/pronunciation/test", json={"text": "I had read yesterday", "language": "en"}).json()["substituted"] == "I had red yesterday"

    # W3C PLS export + parse-pls + import round-trip
    pls_xml = client.get("/pronunciation/export", params={"format": "pls"})
    assert pls_xml.status_code == 200
    assert 'vs:preceded-by="have, had"' in pls_xml.text
    assert 'vs:followed-by="yesterday"' in pls_xml.text
    parsed = client.post("/pronunciation/parse-pls", json={"text": pls_xml.text}).json()
    assert any(e.get("preceded_by") == "have, had" and e.get("followed_by") == "yesterday" for e in parsed["entries"])

    # Flat PLS remains free of xmlns:vs
    from services.pronunciation_pls import to_pls
    flat_xml = to_pls([{"term": "GIF", "replacement": "jiff", "type": "respelling"}], "en")
    assert "xmlns:vs=" not in flat_xml

    # Validation rejects control characters and >512 chars
    assert client.post("/pronunciation", json={"term": "x", "replacement": "y", "preceded_by": "bad\x01word"}).status_code == 400
    assert client.post("/pronunciation", json={"term": "x", "replacement": "y", "followed_by": "a" * 513}).status_code == 400


# ── Review fixes ─────────────────────────────────────────────────────────────


def test_failed_context_does_not_hide_an_overlapping_term():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [
        _row("New York", "New Yawk", followed_by="City"),
        _row("York Times", "newspaper"),
    ]
    assert apply_pronunciation("the New York Times", rows, "en") == "the New newspaper"
    assert apply_pronunciation("New York City", rows, "en") == "New Yawk City"


def test_context_dedupe_keeps_alternatives_the_matcher_tells_apart():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation, normalize_context_phrases

    assert normalize_context_phrases("Straße, STRASSE, straße") == ("Straße", "STRASSE")
    rows = [_row("nummer", "NUM", preceded_by="Straße, STRASSE")]
    assert apply_pronunciation("STRASSE nummer", rows, "de") == "STRASSE NUM"


def test_context_limit_applies_to_the_saved_canonical_form(client):
    compact = ",".join(f"{i:03d}" for i in range(128))  # 511 chars, 638 once canonical
    assert len(compact) <= 512
    r = client.post("/pronunciation", json={"term": "x", "replacement": "y", "preceded_by": compact})
    assert r.status_code == 400
    fits = ",".join(f"{i:03d}" for i in range(100))  # 498 chars canonical
    r = client.post("/pronunciation", json={"term": "x", "replacement": "y", "preceded_by": fits})
    assert r.status_code == 200
    assert r.json()["preceded_by"] == ", ".join(f"{i:03d}" for i in range(100))


def test_pls_import_rejects_context_over_the_limit_instead_of_truncating():
    _ensure_backend_on_path()
    from services.pronunciation_pls import PlsError, VS_PLS_NS, parse_pls

    too_long = ",".join(f"{i:03d}" for i in range(128))
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<lexicon version="1.0" xmlns="http://www.w3.org/2005/01/pronunciation-lexicon" xmlns:vs="{VS_PLS_NS}" '
        'alphabet="ipa" xml:lang="en">'
        f'<lexeme vs:preceded-by="{too_long}"><grapheme>x</grapheme><alias>y</alias></lexeme></lexicon>'
    )
    with pytest.raises(PlsError):
        parse_pls(xml)
    assert VS_PLS_NS.startswith("https://voicestudio.sh/")


def test_oversized_context_is_rejected_without_a_quadratic_duplicate_scan(monkeypatch):
    _ensure_backend_on_path()
    import services.pronunciation as pron

    compiled = 0
    real_compile = pron.re.compile

    def counting_compile(*args, **kwargs):
        nonlocal compiled
        compiled += 1
        return real_compile(*args, **kwargs)

    monkeypatch.setattr(pron.re, "compile", counting_compile)
    huge = ",".join(f"w{i}" for i in range(20000))
    with pytest.raises(ValueError):
        pron.canonical_context(huge)
    # One compile per phrase the duplicate scan sees: the limit, not the import, bounds it.
    assert compiled <= pron.MAX_CONTEXT_CHARS // 3
    monkeypatch.undo()
    assert pron.canonical_context("a, A, b") == "a, b"


def test_unicode_whitespace_separates_neighbor_phrases():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "red", preceded_by="have"), _row("lead", "led", followed_by="pipe")]
    assert apply_pronunciation("I have read it", rows, "en") == "I have red it"
    assert apply_pronunciation("a lead　pipe", rows, "en") == "a led　pipe"
    assert apply_pronunciation("I have “read” it", rows, "en") == "I have “red” it"


def test_combining_marks_belong_to_the_neighboring_word():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    # A phrase ending in a vowel sign must not end inside a longer word…
    rows = [_row("एक", "EK", followed_by="की")]
    assert apply_pronunciation("एक की", rows, "hi") == "EK की"
    assert apply_pronunciation("एक कीमत", rows, "hi") == "एक कीमत"
    # …nor start inside one, nor stop before a following mark.
    rows = [_row("read", "red", preceded_by="मत"), _row("lead", "led", followed_by="pip")]
    assert apply_pronunciation("मत read", rows, "en") == "मत red"
    assert apply_pronunciation("कीमत read", rows, "en") == "कीमत read"
    assert apply_pronunciation("a lead piṕe", rows, "en") == "a lead piṕe"
    assert apply_pronunciation("a lead pip", rows, "en") == "a led pip"


def test_many_same_length_terms_group_without_an_all_pairs_scan():
    _ensure_backend_on_path()
    import services.pronunciation as pron

    # One contextual entry switches every rule onto the contextual matcher,
    # which groups equal-length terms by IGNORECASE equivalence. Comparing each
    # term with every earlier group is quadratic in the dictionary size, so
    # compare against the flat matcher over the same terms: both compile one
    # alternation, and only an all-pairs grouping scan sets them far apart.
    def best_time(contextual: bool) -> float:
        rows = [_row(f"term{i:05d}", f"spoken{i}") for i in range(8000)]
        rows.append(_row("read", "red", preceded_by="have" if contextual else ""))
        best = float("inf")
        for _ in range(3):
            pron._MATCHER_CACHE.clear()
            t0 = _clock()
            out = pron.apply_pronunciation("I have read term00001", rows, "en")
            best = min(best, _clock() - t0)
        assert out == "I have red spoken1"
        return best

    best_time(True)
    flat, contextual = best_time(False), best_time(True)
    assert contextual / flat < 3, f"Contextual grouping is super-linear: flat {flat:.3f}s, contextual {contextual:.3f}s"


def test_equivalence_key_agrees_with_regex_ignorecase_on_tricky_characters():
    _ensure_backend_on_path()
    import re

    from services.pronunciation import _ignorecase_key

    # Simple case folding per character, as the regex engine does: dotted and
    # dotless i, Kelvin sign, long s, final sigma, sharp s (never "ss").
    chars = "ßẞsSſkKKσςΣıiIİµμΜιͅΙθϑΘϐβΒǅǆǄ"
    for a in chars:
        for b in chars:
            same = re.fullmatch(re.escape(a), b, re.IGNORECASE) is not None
            assert (_ignorecase_key(a) == _ignorecase_key(b)) == same, (a, b)
    for a, b in [("Straße", "STRAẞE"), ("Straße", "STRASSE"), ("ſtraße", "STRASSE"), ("Kelvin", "kelvin")]:
        same = re.fullmatch(re.escape(a), b, re.IGNORECASE) is not None
        assert (_ignorecase_key(a) == _ignorecase_key(b)) == same, (a, b)


def test_prepared_matcher_is_reused_across_segments_and_rebuilt_on_change(monkeypatch):
    _ensure_backend_on_path()
    import services.pronunciation as pron

    pron._MATCHER_CACHE.clear()
    builds = 0
    real_build = pron._build_matcher

    def counting_build(*args, **kwargs):
        nonlocal builds
        builds += 1
        return real_build(*args, **kwargs)

    monkeypatch.setattr(pron, "_build_matcher", counting_build)
    rows = [_row("read", "red", preceded_by="have"), _row("lead", "led")]
    monkeypatch.setattr(pron, "load_entries_from_db", lambda: [dict(r) for r in rows])
    prepare = pron.speech_text_preparer(dictionary=True)
    for _ in range(20):
        assert prepare("I have read the lead", "en") == "I have red the led"
    assert builds == 1

    # An equal snapshot reuses the matcher; any changed field is a new one.
    assert pron.apply_pronunciation("I have read", [dict(r) for r in rows], "en") == "I have red"
    assert builds == 1
    changed = [_row("read", "rehd", preceded_by="have"), _row("lead", "led")]
    assert pron.apply_pronunciation("I have read", changed, "en") == "I have rehd"
    disabled = [_row("read", "red", preceded_by="have", enabled=0), _row("lead", "led")]
    assert pron.apply_pronunciation("I have read", disabled, "en") == "I have read"
    assert pron.apply_pronunciation("I have read", rows, "en", profile_id="v1") == "I have red"
    assert builds == 4
    # 1 and 1.0 are equal keys but different replacements once stringified.
    assert pron.apply_pronunciation("x", [_row("x", 1)], "en") == "1"
    assert pron.apply_pronunciation("x", [_row("x", 1.0)], "en") == "1.0"


def test_failed_context_retries_shorter_terms_without_rebuilding_the_dictionary(monkeypatch):
    _ensure_backend_on_path()
    import re

    from services.pronunciation import apply_pronunciation

    # Many distinct term lengths whose contexts all fail: each shorter retry
    # must not compile another pattern holding every shorter rule.
    rows = [_row("t" + "x" * k, f"r{k}", preceded_by="never") for k in range(1, 61)]
    text = "say " + "t" + "x" * 60 + " now"

    compiled: list[str] = []
    real_compile = re.compile

    def counting_compile(pattern, flags=0):
        if isinstance(pattern, str) and pattern.startswith("(?:(?P<term_"):
            compiled.append(pattern)
        return real_compile(pattern, flags)

    monkeypatch.setattr(re, "compile", counting_compile)
    assert apply_pronunciation(text, rows, "en") == text
    assert compiled, "the contextual dictionary pattern was not built"
    full = max(len(p) for p in compiled)
    total = sum(len(p) for p in compiled)
    # Per-length patterns add up to about one dictionary; rebuilding all
    # shorter rules per length adds up to about half a dictionary per length.
    assert total < 3 * full, f"compiled {total} pattern chars for a {full}-char dictionary"


@pytest.mark.parametrize(
    ("rows", "text", "expected"),
    [
        ([_row("lead", "leed", preceded_by="James’")], "James’ lead", "James’ leed"),
        ([_row("lead", "leed", preceded_by="James'")], "James' lead", "James' leed"),
        ([_row("read", "reed", followed_by="’em")], "read ’em", "reed ’em"),
        ([_row("read", "reed", followed_by="'em")], "read 'em", "reed 'em"),
        ([_row("read", "reed", followed_by='"quoted')], 'read "quoted', 'reed "quoted'),
        ([_row("read", "reed", preceded_by="said“")], "said“ read", "said“ reed"),
    ],
)
def test_context_phrase_with_apostrophe_or_quote_matches_literally(rows, text, expected):
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    assert apply_pronunciation(text, rows, "en") == expected


def test_quoted_neighbor_still_matches_after_the_literal_attempt():
    _ensure_backend_on_path()
    from services.pronunciation import apply_pronunciation

    rows = [_row("read", "red", preceded_by="had"), _row("read", "reed", followed_by="em")]
    assert apply_pronunciation('I had "read" it', rows, "en") == 'I had "red" it'
    assert apply_pronunciation("read 'em", rows, "en") == "reed 'em"
    assert apply_pronunciation("had" + " " * 70 + "read", rows, "en") == "had" + " " * 70 + "read"
