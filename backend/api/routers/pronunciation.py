"""
Pronunciation dictionary router — Expressive-TTS Spec 01 Phase 1.

CRUD for the DB-backed, per-language pronunciation dictionary the
``PronunciationPanel`` (Settings → Pronunciation) edits, plus a model-free
``/pronunciation/test`` dry-run. Entries are applied as pure text substitution
before synthesis (see ``services/pronunciation.apply_pronunciation`` and the
generate path), so a saved entry actually changes the audio on every engine.

Endpoints (admin-gated; loopback or authenticated server mode):
    GET    /pronunciation              → list every entry
    POST   /pronunciation              → create one entry
    PUT    /pronunciation/{entry_id}   → update an entry (partial)
    DELETE /pronunciation/{entry_id}   → remove an entry
    POST   /pronunciation/test         → dry-run substitution (no model)
    GET    /pronunciation/export       → all entries as JSON (round-trips import)
    POST   /pronunciation/import       → bulk add entries from JSON

Voice scope (#3873): an entry may carry a ``profile_id`` (a saved voice). It then
applies only when that voice generates, over the language/global entries
(global -> language -> voice -> voice + language, most specific wins). Without
``profile_id`` the list/export/import endpoints work on the language dictionary
only, so existing clients see no change; with it they work on that voice's own
dictionary. Deleting a voice deletes its entries.

Scope: ``language='*'`` is global (applies to every request); a language id
(``'en'``, ``'kbt'``; picker names like ``'Spanish'`` are saved as their id)
applies only when the request language resolves to the same id.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from api.dependencies import require_admin
from core.db import db_conn
from services.pronunciation import (
    CMU_TOKEN as _CMU_TOKEN,
    IPA_BAD as _IPA_BAD,
    MAX_CONTEXT_CHARS,
    active_terms_for_language,
    canonical_context,
    inert_entries_for_language,
    language_scope_key,
    load_entries_from_db,
    dictionary_enabled,
    phoneme_formats_for_engine,
    speech_text_preparer,
)

logger = logging.getLogger("omnivoice.pronunciation")
router = APIRouter(dependencies=[Depends(require_admin)])

_VALID_TYPES = ("respelling", "ipa", "cmu")
_ALL_LANG = "*"
_CONTEXT_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _validate_context(field_name: str, value: Optional[str]) -> str:
    """Validate and canonicalize optional ``preceded_by`` / ``followed_by`` text."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if _CONTEXT_CTRL_RE.search(raw):
        raise HTTPException(
            status_code=400,
            detail=f"'{field_name}' contains invalid control characters.",
        )
    try:
        return canonical_context(raw)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"'{field_name}' must be at most {MAX_CONTEXT_CHARS} characters.",
        ) from None

# IPA: the input is validated as a non-empty string of Unicode letters / IPA
# extension codepoints + the usual suprasegmental marks; we reject ASCII control
# and the bracket/pipe chars that would collide with the inline grammar. This is
# a charset gate (catches obvious garbage early), not a full IPA grammar.
# CMU / ARPABET: space-separated phoneme tokens (letters + an optional 0-2 stress
# digit), e.g. "N AH0 V AE1 D AH0". The rules live with the PLS reader, which
# applies them when choosing among a lexeme's readings.


# The token shape saved before strict ARPABET validation. A backup holding such
# rows must still restore; they stay inert and are reported as not applied.
_LEGACY_CMU_TOKEN = re.compile(r"^[A-Za-z]{1,3}[0-2]?$")


def _validate_type_replacement(etype: str, replacement: str, *, restoring: bool = False) -> None:
    """Raise 400 on a phoneme replacement that's obviously malformed.

    Respelling rows accept any text. IPA rows must be a non-empty string free of
    bracket/pipe/control chars. CMU rows must be space-separated ARPABET tokens.
    Validating on save (not at synth) means a model never sees garbage phonemes
    (Spec 01 §R3 — never pass unvalidated phoneme strings to a model).
    """
    if etype == "respelling":
        return
    rep = (replacement or "").strip()
    if not rep:
        raise HTTPException(
            status_code=400,
            detail=f"A {etype.upper()} entry needs a phoneme string in 'replacement'.",
        )
    if etype == "ipa":
        if _IPA_BAD.search(rep):
            raise HTTPException(
                status_code=400,
                detail="That IPA string contains brackets, a pipe, or control characters. "
                       "Use plain IPA symbols, e.g. ˈnɛvʌdə.",
            )
    elif etype == "cmu":
        tokens = rep.split()
        accepted = _LEGACY_CMU_TOKEN if restoring else _CMU_TOKEN
        bad = [tok for tok in tokens if not accepted.match(tok)]
        if not tokens or bad:
            bad_preview = ", ".join(bad[:5])
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid CMU/ARPABET token(s): {bad_preview}. "
                    "Use standard space-separated ARPABET phonemes with optional 0-2 stress on vowels only, "
                    "e.g. N AH0 V AE1 D AH0."
                ),
            )


def _norm_language(language: Optional[str]) -> str:
    """Normalize a scope to '*' (global) or a language id (``language_scope_key``):
    picker names resolve to their id, regional tags to the base id."""
    return language_scope_key(language) or _ALL_LANG


_COLS = "id, term, replacement, type, language, enabled, created_at, profile_id, preceded_by, followed_by"


def _check_profile(profile_id: Optional[str]) -> str:
    """``""`` (every voice) or an existing voice's id; 404 for an unknown voice."""
    pid = (profile_id or "").strip()
    if not pid:
        return ""
    with db_conn() as conn:
        found = conn.execute("SELECT 1 FROM voice_profiles WHERE id = ?", (pid,)).fetchone()
    if found is None:
        raise HTTPException(status_code=404, detail="No such voice.")
    return pid


def _row_to_dict(r) -> dict:
    d = dict(r)
    d["enabled"] = bool(d.get("enabled"))
    # ``scope`` is the UI-facing alias for ``language`` ('*' shows as Global).
    d["scope"] = d.get("language") or _ALL_LANG
    d["preceded_by"] = d.get("preceded_by") or ""
    d["followed_by"] = d.get("followed_by") or ""
    return d


# ── Schemas ──────────────────────────────────────────────────────────────────


class PronEntry(BaseModel):
    term: str
    replacement: str = ""
    type: str = "respelling"
    language: str = _ALL_LANG
    enabled: bool = True
    # "" = every voice (the language dictionary); else a saved voice's id.
    profile_id: str = ""
    preceded_by: str = ""
    followed_by: str = ""


class PronEntryUpdate(BaseModel):
    term: Optional[str] = None
    replacement: Optional[str] = None
    type: Optional[str] = None
    language: Optional[str] = None
    enabled: Optional[bool] = None
    preceded_by: Optional[str] = None
    followed_by: Optional[str] = None


class PronTestRequest(BaseModel):
    text: str
    language: Optional[str] = None
    profile_id: Optional[str] = None  # include this voice's entries, as synthesis does
    engine: Optional[str] = None  # defaults to active TTS engine when omitted


class PronImportRequest(BaseModel):
    entries: List[PronEntry]
    replace: bool = False  # True → clear existing rows first (this scope only)
    # Where the rows land, and what ``replace`` clears: "" = the language
    # dictionary, else one voice's. A row's own ``profile_id`` is ignored.
    profile_id: str = ""


# ── CRUD ─────────────────────────────────────────────────────────────────────


@router.get("/pronunciation")
def list_entries(profile_id: Optional[str] = Query(None)):
    """The language dictionary, or one voice's own entries with ``profile_id``."""
    pid = (profile_id or "").strip()
    return [_row_to_dict(r) for r in load_entries_from_db()
            if (r.get("profile_id") or "") == pid]


@router.post("/pronunciation")
def create_entry(entry: PronEntry):
    term = entry.term.strip()
    if not term:
        raise HTTPException(status_code=400, detail="A pronunciation entry needs a term.")
    etype = (entry.type or "respelling").strip().lower()
    if etype not in _VALID_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown entry type {entry.type!r}. Use one of: {', '.join(_VALID_TYPES)}.",
        )
    _validate_type_replacement(etype, entry.replacement)
    preceded_by = _validate_context("preceded_by", entry.preceded_by)
    followed_by = _validate_context("followed_by", entry.followed_by)
    pid = _check_profile(entry.profile_id)
    eid = str(uuid.uuid4())[:12]
    now = time.time()
    lang = _norm_language(entry.language)
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO pronunciation_entries "
            "(id, term, replacement, type, language, enabled, created_at, profile_id, preceded_by, followed_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (eid, term, entry.replacement, etype, lang, 1 if entry.enabled else 0, now, pid, preceded_by, followed_by),
        )
        row = conn.execute(
            f"SELECT {_COLS} FROM pronunciation_entries WHERE id = ?", (eid,)  # nosec B608 - constant
        ).fetchone()
    return _row_to_dict(row)


@router.put("/pronunciation/{entry_id}")
def update_entry(entry_id: str, patch: PronEntryUpdate):
    with db_conn() as conn:
        existing = conn.execute(
            f"SELECT {_COLS} FROM pronunciation_entries WHERE id = ?", (entry_id,)  # nosec B608 - constant
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="No such pronunciation entry.")

        # Validate type + replacement only when either field is edited so existing
        # legacy rows (e.g. pre-validation CMU tokens) can still be disabled or
        # re-scoped instead of being trapped enabled (#4727).
        new_type = (patch.type.strip().lower() if patch.type is not None else existing["type"]) or "respelling"
        if patch.type is not None and new_type not in _VALID_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown entry type {patch.type!r}. Use one of: {', '.join(_VALID_TYPES)}.",
            )
        if patch.type is not None or patch.replacement is not None:
            new_replacement = patch.replacement if patch.replacement is not None else existing["replacement"]
            _validate_type_replacement(new_type, new_replacement)

        fields, params = [], []
        if patch.term is not None:
            term = patch.term.strip()
            if not term:
                raise HTTPException(status_code=400, detail="A pronunciation entry needs a term.")
            fields.append("term = ?"); params.append(term)
        if patch.replacement is not None:
            fields.append("replacement = ?"); params.append(patch.replacement)
        if patch.type is not None:
            fields.append("type = ?"); params.append(new_type)
        if patch.language is not None:
            fields.append("language = ?"); params.append(_norm_language(patch.language))
        if patch.enabled is not None:
            fields.append("enabled = ?"); params.append(1 if patch.enabled else 0)
        if patch.preceded_by is not None:
            fields.append("preceded_by = ?"); params.append(_validate_context("preceded_by", patch.preceded_by))
        if patch.followed_by is not None:
            fields.append("followed_by = ?"); params.append(_validate_context("followed_by", patch.followed_by))
        if not fields:
            raise HTTPException(
                status_code=400,
                detail="PUT body was empty. Include at least one field to change, or DELETE the entry.",
            )
        params.append(entry_id)
        # nosec B608 - `fields` are fixed literal assignments ("term = ?", …) from
        # the allowlist above; every user value is a bound `?` parameter, never
        # interpolated. The f-string only joins constant column fragments.
        conn.execute(
            f"UPDATE pronunciation_entries SET {', '.join(fields)} WHERE id = ?",  # nosec B608
            params,
        )
        row = conn.execute(
            f"SELECT {_COLS} FROM pronunciation_entries WHERE id = ?", (entry_id,)  # nosec B608 - constant
        ).fetchone()
    return _row_to_dict(row)


@router.delete("/pronunciation/{entry_id}")
def delete_entry(entry_id: str):
    with db_conn() as conn:
        cur = conn.execute("DELETE FROM pronunciation_entries WHERE id = ?", (entry_id,))
    return {"deleted": cur.rowcount > 0}


# ── Dry-run + import/export ───────────────────────────────────────────────────


@router.post("/pronunciation/test")
def test_substitution(req: PronTestRequest):
    """Show the post-substitution text for ``req.text`` — no model call.

    Applies the same dictionary + inline ``[[…]]`` resolution the synth path
    runs for ``req.engine`` (or the active TTS engine when omitted), so the user
    sees the exact text or lowered phoneme markup the engine will be handed.
    """
    from services.text_normalization import normalize_for_tts
    from services.tts_backend import active_backend_id, get_backend_class

    pid = _check_profile(req.profile_id)
    target_engine = (req.engine or "").strip() or active_backend_id()
    try:
        engine = get_backend_class(target_engine)
    except ValueError:
        engine = None  # unknown engine: no phoneme support to report
    language = req.language
    if language and language.strip().lower() in ("*", "auto"):
        language = None
    # Same rows in the same order as synthesis, so duplicate terms resolve alike;
    # none when the dictionary is switched off (inline overrides still apply).
    rows = load_entries_from_db() if dictionary_enabled() else []
    prepare = speech_text_preparer(engine=engine, rows=rows)
    substituted = str(prepare(req.text, language, profile_id=pid))
    applied_terms = active_terms_for_language(rows, language, pid, engine=engine)
    # Unsupported phoneme rows that match req.text (e.g. IPA on OmniVoice, or
    # CMU on non-OmniVoice engines) stay inert and are surfaced separately so
    # the UI can explain why (#1949) without noisy hits for absent terms.
    inert = inert_entries_for_language(
        rows, language, pid, engine=engine,
        text=normalize_for_tts(req.text.strip(), language),
    )
    return {
        "input": req.text,
        "substituted": substituted,
        "changed": substituted != req.text.strip(),
        "applied_terms": applied_terms,
        # Present but not honoured on this engine: [{term, type}, …]. Empty when honoured.
        "inert_entries": inert,
        "engine": target_engine,
        "phoneme_formats": list(phoneme_formats_for_engine(engine)),
    }


@router.get("/pronunciation/export")
def export_entries(
    profile_id: Optional[str] = Query(None),
    format: str = Query("json", pattern="^(json|pls)$"),
):
    """The language dictionary (or one voice's, with ``profile_id``) as a
    JSON-serializable list (round-trips ``/import`` with the same scope), or
    with ``format=pls`` as a W3C pronunciation lexicon of its enabled entries."""
    # Entry order is precedence order; importing rows back in this order
    # reproduces it.
    pid = (profile_id or "").strip()
    rows = [r for r in load_entries_from_db() if (r.get("profile_id") or "") == pid]
    if format == "pls":
        from fastapi.responses import Response

        from services.pronunciation_pls import PlsError, to_pls

        enabled = [r for r in rows if r["enabled"]]
        languages = {r["language"] for r in enabled}
        # A lexicon has one language. Rows for every language say "und", which
        # imports back as every language; rows for several languages cannot
        # share one lexicon without widening some of them on reimport.
        if len(languages) > 1:
            raise HTTPException(
                status_code=400,
                detail="A PLS lexicon holds one language, and this dictionary has entries "
                       "for several. Export it as JSON to keep each entry's language.",
            )
        language = next(iter(languages), _ALL_LANG)
        language = "und" if language == _ALL_LANG else language
        try:
            lexicon = to_pls(enabled, language)
        except PlsError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return Response(
            lexicon,
            media_type="application/pls+xml",
            headers={"Content-Disposition": 'attachment; filename="pronunciation.pls"'},
        )
    def _export_item(r: dict) -> dict:
        item = {
            "term": r["term"], "replacement": r["replacement"], "type": r["type"],
            "language": r["language"], "enabled": bool(r["enabled"]),
        }
        if r.get("preceded_by"):
            item["preceded_by"] = r["preceded_by"]
        if r.get("followed_by"):
            item["followed_by"] = r["followed_by"]
        return item

    return {"entries": [_export_item(r) for r in rows]}


class PlsParseRequest(BaseModel):
    text: str


@router.post("/pronunciation/parse-pls")
def parse_pls_entries(req: PlsParseRequest):
    """Read a PLS lexicon into entries for ``/pronunciation/import``.

    Nothing is saved. Entries take the lexicon's language (``*`` when it has
    none or says ``und``). Rows with an unsupported phoneme alphabet or a
    phoneme string this dictionary would reject are left out and counted in
    ``skipped``.
    """
    from services.pronunciation_pls import PlsError, parse_pls

    try:
        parsed = parse_pls(req.text)
    except PlsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    raw_language = (parsed["language"] or "").strip()
    language = _ALL_LANG if raw_language.lower() in ("", "und") else _norm_language(raw_language)
    entries, skipped = [], parsed["skipped"]
    for entry in parsed["entries"]:
        try:
            _validate_type_replacement(entry["type"], entry["replacement"])
        except HTTPException:
            skipped += 1
            continue
        entries.append({**entry, "language": language, "enabled": True})
    return {"entries": entries, "skipped": skipped}


@router.post("/pronunciation/import")
def import_entries(req: PronImportRequest):
    """Bulk-add entries. ``replace=true`` clears the table first.

    Each entry is validated like ``POST /pronunciation``; one bad row fails the
    whole import (400) so the table is never left half-applied.
    """
    now = time.time()
    pid = _check_profile(req.profile_id)
    cleaned = []
    for e in req.entries:
        term = e.term.strip()
        if not term:
            continue  # silently skip blank terms — they're a no-op anyway
        etype = (e.type or "respelling").strip().lower()
        if etype not in _VALID_TYPES:
            raise HTTPException(
                status_code=400,
                detail=f"Entry {term!r}: unknown type {e.type!r}.",
            )
        _validate_type_replacement(etype, e.replacement, restoring=True)
        preceded_by = _validate_context("preceded_by", e.preceded_by)
        followed_by = _validate_context("followed_by", e.followed_by)
        cleaned.append((str(uuid.uuid4())[:12], term, e.replacement, etype,
                        _norm_language(e.language), 1 if e.enabled else 0, now, pid,
                        preceded_by, followed_by))
    with db_conn() as conn:
        if req.replace:
            # Only this scope: replacing the language dictionary must not wipe
            # the voices' own dictionaries, and vice versa.
            conn.execute("DELETE FROM pronunciation_entries WHERE profile_id = ?", (pid,))
        conn.executemany(
            "INSERT INTO pronunciation_entries "
            "(id, term, replacement, type, language, enabled, created_at, profile_id, preceded_by, followed_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            cleaned,
        )
    return {"imported": len(cleaned), "replaced": req.replace}
