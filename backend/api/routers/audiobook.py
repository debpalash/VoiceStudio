"""Audiobook creator endpoints (parity Wave 5).

``POST /audiobook/plan`` — pure preview: parse a chapter-delimited script
(Markdown ``# H1`` chapters, inline ``[voice:NAME]`` / ``[pause …]``) into the
chapter/span plan, no synthesis.

``POST /audiobook`` — the synth job: render each chapter through the active TTS
backend (reusing ``services.audiobook.synthesize_chapter`` + ``chunked_tts``),
then mux the chapter WAVs into a chapterized **m4b** (FFMETADATA1 chapters via
``build_m4b_cmd``). Progress streams as Server-Sent Events, mirroring the dub
pipeline. ffmpeg-gated — without ffmpeg the job reports an error event and
stops (the m4b is the only output format).

``GET /audiobook/jobs`` + ``POST /audiobook/resume/{job_id}`` — durable
crash-resume: an interrupted render persists its plan + params to a
``resume.json`` manifest in the job work dir, so it can be resumed later (the
content-addressed chapter cache makes finished chapters instant) even without
the original script. The resume UI affordance remains a follow-up.

epub/pdf ingest, ACX mastering shipped; the resume UI surface remains a follow-up.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import time
import uuid

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from core import voice_leases
from services.reference_transcript import stored_reference_transcript
from core.render_trace import call as trace_call, stage as trace_stage

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from api.dependencies import consumer_generation, require_consumer_reads_admin_writes
from pydantic import BaseModel, ConfigDict, Field

from services.audiobook import (
    StaleReview,
    ExpressiveOptions,
    _note_chunk_done,
    parse_audiobook_script,
    synthesize_chapter,
)
from services.longform_render import (
    CacheLease,
    LONGFORM_CACHE_SUBDIR,
    LOUDNESS_PRESETS,
    build_concat_list,
    build_ffmetadata,
    build_render_cmd,
    prune_cache_dir,
    write_lf_text,
)
from services import longform_resume  # pure (no torch) — durable resume manifest
from services.expression import apply_span_emotion
from services.longform_progress import RenderProgress, chapter_weight
from core.scrub import scrub_text

logger = logging.getLogger("omnivoice.audiobook")
router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])

# A cover filename as produced by /audiobook/cover: 12 hex chars + image ext.
# An exact-match allowlist is the strongest barrier (and the one CodeQL's
# path-injection query recognizes) — anything else is rejected outright.
_COVER_NAME_RE = re.compile(r"^[0-9a-f]{12}\.(?:jpg|jpeg|png)$")


def _safe_cover_path(cover_path: str | None) -> str | None:
    """Confine a user-supplied cover to the upload directory before it can flow
    into ffmpeg.

    Covers only ever come from ``/audiobook/cover``, which writes them to
    ``OUTPUTS_DIR/audiobook_covers`` with a generated name. We rebuild the path
    from the basename alone (``os.path.basename`` strips any directory component
    or ``..`` traversal) joined onto that fixed directory, so no caller-supplied
    path — absolute or relative — can escape it. Returns the path only if the
    file actually exists there, else None."""
    if not cover_path:
        return None
    from core.config import OUTPUTS_DIR
    name = os.path.basename(cover_path)
    if not _COVER_NAME_RE.match(name):
        return None  # not a name the upload endpoint could have produced
    cover_dir = os.path.realpath(os.path.join(OUTPUTS_DIR, "audiobook_covers"))
    real = os.path.realpath(os.path.join(cover_dir, name))
    # Containment check on the resolved path itself — it must live inside the
    # covers dir. Belt-and-suspenders over the regex+basename above; the
    # commonpath form is the path-injection barrier static analysis recognizes.
    if os.path.commonpath([real, cover_dir]) != cover_dir:
        return None
    return real if os.path.isfile(real) else None


class ExpressiveMixin(BaseModel):
    """Optional expressive/quality knobs shared by every longform front door
    (#1208). All optional — an omitted field reproduces today's exact render.

    * Sampling: ``num_step`` / ``guidance_scale`` / ``position_temperature`` /
      ``class_temperature`` / ``postprocess_output`` — the same surface the
      Voice page's Production Overrides expose. Unset → the documented longform
      preset (num_step 32, guidance 2.0, model-default temps, postprocess on).
    * ``seed`` — a book-level determinism override (else the profile's pinned
      seed, else fresh-render variety).
    * Emotion (IndexTTS2 only): ``emo_vector`` (8 floats) / ``emo_text`` /
      ``emo_alpha`` — reach engines that understand them via the generic synth
      closure; other engines ignore them.
    * ``vary_repeats`` — cache opt-out: give identical repeated lines distinct
      takes instead of replaying one recording (default off = today).
    """

    model_config = ConfigDict(allow_inf_nan=False)

    # Bounds so a loopback POST (reachable by a browser-tab CSRF) can't pin a
    # GPU-pool worker with an absurd step count or otherwise feed the sampler
    # nonsense. Ranges are generous supersets of the Voice-page controls; unset
    # (None) still means "use the longform default", unchanged. (#1208)
    # Join settings (ms of silence between lines / paragraphs, edge trimming).
    # Zero / false keep the legacy hard joins.
    line_gap_ms: int = Field(default=0, ge=0, le=5000)
    paragraph_gap_ms: int = Field(default=0, ge=0, le=5000)
    trim_edges: bool = False
    num_step: int | None = Field(default=None, ge=1, le=512)
    guidance_scale: float | None = Field(default=None, ge=0.0, le=20.0)
    position_temperature: float | None = Field(default=None, ge=0.0, le=100.0)
    class_temperature: float | None = Field(default=None, ge=0.0, le=100.0)
    postprocess_output: bool | None = None
    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)
    emo_vector: list[float] | None = Field(default=None, min_length=8, max_length=8)
    emo_text: str | None = Field(default=None, max_length=500)
    emo_alpha: float | None = Field(default=None, ge=0.0, le=1.0)
    vary_repeats: bool = False


def _expressive_opts(req: "ExpressiveMixin") -> ExpressiveOptions:
    """Lower a request's expressive fields into the typed engine-options object."""
    return ExpressiveOptions(
        num_step=req.num_step,
        guidance_scale=req.guidance_scale,
        position_temperature=req.position_temperature,
        class_temperature=req.class_temperature,
        postprocess_output=req.postprocess_output,
        seed=req.seed,
        emo_vector=tuple(req.emo_vector) if req.emo_vector else None,
        emo_text=(req.emo_text or None),
        emo_alpha=req.emo_alpha,
        vary_repeats=bool(req.vary_repeats),
        line_gap_ms=int(req.line_gap_ms),
        paragraph_gap_ms=int(req.paragraph_gap_ms),
        trim_edges=bool(req.trim_edges),
    )


class AudiobookPlanRequest(BaseModel):
    text: str
    default_voice: str | None = None


@router.post("/audiobook/plan")
@consumer_generation
def audiobook_plan(req: AudiobookPlanRequest) -> dict:
    """Parse a script into a chapter/span plan (pure preview, no synthesis)."""
    plan = parse_audiobook_script(req.text, default_voice=req.default_voice)
    return plan.to_dict()


#: Cover size cap mirrors longform_render's guard (8 MB — a book cover, not a
#: payload). Kept in sync intentionally; the render builder re-validates too.
_COVER_MAX_BYTES = 8 * 1024 * 1024
#: Import upload cap — a generous ceiling for a .txt/.md/.epub manuscript that
#: still stops a memory-exhaustion upload (the whole file is read into RAM).
_IMPORT_MAX_BYTES = 64 * 1024 * 1024
#: Upper bound on chapters in a single /longform/render plan — far above any real
#: book, but stops a pathological request from allocating/holding the job forever.
_MAX_CHAPTERS = 10_000


@router.post("/audiobook/import")
@consumer_generation
async def audiobook_import(file: UploadFile = File(...)) -> dict:
    """Import a ``.txt``/``.md``/``.epub``/``.pdf`` into a chapter-delimited script.

    EPUB is parsed in spine order (stdlib only, local); PDF text is extracted
    with pypdf (pure-Python) then chapterized; plain text gets ``# `` headings
    inserted ahead of obvious chapter-title lines. Returns the script text (for
    the editor) + the resulting chapter count."""
    from services.longform_import import (
        chapterize_plaintext,
        epub_to_chapter_script,
        pdf_to_chapter_script,
    )

    name = (file.filename or "").lower()
    data = await file.read(_IMPORT_MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="empty file")
    if len(data) > _IMPORT_MAX_BYTES:
        raise HTTPException(status_code=400, detail="file too large (max 64 MB)")
    if name.endswith(".epub"):
        try:
            script = epub_to_chapter_script(data)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"couldn't parse EPUB: {scrub_text(str(e))}")
    elif name.endswith(".pdf"):
        try:
            script = pdf_to_chapter_script(data)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"couldn't parse PDF: {scrub_text(str(e))}")
    else:
        from services.text_upload import decode_text_upload
        script = chapterize_plaintext(decode_text_upload(data))
    if not script.strip():
        raise HTTPException(status_code=400, detail="no text found in the file")
    plan = parse_audiobook_script(script)
    return {"text": script, "chapters": plan.chapter_count}


@router.post("/audiobook/cover")
@consumer_generation
async def audiobook_cover(cover: UploadFile = File(...)) -> dict:
    """Upload a cover image; returns a server-side ``path`` to pass back as
    ``cover_path`` in the synth request. Validated here (jpg/png + size cap) and
    again at render time."""
    from core.config import OUTPUTS_DIR

    ext = os.path.splitext(cover.filename or "")[1].lower()
    if ext not in (".jpg", ".jpeg", ".png"):
        raise HTTPException(status_code=400, detail="cover must be a .jpg or .png")
    data = await cover.read(_COVER_MAX_BYTES + 1)
    if not data or len(data) > _COVER_MAX_BYTES:
        raise HTTPException(status_code=400, detail="cover must be between 1 byte and 8 MB")
    cover_dir = os.path.join(OUTPUTS_DIR, "audiobook_covers")
    os.makedirs(cover_dir, exist_ok=True)
    path = os.path.join(cover_dir, f"{uuid.uuid4().hex[:12]}{ext}")
    with open(path, "wb") as f:
        f.write(data)
    return {"path": path}


TakeId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ChapterTakes = Annotated[dict[int, TakeId], Field(min_length=1, max_length=8)]


class AudiobookRequest(ExpressiveMixin):
    verification: Literal["off", "check", "retake", "review"] = "off"
    review_sources: list[TakeId] = Field(default_factory=list, max_length=10000)
    selected_takes: dict[int, ChapterTakes] = Field(default_factory=dict, max_length=10000)
    text: str
    default_voice: str | None = None   # voice profile id; None = engine default
    language: str | None = None        # None/"Auto" → profile language, else autodetect (#505)
    bitrate: str = "128k"
    format: str = "m4b"                 # "m4b" | "mp3"
    loudness: str | None = None         # None/"off" | "acx" | "podcast" (opt-in)
    cover_path: str | None = None       # server-side path to a jpg/png cover
    # Global tags embedded in the output: {title, author, narrator, year,
    # genre, description}. Player-visible (Apple Books / Audible read these).
    metadata: dict | None = None
    # Optional pronunciation lexicon {word: respelling} applied before synthesis.
    lexicon: dict | None = None
    # Optional cast map {[voice:NAME] → profile id} for multi-voice books (#1217).
    # Absent/empty reproduces today's exact render + cache keys.
    voice_map: dict[str, str] | None = None


def _resolve_voice(profile_id: str | None) -> dict:
    """Map a voice-profile id to (ref_audio, ref_text, instruct, seed).

    Compact form of the resolver in generation.py — covers locked, design and
    clone profiles. Returns all-None for the engine default (no profile).
    """
    out = {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None}
    if not profile_id:
        return out
    from core.config import VOICES_DIR
    from core.db import db_conn
    from core.path_security import contained_join

    with db_conn() as conn:
        row = conn.execute("SELECT * FROM voice_profiles WHERE id=?", (profile_id,)).fetchone()
    if not row:
        return out
    try:
        kind = row["kind"] or "clone"
    except (KeyError, IndexError):
        kind = "clone"
    if row["is_locked"] and row["locked_audio_path"]:
        out["ref_audio"] = contained_join(VOICES_DIR, row["locked_audio_path"])
        out["ref_text"] = stored_reference_transcript(row)
        out["instruct"] = row["instruct"]
    elif kind == "design":
        out["ref_audio"] = contained_join(VOICES_DIR, row["ref_audio_path"])
        out["ref_text"] = stored_reference_transcript(row) if out["ref_audio"] else None
        out["instruct"] = row["instruct"]
    else:
        out["ref_audio"] = contained_join(VOICES_DIR, row["ref_audio_path"])
        out["ref_text"] = stored_reference_transcript(row)
        out["instruct"] = row["instruct"]
    try:
        if row["seed"] is not None:
            out["seed"] = row["seed"]
    except (KeyError, IndexError):
        pass
    return out


def _portable_ref_audio(ref_audio: str | None) -> str | None:
    """A reference-audio path as the cache keys see it (#2279).

    Inside the voices dir it becomes ``voices:<relative path>`` — the same for
    any data-dir location or spelling; anything else (engine default, a path a
    caller passed through) is returned unchanged.
    """
    if not ref_audio:
        return ref_audio
    from core.config import VOICES_DIR

    try:
        rel = os.path.relpath(os.path.abspath(ref_audio), os.path.abspath(VOICES_DIR))
    except ValueError:  # another drive on Windows
        return ref_audio
    if rel == os.curdir or rel.startswith(os.pardir) or os.path.isabs(rel):
        return ref_audio
    return "voices:" + rel.replace(os.sep, "/")


def _voices_dir() -> str:
    from core.config import VOICES_DIR

    return VOICES_DIR


def _legacy_ref_audios(ref_audio: str | None, old_roots: list[str]) -> list[str | None]:
    """Every absolute spelling a pre-#2279 build could have keyed ``ref_audio``
    by: the current one, then one per voices root the cache was rendered
    under before (``remember_voices_root``) — so an entry written before a
    data-dir move is still found after it. Index-aligned with
    ``[current, *old_roots]``."""
    from core.config import VOICES_DIR
    from services.longform_render import rebase_path

    return [ref_audio, *(rebase_path(ref_audio, VOICES_DIR, r) for r in old_roots)]


def _voice_profile_exists(profile_id: str | None) -> bool:
    """True iff ``profile_id`` names a real voice profile (#1217).

    Used to distinguish an exact profile id (a UUID someone passed as a span
    voice) from a bare ``[voice:NAME]`` name that has no cast mapping — the
    former resolves as-is, the latter falls back to the book default instead of
    silently missing and dropping to the engine default."""
    if not profile_id:
        return False
    from core.db import db_conn

    with db_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM voice_profiles WHERE id=? LIMIT 1", (profile_id,)
        ).fetchone()
    return row is not None


def _summary_voice_rows(chapters, default_voice, voice_map) -> list[dict]:
    """``{"id","name"}`` for each distinct profile used, in order of first use."""
    from core.db import db_conn

    used = dict.fromkeys(
        pid
        for chapter in chapters
        for span in chapter.spans
        if (pid := _map_span_voice(span.voice_id, default_voice, voice_map))
    )
    if not used:
        return []
    placeholders = ", ".join("?" * len(used))
    query = f"SELECT id, name FROM voice_profiles WHERE id IN ({placeholders})"  # nosec B308 B608 - placeholders only
    with db_conn() as conn:
        found = dict(tuple(row)[:2] for row in conn.execute(query, tuple(used)).fetchall())
    return [{"id": pid, "name": found.get(pid) or ""} for pid in used]


def _summary_options(opts, backend_cls) -> dict:
    """Settings that differ from a default render, using effective engine values."""
    from services.tts_backend import OmniVoiceBackend

    chosen = opts or ExpressiveOptions()
    recorded = chosen.to_manifest()
    if backend_cls is OmniVoiceBackend or getattr(backend_cls, "supports_native_omnivoice_controls", False):
        recorded.update(_omnivoice_sampling_kwargs(chosen))
    defaults = ExpressiveOptions().to_manifest()
    return {k: v for k, v in recorded.items() if k not in defaults or defaults[k] != v}


def _render_summary(chapters, default_voice, voice_map, language, fmt, opts) -> dict:
    """Content-free description of a finished render (voices, engine, settings)."""
    from services.longform_render import render_summary
    from services.tts_backend import active_backend_id, get_backend_class

    from services.omnivoice_runner import effective_engine_id

    engine = effective_engine_id(active_backend_id())
    return render_summary(
        chapters,
        voices=_summary_voice_rows(chapters, default_voice, voice_map),
        engine_id=engine,
        language=language,
        fmt=fmt,
        options=_summary_options(opts, get_backend_class(engine)),
    )


def _map_span_voice(
    voice_id: str | None, default_voice: str | None, voice_map: dict | None
) -> str | None:
    """Translate a span's voice token to the profile id to synthesize with (#1217).

    A span's ``voice_id`` is whatever the longform parser captured from
    ``[voice:NAME]`` — the raw human NAME, never a profile id. Resolve it:

      * ``None``/empty (a run with no ``[voice:]``) → ``default_voice``.
      * a NAME present in ``voice_map`` → its mapped profile id. THIS is the
        multi-voice cast fix: before it, a NAME was handed straight to
        ``_resolve_voice`` as if it were a profile id, always missed (profile
        ids are UUIDs), and every ``[voice:…]`` silently rendered in the engine
        default — so ``[voice:Mara]``/``[voice:Cole]`` sounded identical.
      * an unmapped token that IS a real profile id (someone passed an exact id)
        → itself, unchanged (exact-id back-compat, e.g. Stories spans).
      * an unmapped token that is NOT a real profile id (a NAME with no cast
        entry) → ``default_voice`` (fixes the silent-default bug for unmapped
        names: no longer treated as a literal id).
    """
    if not voice_id:
        return default_voice
    if voice_map:
        mapped = voice_map.get(voice_id)
        if mapped:
            return mapped
    if _voice_profile_exists(voice_id):
        return voice_id
    return default_voice


def _resolve_default_language(language: str | None, default_voice: str | None) -> str | None:
    """Pick the language to thread into the longform synth callable.

    Priority (mirrors the single-shot /generate path, #533): an explicit
    non-Auto request ``language`` wins; otherwise the selected profile's stored
    language drives it; otherwise ``None`` (genuine Auto — the engine
    autodetects, exactly as before). Hardcoding ``None`` here (#505 B2) let the
    engine re-autodetect per chunk, so a non-English clone flipped to the wrong
    language on short/ambiguous chapters.
    """
    if language and language != "Auto":
        return language
    if default_voice:
        from core.db import db_conn
        with db_conn() as conn:
            row = conn.execute(
                "SELECT language FROM voice_profiles WHERE id=?", (default_voice,)
            ).fetchone()
        if row:
            try:
                prof_lang = row["language"]
            except (KeyError, IndexError):
                prof_lang = None
            if prof_lang and prof_lang != "Auto":
                return prof_lang
    return None


#: Longform renders run at the model's documented quality preset (#1139).
#: This used to be an accident of omission — the synth wrappers below passed
#: no num_step/guidance_scale, silently inheriting OmniVoiceGenerationConfig's
#: defaults (32 / 2.0) while interactive /generate defaults to num_step=16 —
#: and users correctly heard audiobooks as more stable than the Voice page.
#: Named constants make the divergence a documented decision (a book is a
#: cached batch job: quality beats latency) and pin book quality against any
#: upstream config-default drift.
LONGFORM_NUM_STEP = 32
LONGFORM_GUIDANCE_SCALE = 2.0


def _seed_segment_rng(base_seed, text: str, nonce: int = 0) -> int | None:
    """Apply a profile's pinned seed to this synth call (#1139).

    ``_resolve_voice`` has always fetched the profile ``seed`` — but only the
    cache signature ever used it; generation itself ran unseeded, so a locked
    take's pinned seed silently did nothing here while /generate honored it.
    No pinned seed → no-op (fresh-render variety unchanged).

    Concurrency contract: this seeds the process-global torch RNG, exactly
    like /generate's #526 seeding (generation.py's ``torch.manual_seed`` in
    ``_run_inference``/``_run_backend_inference``, same GPU pool). Both are
    strictly deterministic wherever the pool has one worker — the default on
    MPS/CPU and small-VRAM CUDA (model_manager._pick_gpu_workers) — and
    best-effort when a >1-worker CUDA pool runs another seeded job in the
    same window. Making that window race-free requires threading a per-call
    torch.Generator through the model's samplers app-wide; if that lands, it
    must cover /generate and here together, not one path.
    """
    if base_seed is None:
        return None
    import torch

    from services.audiobook import segment_seed
    seed = segment_seed(base_seed, text, nonce)
    torch.manual_seed(seed)
    return seed


def _base_seed(opts: ExpressiveOptions, voice: dict):
    """The seed that drives this render's determinism: an explicit book-level
    ``seed`` override wins, else the selected profile's pinned seed, else None
    (fresh-render variety, unchanged)."""
    return opts.seed if opts.seed is not None else voice.get("seed")


def _make_occ_counter(opts: ExpressiveOptions):
    """Per-closure occurrence counter for the cache opt-out (#1208).

    When ``vary_repeats`` is on, every synth call gets a monotonically rising
    nonce so a pinned-seed line that repeats is seeded distinctly per take (the
    segment cache is defeated per-occurrence in parallel). Off → always 0, so
    the seed derivation is byte-identical to pre-#1208."""
    state = {"n": 0}

    def next_nonce() -> int:
        if not opts.vary_repeats:
            return 0
        n = state["n"]
        state["n"] = n + 1
        return n

    return next_nonce


def _omnivoice_sampling_kwargs(opts: ExpressiveOptions) -> dict:
    """VoiceStudio-model generate kwargs for the sampling knobs. UNSET reproduces
    today exactly: num_step 32, guidance 2.0, and NO temperature/postprocess
    kwargs (the model keeps its own defaults). Emotion is never forwarded —
    the VoiceStudio config rejects unknown kwargs."""
    from services.performance_profiles import tts_defaults

    defaults = tts_defaults()
    kw = {
        "num_step": opts.num_step if opts.num_step is not None else defaults.get("num_step", LONGFORM_NUM_STEP),
        "guidance_scale": (
            opts.guidance_scale if opts.guidance_scale is not None else LONGFORM_GUIDANCE_SCALE
        ),
    }
    if opts.position_temperature is not None:
        kw["position_temperature"] = opts.position_temperature
    if opts.class_temperature is not None:
        kw["class_temperature"] = opts.class_temperature
    if opts.postprocess_output is not None:
        kw["postprocess_output"] = opts.postprocess_output
    elif "postprocess_output" in defaults:
        kw["postprocess_output"] = defaults["postprocess_output"]
    return kw


def _generic_extra_kwargs(opts: ExpressiveOptions) -> dict:
    """Extra generate kwargs for a non-VoiceStudio engine. UNSET → empty dict →
    byte-identical to the pre-#1208 generic call. Only present knobs are added,
    and every shipped backend's ``generate(self, text, **kw)`` ignores the ones
    it doesn't understand (never TypeError) — the engine-options contract. The
    emotion trio reaches IndexTTS2's arbitration; other engines drop it."""
    kw: dict = {}
    if opts.num_step is not None:
        kw["num_step"] = opts.num_step
    if opts.guidance_scale is not None:
        kw["guidance_scale"] = opts.guidance_scale
    if opts.position_temperature is not None:
        kw["position_temperature"] = opts.position_temperature
    if opts.class_temperature is not None:
        kw["class_temperature"] = opts.class_temperature
    if opts.postprocess_output is not None:
        kw["postprocess_output"] = opts.postprocess_output
    if opts.emo_vector:
        kw["emo_vector"] = list(opts.emo_vector)
    if opts.emo_text:
        kw["emo_text"] = opts.emo_text
        kw["use_emo_text"] = True
    if opts.emo_alpha is not None:
        kw["emo_alpha"] = opts.emo_alpha
    return kw


def _emotion_key(span) -> tuple:
    """``({"emotion": ...},)`` for a span with an ``[emotion:]``, else ``()`` —
    a cache-key element present only when set, so untagged books keep their keys."""
    emotion = getattr(span, "emotion", None)
    return ({"emotion": emotion},) if emotion else ()


def _span_key_extras(span, lexicon=None) -> tuple:
    """Chapter-key elements after speed: ``join``, emotion, then markers for an
    inline ``[[…]]`` override and a lexicon key cut out of a longer word, each
    only when set."""
    from services.pronunciation import has_inline_override, lexicon_cut_word

    join = getattr(span, "join", None)
    # Chapters with an inline override were rendered with the brackets (and
    # a dictionary rewriting inside them) before #3561: re-key only those.
    inline = ({"inline_overrides": 1},) if has_inline_override(span.text) else ()
    # Likewise chapters whose lexicon respelled part of a word with vowel signs.
    marks = ({"word_marks": 1},) if lexicon_cut_word(span.text, lexicon) else ()
    return ((join,) if join else ()) + _emotion_key(span) + inline + marks


def _ensure_active_engine_licence() -> None:
    """403 before the stream opens, rather than one failed row per chapter."""
    from services.tts_backend import ensure_active_engine_licence

    ensure_active_engine_licence()


def _engine_voice_identity(engine_id: str) -> str | None:
    from services.tts_backend import get_backend_class

    try:
        identity = getattr(get_backend_class(engine_id), "cache_identity", None)
    except ValueError:
        return None
    return identity() if callable(identity) else None


def _build_synth(
    default_voice: str | None,
    language: str | None = None,
    opts: ExpressiveOptions | None = None,
    voice_map: dict | None = None,
    lease: "voice_leases.VoiceFileLease | None" = None,
) -> dict:
    """Describe how to synthesize for the active TTS engine.

    Returns a dict with ``mode``, ``resolve`` (voice-id → resolved refs, cached
    per id) and ``engine_id``. For VoiceStudio it also carries the async
    ``get_model``; other engines carry a ready ``synth`` + ``sample_rate``.
    :func:`_prepare_synth` turns this into a uniform ``(synth, sr, resolve,
    engine_id)`` once the (async) model is in hand.

    ``language`` (already resolved by :func:`_resolve_default_language`) is
    threaded into every chunk's ``generate`` so a non-English clone stays in its
    language instead of re-autodetecting per chunk (#505 B2). ``None`` keeps the
    engine's autodetect behavior unchanged.

    ``opts`` (#1208) carries the expressive/quality knobs + cache opt-out. A
    default instance reproduces today's exact synth call and caching.

    ``lease`` (#2535) holds every resolved reference file for the render, so
    the retired-voice sweep never removes a take this job still reads.
    """
    from services.tts_backend import OmniVoiceBackend, active_backend_id, get_backend_class

    opts = opts or ExpressiveOptions()
    cache: dict = {}
    token_cache: dict = {}

    def resolve(voice_id):
        # Translate the span token ([voice:NAME] / exact id / None) to a profile
        # id first (#1217) — the cast fix lives here, not in the parser, so the
        # parser stays a pure text→plan and exact ids keep working. Cache the
        # translation so a book of hundreds of same-name spans does one DB check.
        if voice_id not in token_cache:
            token_cache[voice_id] = _map_span_voice(voice_id, default_voice, voice_map)
        key = token_cache[voice_id]
        if key and engine_id == "caramel-2":
            raise ValueError("Caramel-2 cannot narrate a saved voice profile.")
        if key not in cache:
            cache[key] = _resolve_voice(key)
            voice_leases.hold(lease, cache[key].get("ref_audio"))
        return cache[key]

    from services.tts_backend import ensure_engine_licence, get_engine_instance

    from services.omnivoice_runner import MLX_ENGINE_ID, effective_engine_id

    engine_id = effective_engine_id(active_backend_id())
    cls = get_backend_class(engine_id)
    ensure_engine_licence(cls)
    if cls is OmniVoiceBackend:
        from services.model_manager import get_model
        return {"mode": "omnivoice", "resolve": resolve, "engine_id": engine_id,
                "get_model": get_model, "language": language, "opts": opts}

    # The process-wide engine instance (#3417), the one /generate and the
    # OpenAI route reuse. This used to be a fresh `cls()` per CHAPTER (and per
    # preview): every chapter reloaded the weights from disk — or spawned a new
    # sidecar for a subprocess engine — and left the previous copy resident,
    # so a long book on unified memory (Apple Silicon) piled up model copies
    # and ground into swap with the GPU pegged.
    backend = get_engine_instance(cls)
    # An installed-set default voice (a Sherpa-ONNX folder) is read once: the
    # cache keys and every call use it, even if a model is installed mid-render.
    resolve.engine_voice = _engine_voice_identity(engine_id)
    # OmniVoice MLX uses the identity only to retire old renders; it names no voice.
    pinned = ({"voice": resolve.engine_voice}
              if resolve.engine_voice and engine_id != MLX_ENGINE_ID else {})
    native_proxy = bool(getattr(cls, "supports_native_omnivoice_controls", False))
    extra = (_omnivoice_sampling_kwargs(opts) if native_proxy
             else _generic_extra_kwargs(opts))
    # The MLX runner stands in for PyTorch OmniVoice: keep its longform step
    # and guidance defaults (the engine's own default is 16 steps) and its
    # seed, without the native-only sampling controls.
    mlx_runner = engine_id == MLX_ENGINE_ID
    if mlx_runner:
        longform = _omnivoice_sampling_kwargs(opts)
        extra.setdefault("num_step", longform["num_step"])
        extra.setdefault("guidance_scale", longform["guidance_scale"])
    next_nonce = _make_occ_counter(opts)

    def synth(text, voice_id, speed=None, emotion=None, *, retake=False):
        v = resolve(voice_id)
        seed = _seed_segment_rng(_base_seed(opts, v), text, -1 if retake else next_nonce())
        call_extra = dict(extra)
        if (native_proxy or mlx_runner) and seed is not None:
            call_extra["seed"] = seed
        instruct = apply_span_emotion(cls, call_extra, v["instruct"], emotion, opts.emo_alpha)
        return backend.generate(
            text, language=language, ref_audio=v["ref_audio"],
            ref_text=v["ref_text"], instruct=instruct, duration=None,
            speed=float(speed) if speed else 1.0, **pinned, **call_extra,
        )
    return {"mode": "generic", "resolve": resolve, "engine_id": engine_id,
            "synth": synth, "sample_rate": backend.sample_rate}


async def _prepare_synth(
    default_voice: str | None,
    language: str | None = None,
    opts: ExpressiveOptions | None = None,
    voice_map: dict | None = None,
    lease: "voice_leases.VoiceFileLease | None" = None,
):
    """Resolve :func:`_build_synth` into ``(synth, sample_rate, resolve,
    engine_id)`` — awaiting the VoiceStudio model load when needed. Shared by the
    full job and the per-chapter preview. ``language`` is threaded into every
    chunk so a non-English clone holds its language (#505 B2). ``opts`` (#1208)
    carries the expressive knobs; a default instance reproduces today exactly."""
    opts = opts or ExpressiveOptions()
    info = _build_synth(default_voice, language=language, opts=opts, voice_map=voice_map,
                        lease=lease)
    resolve, engine_id = info["resolve"], info["engine_id"]
    if info["mode"] == "omnivoice":
        lang = info["language"]
        model = await info["get_model"]()
        sr = getattr(model, "sampling_rate", 24000)

        from services.tts_backend import generate_with_cached_ref

        sampling = _omnivoice_sampling_kwargs(opts)
        next_nonce = _make_occ_counter(opts)

        def synth(text, voice_id, speed=None, emotion=None, *, retake=False):
            # OmniVoice takes no emotion (expression_caps "none"): a span's
            # [emotion:] is already stripped from the text and is ignored here.
            v = resolve(voice_id)
            _seed_segment_rng(_base_seed(opts, v), text, -1 if retake else next_nonce())
            # A book is the worst case for the re-encode this avoids: hundreds of
            # segments, one voice. The reference is encoded on the first segment
            # and reused for every one after it.
            return generate_with_cached_ref(
                model, ref_audio=v["ref_audio"], ref_text=v["ref_text"],
                text=text, language=lang, instruct=v["instruct"], duration=None,
                speed=float(speed) if speed else 1.0, **sampling,
            )[0]
        return synth, sr, resolve, engine_id
    return info["synth"], info["sample_rate"], resolve, engine_id


#: Text up to this length stays under the 30 s at which OmniVoice splits it.
_ONE_PIECE_CHARS = 60


def _chapter_cache_inputs(chapter, sr, engine_id, resolve, cache_dir, lexicon=None,
                          language=None, opts=None, voice_map=None, cache_lease=None,
                          pause_fill=None):
    """Derive and reserve the same inputs for planning and chapter rendering."""
    import json

    from services.audiobook import ExpressiveOptions, Span, voice_map_signature
    from services.longform_render import (
        SegmentCache,
        chapter_cache_key,
        chapter_content_id,
        remember_voices_root,
    )
    from core.config import VOICES_DIR
    from services.pronunciation import lexicon_signature
    from services.text_normalization import normalize_for_tts
    from services.watermark import will_mark

    opts = opts or ExpressiveOptions()

    spans = [Span(voice_id=s.voice_id, text=normalize_for_tts(s.text, language),
                  pause_ms_after=s.pause_ms_after, speed=getattr(s, "speed", None),
                  join=getattr(s, "join", None), emotion=getattr(s, "emotion", None))
             for s in chapter.spans]
    # `join` and `emotion` join the key tuple only when set, so plain scripts
    # keep old keys.
    def respeed(span) -> bool:
        # Long text without a reference clip had its speed applied twice after
        # the first piece (#5128): only those renders are retired. OmniVoice
        # MLX retires all of its own through its engine identity.
        return (engine_id == "omnivoice" and (getattr(span, "speed", None) or 1.0) != 1.0
                and len(span.text or "") > _ONE_PIECE_CHARS
                and not resolve(span.voice_id).get("ref_audio"))

    spans_tuples = [(s.voice_id, s.text, s.pause_ms_after, getattr(s, "speed", None))
                    + _span_key_extras(s, lexicon)
                    + (({"speed_once": 1},) if respeed(s) else ())
                    for s in spans]
    # A voice's signature names its reference audio by its path INSIDE the
    # data dir, not the absolute path (#2279): the same profile must key the
    # same cache after the data dir is moved, remounted or spelled differently
    # (Settings → storage relocation, a symlink, an env override). Caches keyed
    # by the absolute path — every one written before this — are still found
    # through the legacy signatures below — one per voices root this cache has
    # been rendered under, so a move right after upgrading still finds them —
    # and moved to the portable key.
    old_roots = remember_voices_root(cache_dir, VOICES_DIR)
    voice_sigs: dict = {}
    legacy_voice_sigs: list[dict] = [{} for _ in range(1 + len(old_roots))]
    resolved: dict = {}
    for s in spans:
        k = s.voice_id or ""
        if k not in voice_sigs:
            v = resolved[k] = resolve(s.voice_id)
            tail = f"{v.get('ref_text')}|{v.get('instruct')}|{v.get('seed')}"
            voice_sigs[k] = f"{_portable_ref_audio(v.get('ref_audio'))}|{tail}"
            for sigs, ref in zip(legacy_voice_sigs,
                                 _legacy_ref_audios(v.get("ref_audio"), old_roots)):
                sigs[k] = f"{ref}|{tail}"
    sig: dict = {}
    lex_sig = ""
    if lexicon:
        # Fold the lexicon into the cache key so editing pronunciations
        # invalidates cached chapters (reserved key can't collide with a voice id).
        # Order-aware where entry order changes the output (#2728).
        lex_sig = lexicon_signature(lexicon)
        sig["\x00lexicon"] = lex_sig
    # Fold the #1208 expressive signature into BOTH cache layers so changing any
    # new knob (sampling, emotion, seed, cache opt-out) re-renders instead of
    # replaying stale audio (the CRITICAL TRAP). Empty for a default render, so
    # the derivation stays byte-identical to pre-#1208 and released caches hit.
    expr_sig = opts.cache_signature()
    if expr_sig:
        sig["\x00expressive"] = expr_sig
    # Fold the #1217 voice map into BOTH cache layers, exactly like the
    # expressive signature: remapping a [voice:NAME] must re-render, while an
    # empty/absent map keeps the key byte-identical to pre-#1217 (existing books
    # never re-render). The resolved voice_sigs above already reflect a mapping
    # when synthesis actually resolves it, but folding the raw map in makes the
    # invalidation robust even where resolution is short-circuited/stubbed.
    vmap_sig = voice_map_signature(voice_map)
    if vmap_sig:
        sig["\x00voicemap"] = vmap_sig
    seg_extra_sig = f"{lex_sig}\x00{expr_sig}" if expr_sig else lex_sig
    if vmap_sig:
        seg_extra_sig = f"{seg_extra_sig}\x00{vmap_sig}"
    # The resolved synthesis language reaches every engine call, and
    # normalization can leave two languages' text identical, so it must key
    # BOTH layers or a French render replays the English audio (#2524). Genuine
    # autodetect (None) adds nothing: its keys stay byte-identical.
    if language:
        sig["\x00language"] = language
        seg_extra_sig = f"{seg_extra_sig}\x00language={language}"
    # An engine whose default voice depends on what is installed (a folder of
    # Sherpa-ONNX models) names it, so another voice never replays this audio.
    # None for every other setup: released cache keys stay byte-identical.
    engine_voice = getattr(resolve, "engine_voice", None)
    if engine_voice:
        sig["\x00enginevoice"] = engine_voice
        seg_extra_sig = f"{seg_extra_sig}\x00enginevoice={engine_voice}"
    # Room tone in the gaps (#3611) changes the chapter's audio. A spoken
    # segment only changes when its own paragraphs are joined with a gap, so
    # only those segments are re-keyed. The default (digital silence) adds
    # nothing to either layer, so existing caches keep hitting. The mode is
    # resolved once here and the render passes the same value to every join.
    from services.audio_dsp import pause_fill_mode

    if pause_fill is None:
        pause_fill = pause_fill_mode()
    gap_sig, gap_spans = "", None
    if pause_fill != "silence":
        sig["\x00pausefill"] = pause_fill
        paragraph_ms = int((opts or ExpressiveOptions()).join_kwargs().get("paragraph_gap_ms") or 0)
        if paragraph_ms > 0:
            from services.chunked_tts import split_paragraphs
            from services.pronunciation import apply_lexicon_and_overrides

            def gap_spans(span) -> bool:
                # Same text synthesize_chapter splits: after the lexicon,
                # which can insert a paragraph break.
                text = apply_lexicon_and_overrides(span.text, lexicon) if span.text else ""
                return len(split_paragraphs(text)) > 1

            gap_sig = f"pausefill={pause_fill}"
    marking = will_mark()
    if marking:
        # Provenance-marked chapters cache under their own key (#1169): a
        # chapter WAV rendered while watermarking was off/unavailable —
        # including every cache entry written before marking existed — must
        # never satisfy a request made while it's on. Deliberately one-time
        # invalidates pre-#1169 chapter caches (the SEGMENT cache underneath
        # is untouched, so re-rendering is assembly + one embed, not re-TTS);
        # with marking off the key is byte-identical to the released
        # derivation, so those caches keep hitting.
        sig["\x00watermark"] = "1"
    key = chapter_cache_key(spans_tuples, sample_rate=sr, engine_id=engine_id,
                            voice_sig={**voice_sigs, **sig})
    wav_path = os.path.join(cache_dir, f"{key}.wav")
    legacy_paths = [
        os.path.join(cache_dir, chapter_cache_key(
            spans_tuples, sample_rate=sr, engine_id=engine_id,
            voice_sig={**legacy, **sig}) + ".wav")
        for legacy in legacy_voice_sigs
    ]

    # What a miss is explained against (#2279): every input the key folds in,
    # by name, so the log says WHICH one changed instead of only "cached:
    # false". Keyed by the chapter's raw script, which no render input moves.
    content_id = chapter_content_id(
        [(s.voice_id, s.text, s.pause_ms_after, getattr(s, "speed", None),
          getattr(s, "join", None)) + _emotion_key(s)
         for s in chapter.spans])
    inputs: dict = {
        "sample rate": sr, "engine": engine_id, "normalized text": spans_tuples,
        "pronunciation lexicon": lex_sig, "expressive settings": expr_sig,
        "voice map": vmap_sig, "watermark": marking,
    }
    if pause_fill != "silence":
        inputs["pause fill"] = pause_fill
    if language:
        inputs["language"] = language
    if engine_voice:
        inputs["engine voice"] = engine_voice
    for k, v in resolved.items():
        label = f"voice {re.sub(r'[^A-Za-z0-9_-]', '', k)[:40] or '(default)'}"
        inputs[f"{label} reference audio"] = _portable_ref_audio(v.get("ref_audio"))
        inputs[f"{label} reference text"] = v.get("ref_text")
        inputs[f"{label} instruct"] = v.get("instruct")
        inputs[f"{label} seed"] = v.get("seed")

    if cache_lease is not None:
        for candidate in (wav_path, *legacy_paths):
            cache_lease.hold(candidate)
    seg_cache = SegmentCache(cache_dir, sample_rate=sr, engine_id=engine_id,
                             voice_sig=voice_sigs, extra_sig=seg_extra_sig,
                             vary_repeats=opts.vary_repeats,
                             legacy_voice_sigs=legacy_voice_sigs, lease=cache_lease,
                             gap_sig=gap_sig, gap_spans=gap_spans, lexicon=lexicon, respeed=respeed)
    seg_cache.reserve(spans)
    return spans, wav_path, legacy_paths, content_id, inputs, seg_cache


def _render_chapter_cached(chapter, synth, sr, engine_id, resolve, cache_dir, lexicon=None,
                           language=None, opts=None, voice_map=None, cache_lease=None,
                           on_progress=None, verification="off",
                           chapter_index=0, selected=None, temporary_path=None,
                           review_context=None):
    """Render one chapter, content-addressed so a re-run reuses it (resume).

    Returns ``(wav_path, duration_s, was_cached, seg_stats)``. Two cache
    layers:

    * Outer — the WAV at ``cache_dir/<key>.wav`` where ``key`` is
      :func:`chapter_cache_key` over the chapter's spans + sample rate +
      engine + each voice's resolved signature (+ the lexicon, so a lexicon
      edit re-renders). A fully-unchanged chapter hits here and never touches
      segment files. With invisible watermarking active the key also carries a
      watermark tag (#1169) — pre-#1169 chapter caches (unmarked audio)
      deliberately miss once and re-render marked; with watermarking off the
      derivation is unchanged and released-version caches keep hitting.
      ``seg_stats`` is ``None``.
    * Inner — on a chapter miss, each spoken span goes through the
      :class:`services.longform_render.SegmentCache` under
      ``cache_dir/segments``: cached segments load from disk, only the
      edited/missing ones synthesize, and each fresh segment persists the
      moment it renders (an interrupted chapter resumes from them).
      ``seg_stats`` is ``{"total": spoken_spans, "cached": reused}``.

    Span text is normalized (``services.text_normalization``) up front — BEFORE
    either cache key and BEFORE ``synthesize_chapter``'s lexicon pass, so the
    per-project dictionary operates on normalized text and toggling / changing
    normalization output naturally invalidates cached chapters and segments.

    ``on_progress`` (#3417) is handed to ``synthesize_chapter`` on a chapter
    miss so the render reports every chunk; a chapter-cache hit reports
    nothing (the caller marks the whole chapter done).

    Runs in the GPU-pool executor.
    """
    import wave

    from services.audio_io import atomic_save_wav
    from services.longform_render import (
        adopt_cached_file, explain_chapter_miss, has_chapter_inputs,
        record_chapter_inputs, wav_is_complete,
    )
    from services.watermark import (
        mark_embedded, mark_owed_file, mark_synthetic, remember_unmarked, will_mark,
    )

    opts = opts or ExpressiveOptions()
    from services.audio_dsp import pause_fill_mode

    # One read per chapter render (#3611): the cache keys and every join use it.
    pause_fill = pause_fill_mode()
    spans, wav_path, legacy_paths, content_id, inputs, seg_cache = _chapter_cache_inputs(
        chapter, sr, engine_id, resolve, cache_dir, lexicon,
        language, opts, voice_map, cache_lease, pause_fill=pause_fill,
    )
    verifier = None
    if verification in ("check", "retake", "review") or selected is not None:
        from services.narration_check import NarrationCheck, ReviewTakes
        takes = (ReviewTakes(cache_dir, os.path.basename(wav_path), chapter_index, sr, cache_lease)
                 if verification == "review" or selected is not None else None)
        verifier = NarrationCheck(
            sr, retake=verification == "retake", takes=takes, selected=selected,
            reference=lambda voice: resolve(voice).get("ref_audio"),
            previous=review_context.get("previous") if review_context is not None else None,
            learn_without_reference=True,
            # Use the existing resolved-profile signatures that also key the
            # spoken segment cache; include engine and installed default voice.
            voice_signatures={voice: (engine_id, getattr(resolve, "engine_voice", None), signature)
                              for voice, signature in seg_cache.voice_sig.items()},
        )
    for candidate in (() if verifier else dict.fromkeys((wav_path, *legacy_paths))):
        if not os.path.exists(candidate):
            continue
        # A header that promises more audio than the file holds is a write a
        # power-off tore; it opens fine and plays short, so it is a miss.
        if not wav_is_complete(candidate):
            continue
        try:
            with wave.open(candidate, "rb") as w:
                dur = w.getnframes() / float(w.getframerate() or sr)
        except Exception:
            continue  # corrupt cache entry — try the next, else re-render
        if candidate != wav_path:
            candidate = adopt_cached_file(candidate, wav_path)
        # A chapter whose mark failed is marked now, not rendered again.
        mark_owed_file(candidate, cache_dir, context="longform.cached_chapter")
        try:
            os.utime(candidate, None)
        except OSError:
            pass
        if not has_chapter_inputs(cache_dir, content_id):
            record_chapter_inputs(cache_dir, content_id, inputs)
        return candidate, dur, True, None

    changed = explain_chapter_miss(cache_dir, content_id, inputs)
    if changed:
        logger.info("Chapter cache miss for %r: changed since its cached render: %s",
                    str(chapter.title)[:80], ", ".join(changed))
    elif changed == []:
        logger.info("Chapter cache miss for %r: inputs unchanged, but the cached "
                    "audio file is gone (evicted or deleted)", str(chapter.title)[:80])

    audio, dur = synthesize_chapter(spans, synth, sr, lexicon=lexicon,
                                    segment_cache=seg_cache, on_progress=on_progress,
                                    **({"verifier": verifier} if verifier else {}),
                                    # the fill the cache keys were derived from
                                    pause_fill=pause_fill,
                                    **opts.join_kwargs())
    # Invisible provenance mark on the assembled chapter (#1169), tensor stage,
    # before the WAV lands in the cache — this single site covers every
    # longform front door (/audiobook, /longform/render [Stories],
    # /audiobook/preview, /audiobook/resume/{id}): the m4b/mp3 mux only
    # concatenates these WAVs, and AudioSeal survives the lossy encode.
    # Segments in the segment cache stay unmarked by design — they're
    # intermediate assembly inputs, re-marked here on every chapter render.
    # Already runs in the GPU-pool executor; never raises (degrades to
    # unmarked on failure).
    # Joining, marking and writing a long chapter run after its last chunk:
    # report each step so the pool guard does not abandon a finished render.
    _note_chunk_done()
    if verifier and verifier.source is not None:
        verifier.report["source"] = verifier.source.hexdigest()
    if verifier and verifier.selected:
        raise StaleReview("The selected line no longer exists")
    unmarked = audio
    audio = trace_call("watermark", mark_synthetic, audio, sr, context="longform.chapter")
    missed = will_mark() and not mark_embedded(unmarked, audio)
    _note_chunk_done()
    # Durable: a power-off right after this chapter must not leave a torn
    # file under its key (#2279).
    if verifier is not None:
        # Never overwrite the ordinary chapter with an alternative take.
        wav_path = temporary_path or os.path.join(cache_dir, f"retake-{uuid.uuid4().hex}.wav")
        if cache_lease is not None:
            cache_lease.hold(wav_path)
    atomic_save_wav(wav_path, audio, sr, durable=True)
    if verifier is None:
        if missed:
            remember_unmarked(wav_path, cache_dir)
        record_chapter_inputs(cache_dir, content_id, inputs)
    if verifier is not None and review_context is not None:
        review_context["previous"] = verifier
    return wav_path, dur, False, {"total": seg_cache.hits + seg_cache.misses,
                                  "cached": seg_cache.hits,
                                  **({"verification": verifier.report} if verifier else {})}


async def _run_chapter(chapter, *, default_voice, language, opts, voice_map,
                       lexicon, cache_dir, lease=None, cache_lease=None,
                       reserve_cache=None, on_progress=None, verification="off",
                       chapter_index=0, selected=None, temporary_path=None,
                       review_context=None):
    """Render one chapter on this machine through the guarded GPU pool.

    ``on_progress`` is called from the GPU thread after every chunk (#3417)."""
    from core.generate_budget import speech_review_budget_s
    from services import gpu_gateway
    from services.model_manager import (
        GpuJobTimeoutError, await_free_engine, generate_timeout_s,
    )
    from services.tts_backend import get_backend_class
    # Resolve and pin every take before rendering starts.  The former routing
    # setup did this even for local jobs; keeping it explicit prevents a
    # concurrent re-lock/sweep from deleting a take before the local resolver
    # first reads it.
    for span in chapter.spans:
        profile_id = _map_span_voice(span.voice_id, default_voice, voice_map)
        voice_leases.hold(lease, _resolve_voice(profile_id).get("ref_audio"))

    synth, sr, resolve, engine_id = await _prepare_synth(
        default_voice, language=language, opts=opts, voice_map=voice_map,
        lease=lease,
    )
    if reserve_cache is not None:
        await asyncio.to_thread(reserve_cache, sr, engine_id, resolve)
    try:
        engine_class = get_backend_class(engine_id)
    except ValueError:
        engine_class = None
    spoken_text = "\n".join(span.text for span in chapter.spans)
    budget = generate_timeout_s(spoken_text, engine=engine_class)
    execution_budget = budget
    if verification != "off" and selected is None:
        execution_budget = speech_review_budget_s(budget, retake=verification in ("retake", "review"))
    if temporary_path is None and (verification != "off" or selected is not None):
        temporary_path = os.path.join(cache_dir, f"retake-{uuid.uuid4().hex}.wav")

    def discard_abandoned():
        if temporary_path:
            with contextlib.suppress(OSError):
                os.unlink(temporary_path)

    # A busy engine (a native stream holds it) must not fail the chapter and let
    # the book assemble without it: wait for it inside the chapter's budget, off
    # the GPU worker. Each retry resumes from the segments already persisted, so
    # past the budget the busy error fails this chapter with its real reason.
    try:
        return await await_free_engine(
            lambda: gpu_gateway.run(
                local=gpu_gateway.LocalCall(
                    fn=lambda: _render_chapter_cached(
                        chapter, synth, sr, engine_id, resolve, cache_dir, lexicon,
                        language, opts, voice_map, cache_lease, on_progress=on_progress,
                        **({"temporary_path": temporary_path} if temporary_path else {}),
                        **({"chapter_index": chapter_index, "selected": selected}
                           if verification == "review" or selected is not None else {}),
                        **({"verification": verification} if verification != "off" else {}),
                        **({"review_context": review_context} if review_context is not None else {}),
                    ),
                    what="Audiobook chapter",
                    on_abandon=discard_abandoned if temporary_path else None,
                    timeout=execution_budget,
                )
            ),
            budget_s=budget, what="Audiobook engine",
        )
    except GpuJobTimeoutError as timeout:
        raise GpuJobTimeoutError(
            f"{timeout} Segments that finished are saved and reused when you "
            "render this book again."
        ) from timeout


class AudiobookPreviewRequest(ExpressiveMixin):
    text: str
    chapter_index: int = 0
    default_voice: str | None = None
    language: str | None = None   # None/"Auto" → profile language, else autodetect
    lexicon: dict | None = None
    # Cast map {[voice:NAME] → profile id} — MUST match the full render's so a
    # preview warms exactly the cache slot the render reuses (#1217).
    voice_map: dict[str, str] | None = None


@router.post("/audiobook/preview")
@consumer_generation
async def audiobook_preview(req: AudiobookPreviewRequest) -> dict:
    """Render a single chapter so the user can audition it before the full run.

    Reuses the same content-addressed cache as the job, so a preview warms the
    cache (the later full render reuses it) and a re-preview is instant.
    """
    from core.config import OUTPUTS_DIR
    _ensure_active_engine_licence()
    plan = parse_audiobook_script(req.text, default_voice=req.default_voice)
    if not plan.chapters:
        raise HTTPException(status_code=400, detail="no chapters parsed from the script")
    n = len(plan.chapters)
    if not (0 <= req.chapter_index < n):
        raise HTTPException(status_code=400, detail=f"chapter_index out of range (0..{n - 1})")

    chapter = plan.chapters[req.chapter_index]
    cache_dir = os.path.join(OUTPUTS_DIR, LONGFORM_CACHE_SUBDIR)  # shared with _render_longform_sse
    os.makedirs(cache_dir, exist_ok=True)
    resolved_lang = _resolve_default_language(req.language, req.default_voice)
    opts = _expressive_opts(req)
    with voice_leases.VoiceFileLease() as lease:
        wav_path, dur, was_cached, _seg_stats = await _run_chapter(
            chapter, default_voice=req.default_voice,
            language=resolved_lang, opts=opts, voice_map=req.voice_map,
            lexicon=req.lexicon, cache_dir=cache_dir, lease=lease,
        )
    return {
        "output": os.path.relpath(wav_path, OUTPUTS_DIR),  # served via /audio
        "duration_s": round(dur, 2),
        "cached": was_cached,
        "title": chapter.title,
    }


async def _render_longform_sse(
    plan,
    *,
    default_voice: str | None,
    language: str | None = None,
    fmt: str = "m4b",
    bitrate: str = "128k",
    loudness: str | None = None,
    cover_path: str | None = None,
    metadata: dict | None = None,
    lexicon: dict | None = None,
    opts: ExpressiveOptions | None = None,
    voice_map: dict | None = None,
    verification: str = "off",
    selected_takes=None,
    review_sources=None,
    job_type: str = "audiobook",
    job_id: str | None = None,
    resume: bool = False,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    on_completed: Callable[[], None] | None = None,
):
    """Shared chapterized-render SSE generator for Audiobook *and* Stories.

    Takes a ready ``plan`` (``.chapters`` → ``.title`` + ``.spans``) — Audiobook
    parses it from a script, Stories compiles it from cast/lines — and renders
    each chapter (content-addressed cache → resume), isolating per-chapter
    failures, then muxes the successful chapters into a tagged file. This is the
    convergence point: one renderer, two front doors.
    """
    from core.config import OUTPUTS_DIR
    from core.failure import build_failure, build_failure_event
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg
    opts = opts or ExpressiveOptions()

    # Resume reuses the original job_id (continuing the same job row + cached
    # chapters); a fresh render generates a new one. The id may arrive from the
    # /resume/{job_id} path param, so strip it to a safe token (no path
    # separators, no CR/LF) before it ever reaches a filesystem path or a log
    # line — CodeQL py/path-injection + py/log-injection. Empty after the strip
    # → a fresh id.
    job_id = re.sub(r"[^A-Za-z0-9_-]", "", job_id or "")[:64] or uuid.uuid4().hex[:16]
    try:
        from core import job_store
        if not resume:
            job_store.create(job_id, type=job_type)
        job_store.mark_running(job_id)
    except Exception:
        job_store = None  # job history is best-effort; never block synthesis

    # Persist a durable resume manifest (plan + params) so an interrupted render
    # can be resumed later even without the original script. Best-effort.
    title = (metadata or {}).get("title") or (plan.chapters[0].title if plan.chapters else "")
    try:
        longform_resume.write_manifest(longform_resume.build_manifest(
            job_id=job_id, job_type=job_type, title=title,
            plan_chapters=[
                {"title": c.title, "spans": [s.to_dict() for s in c.spans]}
                for c in plan.chapters
            ],
            params={
                "default_voice": default_voice, "language": language,
                "fmt": fmt, "bitrate": bitrate,
                "loudness": loudness, "cover_path": cover_path,
                "metadata": metadata, "lexicon": lexicon,
                # #1208: persist the expressive knobs so a resumed render is
                # byte-consistent with the interrupted one (same cache keys).
                "expressive": opts.to_manifest(),
                **({"selected_takes": selected_takes, "review_sources": review_sources} if selected_takes else {}),
                **({"verification": verification} if verification != "off" else {}),
                # #1217: persist the cast map so a resumed render resolves and
                # caches every [voice:NAME] identically to the interrupted one.
                "voice_map": voice_map,
            },
        ))
    except Exception:  # resume durability is an enhancement; never block the render
        logger.debug("[%s] resume manifest write skipped", job_id, exc_info=True)

    def _retire_failed(store, jid: str, reason: str) -> None:
        """A pre-render refusal ends the job; it must not stay `running`."""
        if store is not None:
            try:
                store.retire_if_active(jid, "failed", reason)
            except Exception:
                pass  # best-effort job history

    review_history_complete = True

    def _emit(payload: dict, *, persist: bool = True, completed_chapter: int | None = None) -> str:
        # `progress` events (#3417) are live-only: one per chunk would flood
        # job history, and a reader of it needs only the chapter outcomes.
        nonlocal review_history_complete
        if persist and job_store is not None:
            try:
                job_store.append_event(job_id, json.dumps(payload),
                                       completed_chapter=completed_chapter)
            except Exception:
                if completed_chapter is not None:
                    review_history_complete = False
        return f"data: {json.dumps(payload)}\n\n"

    if not plan.chapters:
        _retire_failed(job_store, job_id, "nothing to render (no chapters)")
        yield _emit({"type": "error", "error": "nothing to render (no chapters)"})
        return
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        _retire_failed(job_store, job_id, "ffmpeg not available; the output needs it")
        yield _emit({"type": "error", "error": "ffmpeg not available; the output needs it"})
        return

    # Confined work dir (job_id is already token-sanitized above; work_dir adds
    # the basename + realpath barrier so CodeQL sees a clean path).
    work = longform_resume.work_dir(job_type, job_id)
    if work is None:
        _retire_failed(job_store, job_id, "invalid job id")
        yield _emit({"type": "error", "error": "invalid job id"})
        return
    os.makedirs(work, exist_ok=True)
    # Chapter WAVs are content-addressed in a shared cache so a re-run (after a
    # failure or interruption) reuses what already rendered — only the
    # missing/changed chapters synthesize again (resume). Shared across both
    # front doors: an identical chapter renders once.
    cache_dir = os.path.join(OUTPUTS_DIR, LONGFORM_CACHE_SUBDIR)
    os.makedirs(cache_dir, exist_ok=True)
    # Every reference take this render resolves stays held until it ends, so a
    # re-lock mid-book never lets the retired-voice sweep delete it (#2535).
    voice_lease = voice_leases.VoiceFileLease()
    verified_paths = []
    review_context = {}
    cache_lease = CacheLease()
    startup_lease = CacheLease()
    try:
        # Exact keys need the engine's sample rate, which can require an async
        # model load. Protect existing inputs before the first yield/await,
        # then narrow to this plan as soon as preparation succeeds.
        startup_lease.hold_existing(cache_dir)
        resolved_lang = _resolve_default_language(language, default_voice)
        reserved_plan = False

        def reserve_cache(sr, engine_id, resolve):
            nonlocal reserved_plan
            if reserved_plan:
                return
            for chapter in plan.chapters:
                try:
                    _chapter_cache_inputs(
                        chapter, sr, engine_id, resolve, cache_dir, lexicon,
                        resolved_lang, opts, voice_map, cache_lease,
                    )
                except Exception:
                    # A bad voice/chapter must still fail in its own chapter
                    # boundary, without preventing the rest of the book.
                    logger.debug("[%s] chapter cache reservation skipped", job_id,
                                 exc_info=True)
            # A concurrent prune may run before a later chapter loads its take.
            for choices in (selected_takes or {}).values():
                for token in choices.values():
                    if re.fullmatch(r"[0-9a-f]{64}", token):
                        cache_lease.hold(os.path.join(cache_dir, token + ".wav"))
            reserved_plan = True
            startup_lease.release()

        total = len(plan.chapters)
        chapter_files: list[str] = []
        chapters_meta: list[tuple[str, int]] = []
        cached_n = 0
        failed: list[int] = []
        # Kept so the terminal "all chapters failed" event can name the cause
        # instead of restating the symptom (#1321).
        last_chapter_exc: Exception | None = None
        interrupted = False
        # Per-chunk progress + rolling ETA (#3417). The GPU thread reports each
        # finished chunk through `progress_q`; the loop below forwards them as
        # live `progress` events while the chapter is still rendering.
        tracker = RenderProgress([chapter_weight(c) for c in plan.chapters])
        loop = asyncio.get_running_loop()
        progress_q: asyncio.Queue = asyncio.Queue()

        def _progress_sink(index: int):
            def on_progress(done, chapter_total, *, audio_s=0.0, cached=False):
                stamp = time.monotonic()
                try:
                    loop.call_soon_threadsafe(progress_q.put_nowait,
                                              (index, done, chapter_total, audio_s, cached, stamp))
                except RuntimeError:  # loop already closed: nobody is listening
                    pass
            return on_progress

        def _drain(first=None) -> bool:
            items = [first] if first is not None else []
            while not progress_q.empty():
                items.append(progress_q.get_nowait())
            for index, done, chapter_total, audio_s, cached, stamp in items:
                tracker.chunk(index, done, chapter_total, audio_s=audio_s,
                              cached=cached, now=stamp)
            return bool(items)

        def _progress_event(index: int) -> str:
            return _emit({"type": "progress", "index": index, "total": total,
                          **tracker.snapshot()}, persist=False)

        yield _emit({"type": "started", "job_id": job_id, "chapters": total})

        for i, chapter in enumerate(plan.chapters):
            # Client-disconnect cancellation (#1216): if the browser aborted the
            # request (the user hit Stop), stop scheduling further chapters
            # instead of rendering the whole book into a stream nobody reads.
            # Checked at the chapter boundary so a stop is clean and the finished
            # chapters — content-addressed in the shared cache — plus the resume
            # manifest are left in place, so a later Create/resume finishes the
            # rest cheaply. (Starlette also cancels this task on disconnect; the
            # explicit poll makes the stop deterministic and lets us emit a clean
            # terminal `stopped` event. This render parks no model on CPU the way
            # the dub transcribe does — #1191 — so there is no restore debt to
            # pay on exit; stopping is simply "schedule no more chapters".)
            if is_disconnected is not None:
                try:
                    gone = await is_disconnected()
                except Exception:
                    gone = False
                if gone:
                    interrupted = True
                    break
            tracker.start_chapter(i)
            # Own the path before a progress yield can suspend the stream.
            # The worker also removes it if it publishes after cancellation.
            if verification != "off" or selected_takes:
                verified_paths.append(os.path.join(cache_dir, f"retake-{uuid.uuid4().hex}.wav"))
            chapter_context = review_context.copy()
            task = asyncio.ensure_future(_run_chapter(
                chapter, default_voice=default_voice, language=resolved_lang,
                **({"temporary_path": verified_paths[-1]} if verified_paths else {}),
                opts=opts, voice_map=voice_map, lexicon=lexicon,
                cache_dir=cache_dir, lease=voice_lease, cache_lease=cache_lease,
                reserve_cache=reserve_cache, on_progress=_progress_sink(i),
                **({"chapter_index": i, "selected": selected_takes.get(i, {}) if selected_takes else None}
                   if verification == "review" or selected_takes else {}),
                **({"verification": verification, "review_context": chapter_context}
                   if verification != "off" else {}),
            ))
            try:
                while not task.done():
                    getter = asyncio.ensure_future(progress_q.get())
                    try:
                        await asyncio.wait({task, getter},
                                           return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        if not getter.done():
                            getter.cancel()
                    first = getter.result() if getter.done() and not getter.cancelled() else None
                    if _drain(first):
                        yield _progress_event(i)
                if _drain():  # reports that landed with the chapter's result
                    yield _progress_event(i)
                wav_path, dur, was_cached, seg_stats = task.result()
                review_context = chapter_context
            except StaleReview as exc:
                longform_resume.clear_manifest(job_type, job_id)
                _retire_failed(job_store, job_id, str(exc))
                yield _emit({"type": "error", "error": str(exc), "reason": str(exc), "review_expired": True})
                return
            except Exception as e:  # isolate a bad chapter — keep going
                logger.warning("[%s] chapter %d (%s) failed to render",
                               job_id, i, chapter.title, exc_info=True)
                failed.append(i)
                # Carry the real reason (#1321). The old event said only
                # "chapter failed to render", so a failed chapter was a red row
                # and nothing else — the cause existed solely in the backend log,
                # which is why the report for this arrived as a bare traceback.
                # build_failure guarantees a non-empty reason even for exceptions
                # whose str() is empty (a generator-based engine that yields
                # nothing raises a bare StopIteration), sanitizes paths/tokens,
                # and adds the docs deeplink + hint. `error` stays populated —
                # build_failure mirrors reason into it — so older frontends and
                # the Stories exporter keep working.
                last_chapter_exc = e
                yield _emit({"type": "chapter_error", "index": i, "total": total,
                             "title": chapter.title,
                             # No env diagnostic per chapter: a book can fail
                             # hundreds of times and it is identical every time.
                             # The terminal error below carries one.
                             **build_failure(e, stage="audiobook_chapter",
                                             include_diagnostic=False)})
                tracker.finish_chapter(i)
                yield _progress_event(i)
                if isinstance(e, TimeoutError) and hasattr(e, "retry_after"):
                    # The engine stayed busy past the chapter's wait budget (a
                    # GpuPoolBusyError). Skipping the chapter would mux a book
                    # with a hole in it: fail the job instead. The manifest and
                    # the chapters already cached stay, so a retry resumes.
                    ev = build_failure_event(e, stage="audiobook_render")
                    ev["reason"] = (f"the speech engine stayed busy; chapter {i + 1} "
                                    f"was not rendered, so no book was assembled — "
                                    f"{ev['reason']}")
                    ev["error"] = ev["reason"]
                    if job_store is not None:
                        try:
                            job_store.mark_failed(job_id, ev["reason"])
                        except Exception:
                            pass  # best-effort job history
                    yield _emit(ev)
                    return
                continue
            finally:
                if not task.done():
                    # The stream was cancelled/closed mid-chapter: stop waiting
                    # on the render (the pool guard abandons it between chunks)
                    # and never leave its outcome unretrieved.
                    task.cancel()
                    task.add_done_callback(
                        lambda t: t.cancelled() or t.exception())
            chapter_files.append(wav_path)
            chapter_ms = round(dur * 1000)
            chapters_meta.append((chapter.title, int(chapter_ms)))
            cached_n += 1 if was_cached else 0
            ev = {"type": "chapter", "index": i, "total": total,
                  "title": chapter.title, "duration_s": round(dur, 2),
                  # One value feeds both the stream and the M4B offset table.
                  "duration_ms": int(chapter_ms), "cached": was_cached}
            if seg_stats is not None:
                # Additive fields (old clients ignore them): segment-level
                # reuse inside a re-rendered chapter.
                ev["segments"] = seg_stats["total"]
                ev["cached_segments"] = seg_stats["cached"]
            review = (seg_stats or {}).get("verification")
            if selected_takes and (
                len(review_sources or []) != total or not review or review.get("source") != review_sources[i]
            ):
                longform_resume.clear_manifest(job_type, job_id)
                reason = "The original performance changed. Review the narration again."
                _retire_failed(job_store, job_id, reason)
                yield _emit({"type": "error", "error": reason, "reason": reason, "review_expired": True})
                return
            if review:
                ev["verification"] = {key: value for key, value in review.items() if key != "examples"}
                # Keep audition controls recoverable without retaining any text.
                if verification == "review":
                    ev["verification"]["examples"] = [
                        {k: e[k] for k in ("take", "span", "start_s", "pitch_hz", "issues") if k in e}
                        for e in review["examples"] if "take" in e
                    ]
            frame = _emit(ev, completed_chapter=i)
            # Never persist manuscript or recognition snippets in job history.
            if review and review["examples"]:
                frame = _emit({**ev, "verification": review}, persist=False)
            yield frame
            tracker.finish_chapter(i)
            yield _progress_event(i)

        if interrupted:
            logger.info("[%s] client disconnected — stopped after %d/%d chapters",
                        job_id, len(chapter_files), total)
            if job_store is not None:
                try:
                    # A client disconnect here is a user-initiated Stop, not a
                    # failure — record it as cancelled so job history reads right
                    # and the resumable state isn't mistaken for a broken render.
                    job_store.mark_cancelled(job_id)
                except Exception:
                    pass  # best-effort job history
            # Deliberately DO NOT clear the resume manifest: the rendered chapters
            # are cached, so Create-again / resume picks up where this left off.
            # Emit a terminal `stopped` event (a fully-disconnected client won't
            # receive it, but a same-origin proxy or a partial read still gets a
            # clean close instead of a dangling stream).
            yield _emit({"type": "stopped", "rendered": len(chapter_files),
                         "total": total, "cached_chapters": cached_n,
                         "failed_chapters": failed})
            return

        if selected_takes and (failed or not selected_takes.keys() <= set(range(total))):
            if not failed:
                longform_resume.clear_manifest(job_type, job_id)
            reason = "Could not apply all retakes. Review the narration again."
            _retire_failed(job_store, job_id, reason)
            yield _emit({"type": "error", "error": reason, "reason": reason})
            return

        if not chapter_files:
            # Every chapter failed, so the render is over — this is the event the
            # UI turns into a toast, and it used to carry only the symptom
            # (#1321). Lead with the summary, then the cause; docs_topic/hint are
            # classified from the raw exception text, so prefixing the reason
            # afterwards cannot mis-route the deeplink.
            if last_chapter_exc is not None:
                ev = build_failure_event(last_chapter_exc, stage="audiobook_render")
                ev["reason"] = f"all {total} chapters failed to render — {ev['reason']}"
                ev["error"] = ev["reason"]
            else:
                ev = {"type": "error", "error": "all chapters failed to render",
                      "reason": "all chapters failed to render"}
            # Terminal failure — record it. This branch used to return without
            # touching job history, so the row stayed `running` forever: the next
            # startup read it as an interrupted job, and the retained manifest
            # offered a render that had already failed every chapter as
            # resumable (Greptile P1 on #1321). The manifest IS kept on purpose —
            # a failure whose cause the user can now see (a missing voice, an
            # engine that can't read the script) is worth retrying once fixed,
            # and the chapter cache is empty here so a retry costs nothing extra.
            if job_store is not None:
                try:
                    job_store.mark_failed(job_id, ev["reason"])
                except Exception:
                    pass  # best-effort job history; never block the stream
            yield _emit(ev)
            return

        yield _emit({"type": "assembling"})
        meta_path = os.path.join(work, "chapters.ffmeta")
        write_lf_text(meta_path, build_ffmetadata(chapters_meta, global_meta=metadata))
        concat_path = os.path.join(work, "concat.txt")
        write_lf_text(concat_path, build_concat_list(chapter_files))
        ext = "mp3" if (fmt or "").lower() == "mp3" else "m4b"
        out_name = f"{job_type}_{job_id}.{ext}"
        out_path = os.path.join(OUTPUTS_DIR, out_name)

        # Two-pass loudness master (#28): for a known preset, measure the
        # concatenated program first, then feed the measured values back into the
        # single mux encode. `measured is None` (skip OR any failure) → the mux
        # falls back to single-pass. Gated identically to the pure builders
        # (.lower(), no strip), so off/None/unknown/whitespace skip cleanly.
        measured = None
        norm = (loudness or "").lower()
        if norm in LOUDNESS_PRESETS:
            yield _emit({"type": "mastering", "preset": norm})
            from services.loudness import measure_loudness
            measured = await measure_loudness(ffmpeg, concat_path, norm, job_id=job_id)

        with trace_stage("mux"):
            cmd = build_render_cmd(
                ffmpeg, concat_path, meta_path, out_path,
                fmt=ext, bitrate=bitrate, cover_path=_safe_cover_path(cover_path),
                loudness=loudness, measured=measured,
            )
            try:
                rc, _, _ = await run_ffmpeg(cmd, job_id=job_id)
                if rc != 0:
                    raise RuntimeError(f"ffmpeg assembly failed (exit code {rc})")
            except BaseException:
                # Also runs on cancellation: failed encodes can leave sizeable
                # files that the output library would mistake for finished work.
                try:
                    os.remove(out_path)
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.warning("[%s] incomplete output cleanup failed", job_id,
                                   exc_info=True)
                raise

        total_s = sum(d for _, d in chapters_meta) / 1000.0
        done = {"type": "done", "output": out_name,
                "chapters": len(chapter_files), "duration_s": round(total_s, 2),
                "cached_chapters": cached_n, "failed_chapters": failed}
        if title:
            done["title"] = str(title)[:200]
        try:
            completed_chapters = [
                chapter for index, chapter in enumerate(plan.chapters)
                if index not in failed
            ]
            done["summary"] = _render_summary(
                completed_chapters,
                default_voice,
                voice_map,
                resolved_lang,
                fmt,
                opts,
            )
        except Exception:  # noqa: BLE001
            logger.warning("[%s] render summary could not be built", job_id, exc_info=True)
        # Loudness verdict only when a preset was requested — off/None paths keep
        # the exact legacy `done` shape (additive, old clients unaffected).
        if norm in LOUDNESS_PRESETS:
            p = LOUDNESS_PRESETS[norm]
            done["loudness"] = {
                "preset": norm, "target_i": p.i, "target_tp": p.tp,
                "two_pass": measured is not None,
                "measured_i": measured.input_i if measured else None,
            }
        # Recovery needs a durable done event before it can give up the checkpoint.
        frame = _emit(done, persist=False)
        recorded = False
        if job_store is not None:
            try:
                seq = job_store.append_event(job_id, json.dumps(done))
                recorded = review_history_complete and (
                    verification != "review" or seq <= job_store._EVENT_CAP_PER_JOB
                )
            except Exception:
                logger.debug("[%s] completion history unavailable", job_id, exc_info=True)
            try:
                job_store.mark_done(job_id)
            except Exception:
                recorded = False
                logger.debug("[%s] completion status unavailable", job_id, exc_info=True)
        if recorded or (verification == "off" and not selected_takes):
            if job_store is not None and not failed:
                try:
                    longform_resume.clear_earlier_attempts(
                        job_type, job_id,
                        lambda other: (job_store.get(other) or {}).get("status") in ("pending", "running"),
                    )
                except Exception:
                    logger.debug("[%s] earlier resume checkpoints kept", job_id, exc_info=True)
            longform_resume.clear_manifest(job_type, job_id)
            if on_completed is not None and not failed:
                try:
                    on_completed()
                except Exception:
                    logger.debug("[%s] previous resume checkpoint cleanup skipped", job_id, exc_info=True)
        yield frame
    except (asyncio.CancelledError, GeneratorExit):
        # The response was cancelled (transport dropped mid-render) or its
        # iterator was closed. Neither is an `Exception`, so the handler below
        # never saw them and the job stayed `running` for history/job consumers
        # (#2536). Retire it as cancelled — a no-op once it is already
        # done/failed — keep the resume manifest, and let the cancel propagate.
        if job_store is not None:
            try:
                job_store.retire_if_active(job_id, "cancelled")
            except Exception:
                pass  # best-effort job history
        raise
    except Exception as e:  # surface, don't 500 the stream
        logger.exception("[%s] longform render failed", job_id)
        if job_store is not None:
            try:
                job_store.mark_failed(job_id, str(e))
            except Exception:
                pass  # best-effort job history
        # Generic message only — don't leak the stack/exception text to the client.
        yield _emit({"type": "error", "error": "render failed (see backend log)"})
    finally:
        voice_lease.release()
        for verified_path in verified_paths:
            with contextlib.suppress(OSError):
                os.unlink(verified_path)
        try:
            prune_cache_dir(cache_dir)
        finally:
            startup_lease.release()
            cache_lease.release()


async def _public_longform_stream(plan, **render_kwargs):
    """Keep generator diagnostics local if setup fails before its own guard."""
    try:
        # aclosing: closing this stream must finalize the renderer now, not
        # whenever the garbage collector gets to it, so its job is retired
        # before the response is considered finished (#2536).
        async with contextlib.aclosing(_render_longform_sse(plan, **render_kwargs)) as events:
            async for event in events:
                yield event
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        from core.public_errors import public_failure

        error = public_failure(
            logger,
            "Longform response stream failed",
            exc,
            response="Render failed; check the backend log for details.",
        )
        yield f"data: {json.dumps({'type': 'error', 'error': error})}\n\n"


def _longform_response(stream) -> StreamingResponse:
    """SSE response for a longform render, kept alive through silent chapters
    so reverse proxies do not cut it (Cloudflare 524, nginx read timeouts)."""
    from core.stream_keepalive import NO_BUFFER_HEADERS, SSE_KEEPALIVE, with_keepalive

    return StreamingResponse(
        with_keepalive(stream, SSE_KEEPALIVE),
        media_type="text/event-stream",
        headers=NO_BUFFER_HEADERS,
    )


@router.post("/audiobook")
@consumer_generation
async def audiobook_synthesize(req: AudiobookRequest, request: Request = None):
    """Synthesize a chapterized audiobook from a script, streaming SSE progress."""
    _ensure_active_engine_licence()
    plan = parse_audiobook_script(req.text, default_voice=req.default_voice)
    # `request` is injected by FastAPI on the HTTP path (the default only applies
    # to a direct in-process call, e.g. a unit test); its disconnect poll is what
    # lets Stop cancel the render mid-book (#1216).
    return _longform_response(
        _public_longform_stream(
            plan, default_voice=req.default_voice, language=req.language,
            fmt=req.format, bitrate=req.bitrate,
            loudness=req.loudness, cover_path=req.cover_path, metadata=req.metadata,
            lexicon=req.lexicon, opts=_expressive_opts(req), voice_map=req.voice_map,
            verification=req.verification, selected_takes=req.selected_takes,
            review_sources=req.review_sources,
            job_type="audiobook",
            is_disconnected=request.is_disconnected if request is not None else None,
        ),
    )


# ── Shared longform render: Stories (and any future front door) post a plan ──

class LongformSpan(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    voice_id: str | None = None
    text: str
    pause_ms_after: int = 0
    speed: float | None = None
    join: Literal["continue", "paragraph"] | None = None
    # Per-span ``[emotion:]`` direction (#3422); the parser caps it at 200.
    emotion: str | None = Field(default=None, max_length=200)


class LongformChapter(BaseModel):
    title: str = ""
    spans: list[LongformSpan] = []


class LongformRenderRequest(ExpressiveMixin):
    verification: Literal["off", "check", "retake", "review"] = "off"
    review_sources: list[TakeId] = Field(default_factory=list, max_length=10000)
    selected_takes: dict[int, ChapterTakes] = Field(default_factory=dict, max_length=10000)
    chapters: list[LongformChapter] = []
    default_voice: str | None = None
    language: str | None = None        # None/"Auto" → profile language, else autodetect (#505)
    bitrate: str = "128k"
    format: str = "m4b"
    loudness: str | None = None
    cover_path: str | None = None
    metadata: dict | None = None
    lexicon: dict | None = None
    # Cast map {[voice:NAME] → profile id} (#1217); absent/empty = today's render.
    voice_map: dict[str, str] | None = None


@router.post("/longform/render")
@consumer_generation
async def longform_render(req: LongformRenderRequest, request: Request = None):
    """Render a pre-built chapter/span plan (the Stories Editor's compiled
    cast+lines) through the shared chapterized renderer — same resume, loudness,
    cover, metadata, and output formats as the Audiobook job."""
    from services.audiobook import AudiobookPlan, Chapter, Span

    _ensure_active_engine_licence()
    if len(req.chapters) > _MAX_CHAPTERS:
        raise HTTPException(status_code=422, detail=f"too many chapters (max {_MAX_CHAPTERS})")

    chapters = []
    for i, c in enumerate(req.chapters):
        # Keep a span if it has text to speak OR a pause to render (pause-only
        # spans carry inter-line silence with empty text).
        spans = [Span(voice_id=s.voice_id, text=(s.text or "").strip(),
                      pause_ms_after=max(0, int(s.pause_ms_after)), speed=s.speed,
                      join=s.join, emotion=(s.emotion or "").strip() or None)
                 for s in c.spans if ((s.text and s.text.strip()) or s.pause_ms_after > 0)]
        if spans:
            chapters.append(Chapter(title=c.title or f"Chapter {i + 1}", spans=spans))
    plan = AudiobookPlan(chapters=chapters)
    return _longform_response(
        _public_longform_stream(
            plan, default_voice=req.default_voice, language=req.language,
            fmt=req.format, bitrate=req.bitrate,
            loudness=req.loudness, cover_path=req.cover_path, metadata=req.metadata,
            lexicon=req.lexicon, opts=_expressive_opts(req), voice_map=req.voice_map,
            verification=req.verification, selected_takes=req.selected_takes,
            review_sources=req.review_sources,
            job_type="story",
            is_disconnected=request.is_disconnected if request is not None else None,
        ),
    )


# ── Durable resume: interrupted longform renders ────────────────────────────


def _chapters_done(job_id: str) -> int:
    """Count chapters that finished rendering — the job's durable record, not
    its capped event tail, so a long book does not stop at 500 (#3562).
    Best-effort (0 if unavailable) — used only to show resume progress."""
    try:
        from core import job_store
        return len(job_store.completed_chapters(job_id))
    except Exception:
        return 0


@router.get("/audiobook/jobs")
def list_resumable_jobs() -> dict:
    """List interrupted longform renders that can be resumed — a work dir that
    still holds a resume manifest (a job left mid-render by a crash/quit). The
    ids come from scanning the filesystem, so the UI can offer one-click resume."""
    from core import job_store

    out = []
    for e in longform_resume.scan_resumable():
        jid = e["job_id"]
        manifest = longform_resume.load_manifest_file(e["manifest_path"])
        if not manifest:
            continue
        job = job_store.get(jid) or {}
        out.append({
            "job_id": jid,
            "type": e["job_type"],
            "status": job.get("status", "interrupted"),
            "title": manifest.get("title", ""),
            "plan_key": longform_resume.manifest_plan_key(manifest),
            "total_chapters": manifest.get("total_chapters", 0),
            "chapters_done": _chapters_done(jid),
            "created_at": job.get("created_at"),
        })
    return {"jobs": out}


@router.post("/audiobook/resume/{job_id}")
@consumer_generation
async def resume_longform(job_id: str, request: Request = None):
    """Resume an interrupted longform render from its persisted manifest. The
    already-rendered chapters are content-addressed in the shared cache, so they
    return instantly — only the unrendered chapters synthesize again. Streams the
    same SSE event shape as the original render, under a fresh job_id."""
    from services.audiobook import AudiobookPlan, Chapter, Span

    # Find the requested job among the trusted filesystem scan (every path there
    # is os.listdir-sourced, never request input) and read its manifest via the
    # scan's own trusted path — the request job_id is used ONLY to *select* an
    # entry, never to build a path. No request-controlled value reaches a file
    # operation (CodeQL py/path-injection-safe).
    entry = next((e for e in longform_resume.scan_resumable()
                  if e["job_id"] == job_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="No resumable job for that id")
    manifest = longform_resume.load_manifest_file(entry["manifest_path"])
    if not manifest:
        raise HTTPException(status_code=404, detail="No resume manifest for that job")

    chapters = [
        Chapter(title=c.get("title", ""),
                spans=[Span(**s) for s in c.get("spans", [])])
        for c in manifest["plan"]
    ]
    plan = AudiobookPlan(chapters=chapters)
    p = manifest.get("params", {})
    # The response generator is lazy and checkpoint sync is best-effort. Keep
    # the original plan until rendering succeeds, even when a new checkpoint
    # was published: that write cannot confirm durability on every filesystem.
    def retire_checkpoint():
        longform_resume.discard_manifest_file(entry["manifest_path"])
    # Resume under a FRESH job id (job_id=None → a server uuid in the renderer).
    # The chapter cache is content-addressed (keyed by chapter content, not the
    # job id), so the already-rendered chapters still hit instantly — only the
    # unrendered ones synthesize. Using a fresh id means the request's job_id
    # never names a work dir / output file (defence-in-depth path-injection).
    return _longform_response(
        _public_longform_stream(
            plan, default_voice=p.get("default_voice"), language=p.get("language"),
            fmt=p.get("fmt", "m4b"), bitrate=p.get("bitrate", "128k"),
            loudness=p.get("loudness"), cover_path=p.get("cover_path"),
            metadata=p.get("metadata"), lexicon=p.get("lexicon"),
            opts=ExpressiveOptions.from_manifest(p.get("expressive")),
            voice_map=p.get("voice_map"),
            verification=p.get("verification", "off"),
            review_sources=p.get("review_sources"),
            selected_takes={int(k): {int(i): v for i, v in lines.items()}
                            for k, lines in p.get("selected_takes", {}).items()},
            job_type=entry["job_type"],
            on_completed=retire_checkpoint,
            is_disconnected=request.is_disconnected if request is not None else None,
        ),
    )
