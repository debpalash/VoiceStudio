import json
import os
import re
import sys
import uuid
import time
import random
import asyncio
import tempfile
import contextlib
import logging
from collections import Counter, OrderedDict
import weakref

from core.client_disconnect import ClientGone, NoResponse, run_while_connected
from core.upload_copy import copy_upload
from core.render_trace import timed as _render_timed
import threading
import traceback
from pathlib import Path
from typing import Annotated, Iterable, Optional, Literal
from fastapi import APIRouter, File, Form, UploadFile, HTTPException, Depends, Request, Query
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

import sqlite3
from api.dependencies import (
    require_admin,
    require_consumer,
    require_consumer_credential,
    require_generated_render_tier,
)
from core.db import db_conn, ensure_schema
from core.config import OUTPUTS_DIR, VOICES_DIR
from core.path_security import contained_join
import functools
from services.model_manager import (
    get_model, run_on_gpu_pool_guarded, GpuJobTimeoutError,
    GpuPoolBusyError, CompiledInferenceAbandoned,
)
from services.generation_audio import save_generation_wav
# Compatibility export used by archetype previews and the gallery renderer.
from services.audio_io import _safe_torchaudio_save
from services.reference_transcript import (
    is_legacy_cut_transcript,
    strip_script_markup,
    take_reference_transcript,
)
from services.binary_preflight import InvalidBinaryError
from services.model_acceptance import ModelLicenceNotAccepted
from services.mlx_batch_broker import BrokerQueueFull, executor_for as _broker_executor_for
from core import event_bus
from core.failure import ReferenceTranscriptRequiredError
from core.render_trace import call as trace_call
from core.logging_utils import log_safe
from core.browser_guard import reject_cross_site_get
from core.scrub import scrub_text

router = APIRouter()
logger = logging.getLogger("omnivoice.generate")

# A URL can be fetched repeatedly (including the MCP readiness probe). Cache
# the encoded bytes by WAV version, and coordinate misses per WAV so a slow
# render cannot block cache hits or unrelated audio.
_OGG_CACHE_LIMIT = 32 * 1024 * 1024
_ogg_cache: OrderedDict[tuple[str, int, int, int], bytes] = OrderedDict()
_ogg_cache_bytes = 0
_ogg_state_lock = threading.Lock()
_ogg_encode_locks = weakref.WeakValueDictionary()


@router.get(
    '/audio/{audio_id}/quality',
    dependencies=[Depends(reject_cross_site_get), Depends(require_consumer_credential)],
)
def generated_audio_quality(audio_id: str):
    """Analyze a generated WAV locally, off the async event loop."""
    from services.audio_quality import analyze_audio

    if not re.fullmatch(r'[0-9a-f]{8}', audio_id):
        raise HTTPException(status_code=404, detail='Audio file not found')
    path = _safe_output_path(f'{audio_id}.wav')
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail='Audio file not found')
    try:
        return analyze_audio(path)
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(status_code=422, detail='Audio analysis unavailable') from None


def _ogg_cache_key(path: str) -> tuple[str, int, int, int]:
    info = os.stat(path)
    return path, info.st_ino, info.st_mtime_ns, info.st_size


def _cached_ogg(key: tuple[str, int, int, int]) -> bytes | None:
    with _ogg_state_lock:
        encoded = _ogg_cache.get(key)
        if encoded is not None:
            _ogg_cache.move_to_end(key)
        return encoded


# Encoded audio routes return bytes, not JSON; say so in the OpenAPI contract.
def _binary_audio(media_type: str) -> dict:
    return {
        "response_class": Response,
        "responses": {
            200: {"content": {media_type: {"schema": {"type": "string", "format": "binary"}}}},
        },
    }


async def _static_output_fallback(request: Request, name: str):
    """Serve ``name`` from OUTPUTS_DIR exactly as the ``/audio`` mount would.

    The encode routes below match every ``/audio/<anything>.mp3|ogg|opus`` and
    so shadow the static mount; names that are not a generated 8-hex id (for
    example ``audiobook_<job>.mp3``) are handed back to the same
    traversal-safe, header-hardened StaticFiles implementation."""
    from core.safe_static import SafeMediaFiles

    scope = dict(request.scope)
    scope["method"] = "HEAD" if request.method == "HEAD" else "GET"
    return await SafeMediaFiles(directory=OUTPUTS_DIR).get_response(name, scope)


@router.get(
    "/audio/{audio_id}.ogg",
    dependencies=[Depends(reject_cross_site_get), Depends(require_generated_render_tier)],
    **_binary_audio("audio/ogg"),
)
@router.get(
    "/audio/{audio_id}.opus",
    dependencies=[Depends(reject_cross_site_get), Depends(require_generated_render_tier)],
    **_binary_audio("audio/ogg"),
)
async def generated_ogg_opus(audio_id: str, request: Request):
    """Serve the same render as /audio/<id>.wav, encoded as Ogg/Opus."""
    if not re.fullmatch(r"[0-9a-f]{8}", audio_id):
        ext = request.url.path.rsplit(".", 1)[-1]
        return await _static_output_fallback(request, f"{audio_id}.{ext}")
    path = _safe_output_path(f"{audio_id}.wav")
    if path is None:
        raise HTTPException(status_code=404, detail="Audio file not found")
    try:
        key = _ogg_cache_key(path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Audio file not found") from None
    encoded = _cached_ogg(key)
    if encoded is not None:
        return Response(encoded, media_type="audio/ogg")

    with _ogg_state_lock:
        encode_lock = _ogg_encode_locks.get(key)
        if encode_lock is None:
            encode_lock = asyncio.Lock()
            _ogg_encode_locks[key] = encode_lock
    async with encode_lock:
        try:
            if _ogg_cache_key(path) != key:
                return await generated_ogg_opus(audio_id, request)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Audio file not found") from None
        encoded = _cached_ogg(key)
        if encoded is None:
            from services.audio_io import encode_ogg_opus
            try:
                encoded = await encode_ogg_opus(path)
            except asyncio.TimeoutError as exc:
                logger.warning("Ogg/Opus encoding timed out")
                raise HTTPException(
                    status_code=503, detail="Ogg/Opus encoding timed out; try again later"
                ) from exc
            except RuntimeError as exc:
                logger.warning("Ogg/Opus encoding failed: %s", log_safe(exc))
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            if len(encoded) <= _OGG_CACHE_LIMIT:
                global _ogg_cache_bytes
                with _ogg_state_lock:
                    while _ogg_cache_bytes + len(encoded) > _OGG_CACHE_LIMIT:
                        _ogg_cache_bytes -= len(_ogg_cache.popitem(last=False)[1])
                    _ogg_cache[key] = encoded
                    _ogg_cache_bytes += len(encoded)
    return Response(encoded, media_type="audio/ogg")



_peaks_cache: "OrderedDict[tuple, dict]" = OrderedDict()
_PEAKS_CACHE_ENTRIES = 16


# Decoding a render is real work (an ffmpeg pass over the whole file), so the
# outline needs the same consumer tier that generates audio, not an open read.
@router.get(
    "/audio-peaks/{name}",
    dependencies=[Depends(reject_cross_site_get), Depends(require_consumer)],
)
async def audio_peaks(name: str, buckets: int = Query(2000, ge=1, le=20000)):
    """Waveform outline of a saved output (``buckets`` peaks, 0-100).

    Lets the Stories timeline draw a long render's waveform without the
    browser downloading and decoding the whole file. Cached per file
    version, so redrawing at another zoom is instant."""
    path = _safe_output_path(name)
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Audio file not found")
    stat = os.stat(path)
    key = (path, stat.st_mtime_ns, stat.st_size, buckets)
    cached = _peaks_cache.get(key)
    if cached is not None:
        _peaks_cache.move_to_end(key)
        return cached
    from services.audio_io import audio_peaks as read_peaks
    try:
        result = await read_peaks(path, buckets)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=503, detail="Reading the waveform timed out; try again later"
        ) from exc
    except RuntimeError as exc:
        logger.warning("Waveform peaks failed: %s", log_safe(exc))
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    _peaks_cache[key] = result
    while len(_peaks_cache) > _PEAKS_CACHE_ENTRIES:
        _peaks_cache.popitem(last=False)
    return result


@router.get(
    "/audio/{audio_id}.mp3",
    dependencies=[Depends(reject_cross_site_get), Depends(require_generated_render_tier)],
    **_binary_audio("audio/mpeg"),
)
async def generated_mp3(audio_id: str, request: Request):
    """Serve the same render as /audio/<id>.wav, encoded as MP3 for export.

    Unlike Ogg/Opus this is a one-shot download, so it is not cached."""
    if not re.fullmatch(r"[0-9a-f]{8}", audio_id):
        return await _static_output_fallback(request, f"{audio_id}.mp3")
    path = _safe_output_path(f"{audio_id}.wav")
    if path is None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Audio file not found")
    from services.audio_io import encode_mp3
    try:
        encoded = await encode_mp3(path)
    except asyncio.TimeoutError as exc:
        logger.warning("MP3 encoding timed out")
        raise HTTPException(
            status_code=503, detail="MP3 encoding timed out; try again later"
        ) from exc
    except RuntimeError as exc:
        logger.warning("MP3 encoding failed: %s", log_safe(exc))
        raise HTTPException(
            status_code=503,
            detail=f"{scrub_text(str(exc))}. Check ffmpeg in Settings → Audio tools, then try again.",
        ) from exc
    return Response(encoded, media_type="audio/mpeg")

# Same containers POST /profiles stores for a clone reference. /generate used
# to write every upload with suffix=".wav"; pydub then passes -f wav to ffmpeg,
# so an MP3/M4A/WebM one-shot clip failed to decode while a saved voice of the
# same file worked.
_REF_UPLOAD_EXTS = frozenset({
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".oga", ".opus", ".aac", ".webm",
})


def _ref_upload_suffix(filename: Optional[str]) -> str:
    """On-disk suffix for a one-shot /generate reference upload."""
    ext = os.path.splitext(filename or "")[1].lower()
    return ext if ext in _REF_UPLOAD_EXTS else ".wav"


class _TempReferenceLease:
    """Release request-owned references once every abandoned reader drains."""

    def __init__(self, path: str | None, *, on_cleanup=None):
        self.path = path
        self._on_cleanup = on_cleanup
        self._lock = threading.Lock()
        self._active = 0
        self._request_done = False
        self._deleted = False

    def acquire(self):
        with self._lock:
            if self._request_done:
                raise RuntimeError("reference lease acquired after request cleanup")
            self._active += 1
        once_lock = threading.Lock()
        released = False

        def release() -> None:
            nonlocal released
            with once_lock:
                if released:
                    return
                released = True
            self._release()

        return release

    def _release(self) -> None:
        delete = False
        with self._lock:
            self._active -= 1
            if self._active < 0:
                raise RuntimeError("reference lease released too many times")
            if self._request_done and self._active == 0 and not self._deleted:
                self._deleted = True
                delete = True
        if delete:
            self._cleanup()

    def finish_request(self) -> None:
        delete = False
        with self._lock:
            self._request_done = True
            if self._active == 0 and not self._deleted:
                self._deleted = True
                delete = True
        if delete:
            self._cleanup()


    def _cleanup(self):
        if self.path:
            with contextlib.suppress(OSError):
                os.remove(self.path)
        if self._on_cleanup:
            self._on_cleanup()


async def _run_with_reference_lease(lease, factory):
    """Hold an ad-hoc reference through one local GPU-pool dispatch."""
    if lease is None:
        return await factory(None)
    release = lease.acquire()
    abandoned = False
    try:
        return await factory(release)
    except GpuPoolBusyError:
        # Busy means no job started; release now. The callback may already have
        # done so, and the lease token is deliberately idempotent.
        release()
        abandoned = True
        raise
    except (asyncio.CancelledError, GpuJobTimeoutError):
        # The guard owns release now: immediately for a queued cancellation,
        # or from the worker finalizer after an in-flight job drains.
        abandoned = True
        raise
    finally:
        if not abandoned:
            release()


_DESIGN_DESCRIPTION_MAX = 2000  # mirrors maxLength of the description box in the UI
_DESIGN_DETAIL_MAX = 64
_DESIGN_RAW_MAX = 4 * _DESIGN_DESCRIPTION_MAX  # JSON overhead allowance for the whole field


def _design_picks_ok(picks: object) -> bool:
    """True when ``picks`` maps known detail categories to short strings."""
    from core.describe_voice import CATEGORY_ORDER

    if not isinstance(picks, dict):
        return False
    return all(
        key in CATEGORY_ORDER and isinstance(val, str) and len(val) <= _DESIGN_DETAIL_MAX
        for key, val in picks.items()
    )


def _design_recipe_json(raw: Optional[str]) -> Optional[str]:
    """Turn the untrusted ``design_recipe`` form value into the text kept in history.

    Only the description and the picks are taken from the client, after strict
    checks. The ``mapped`` section is always recomputed here with the mapper
    behind ``POST /design/describe``, and the result is serialised afresh, so
    nothing but validated values is stored. Any problem yields None; this
    function does not raise, because a bad recipe must never fail a take.
    """
    if not raw or len(raw) > _DESIGN_RAW_MAX:
        return None
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            return None
        description, picks = doc.get("description"), doc.get("picks")
        if not isinstance(description, str) or len(description) > _DESIGN_DESCRIPTION_MAX:
            return None
        if not _design_picks_ok(picks):
            return None
        from core.describe_voice import parse_description

        record = {
            "description": description,
            "picks": dict(picks),
            "mapped": parse_description(description)["attrs"],
        }
        return json.dumps(record, ensure_ascii=False)
    except Exception:  # noqa: BLE001 - metadata only; never block the take
        return None


def _profile_instruct(row, engine_id=None):
    """Engine-appropriate stored instruction (legacy tags or native recipe).

    Legacy records retain the OmniVoice sanitizer. Only profiles that
    explicitly saved a validated recipe may supply free-form descriptions.
    """
    from services.voice_design_profiles import profile_instruct
    return profile_instruct(row, engine_id)


def _design_instruct_key(value):
    """Order-, case- and spacing-insensitive identity of an instruct.

    Clients rebuild a design voice's tags in their own order (the sanitizer
    sorts by category), so string equality would call an unchanged voice
    edited.
    """
    return frozenset(
        item.strip().casefold()
        for item in re.split(r"[,\uff0c]", str(value or ""))  # ASCII or full-width comma
        if item.strip()
    )


def _design_request_diverges(row, *, instruct=None, seed=None, engine_id=None):
    """True when a request edits a design profile instead of re-rendering it.

    A design profile's rendered sample *is* the voice it was saved with. A
    request that sends a different instruct or seed asks for a different
    voice; cloning the old sample would drown the new attributes, which is
    how "Male" kept coming back female once a design was saved. An omitted
    instruct or seed means "the profile's", so it never diverges; an explicit
    seed on a profile saved without one asks for a specific voice the saved
    sample was never rendered with, so it does.
    """
    if instruct and str(instruct).strip():
        requested = _design_instruct_key(instruct)
        stored = {
            _design_instruct_key(row["instruct"]),
            _design_instruct_key(_profile_instruct(row)),
            _design_instruct_key(_profile_instruct(row, engine_id)),
        }
        if requested not in stored:
            return True
    if seed is None:
        return False
    return row["seed"] is None or int(seed) != int(row["seed"])


def _voice_missing() -> HTTPException:
    """A named voice that is gone is refused, never replaced by another voice."""
    return HTTPException(status_code=422, detail={
        "code": "voice_missing",
        "message": "The saved voice was deleted. Choose another voice, then generate again.",
    })


def _conditioning_refusal(backend_cls, *, profile_id=None, has_ref_audio=False,
                          instruct=None, seed=None, design_recipe=None):
    """Why this request can't run on ``backend_cls``, else None.

    Two conditioning mismatches would otherwise fail deep inside the engine
    or, worse, render the wrong voice without a word:

    * designing on an engine that declares it can't
      (``supports_voice_design = False``): a request with no reference clip
      that describes a voice (an instruct or a Voice Design recipe) or names
      a design profile without a saved sample;
    * a reference clip on an engine that declares it can't clone
      (``supports_cloning = False``): an uploaded clip, or a profile whose
      conditioning resolves to its saved sample. Such engines ignore
      ``ref_audio``, so re-rendering a saved voice there would silently use
      a preset voice instead.

    An engine that can't clone is never told to: the message points at its
    preset voices instead.

    Plain preset-voice TTS (no reference, no description) stays allowed, and
    a model-dependent ``supports_cloning`` property is judged by the loaded
    model later, not here. Refusing before any model load turns both into an
    actionable 422.
    """
    from services.tts_backend import preset_voices_of, voice_design_support

    described = bool(instruct and str(instruct).strip())
    recipe = bool(design_recipe and str(design_recipe).strip())
    designing = described or recipe
    design_profile = False
    # /generate ignores an upload when a profile is named.
    reference = has_ref_audio and not profile_id
    if profile_id:
        with db_conn() as conn:
            row = conn.execute(
                "SELECT * FROM voice_profiles WHERE id=?", (profile_id,)
            ).fetchone()
        if row is not None:
            cond = _resolve_profile_conditioning(
                row, instruct=instruct, seed=seed,
                engine_id=getattr(backend_cls, "id", None),
            )
            reference = bool(cond["ref_audio_path"])
            design_profile = cond["kind"] == "design"
            designing = designing or design_profile
    name = getattr(backend_cls, "display_name", None) or getattr(backend_cls, "id", "This engine")
    # What a preset-voice engine can do instead, on the same engine (#4907).
    pick_preset = (
        "Pick one of its voices in the preset voice picker"
        if preset_voices_of(backend_cls) else None
    )
    if reference:
        if getattr(backend_cls, "supports_cloning", True) is False:
            other = "an engine that supports voice cloning (for example OmniVoice)"
            if pick_preset:
                return (
                    f"{name} can't use reference audio: it speaks only with its "
                    f"built-in preset voices. {pick_preset}, or choose {other}."
                )
            return f"{name} can't use reference audio. Choose {other}."
        # Model-dependent engines (MLX-Audio) expose ``supports_cloning`` as
        # a property: judge the model the request would load, before any
        # synthesis, so a saved profile is never silently dropped for a
        # preset voice (#4344). The constructor only resolves preferences.
        if (
            getattr(backend_cls, "cloning_model_keys", ())
            and not isinstance(getattr(backend_cls, "supports_cloning", True), bool)
        ):
            try:
                probe = backend_cls()
                capable = bool(probe.supports_cloning)
            except Exception:  # noqa: BLE001 - an unreadable probe never blocks synthesis
                return None
            if not capable:
                from services.tts_backend import cloning_unavailable_detail

                return cloning_unavailable_detail(
                    getattr(backend_cls, "id", name), probe, "rendering this saved voice"
                )
        return None
    if not designing or voice_design_support(backend_cls) is not False:
        return None
    # A written direction to one of the engine's own preset voices is
    # delivery, not design (Qwen3-TTS CustomVoice, #4695): nothing is asked
    # to invent a timbre, so it runs.
    if (
        described and not recipe and not design_profile
        and preset_voices_of(backend_cls)
    ):
        if getattr(backend_cls, "instruct_directs_delivery", False) is True:
            return None
        if getattr(backend_cls, "id", None) == "qwen3-tts":
            return "This CustomVoice checkpoint cannot apply a delivery direction. Clear the direction or use the 1.7B checkpoint."
    if getattr(backend_cls, "supports_cloning", True) is False:
        design = "choose an engine that supports Voice Design (for example OmniVoice)"
        if pick_preset:
            return (
                f"{name} can't design a voice from a description: it speaks only "
                f"with its built-in preset voices. {pick_preset} and clear the "
                f"voice description, or {design}."
            )
        return f"{name} can't design a voice from a description. {design[0].upper()}{design[1:]}."
    return (
        f"{name} can't design a voice from a description: it needs a reference "
        "clip for the timbre. Choose an engine that supports Voice Design "
        "(for example OmniVoice), or clone a voice from a reference clip instead."
    )


def _resolve_profile_conditioning(row, *, ref_text=None, instruct=None,
                                  seed=None, language=None, engine_id=None):
    """Resolve a ``voice_profiles`` row into generation conditioning.

    Extracted verbatim from /generate's inline profile-resolution block so
    other synthesis routes (POST /convert) share the exact same semantics —
    lock wins, ``kind`` is authoritative (0005), legacy pre-0004 rows fall
    back to the is_locked/instruct inference, and #533's language fill.

    Request-supplied values (``ref_text``/``instruct``/``seed``/``language``)
    always win over the stored row; only gaps are filled. Returns a dict with
    ``ref_audio_path`` / ``ref_text`` / ``instruct`` / ``seed`` / ``language``
    / ``kind`` plus ``persist_ref_text`` — True when the caller should cache
    an auto-transcribed reference transcript back onto the row (#1032).
    """
    out = {
        "ref_audio_path": None, "ref_text": ref_text, "instruct": instruct,
        "seed": seed, "language": language, "kind": None,
        "persist_ref_text": False,
        # True only when `language` was taken from the profile row, not the request.
        "language_from_profile": False,
        # True when the request edits a design profile rather than
        # re-rendering it: its saved sample no longer describes the voice.
        "diverged": False,
    }
    # `kind` is authoritative (0005): 'design' profiles condition on their
    # deterministic rendered sample + instruct; 'clone' on the user's
    # reference. Lock always wins (it pins a specific take). Rows from
    # pre-0004 DBs mid-upgrade may lack the column → fall back to the legacy
    # is_locked/instruct inference.
    try:
        profile_kind = row["kind"] or "clone"
    except (KeyError, IndexError):
        profile_kind = "design" if (
            row["instruct"] and not row["is_locked"] and not row["ref_audio_path"]
        ) else "clone"
    out["kind"] = profile_kind
    # A locked design voice is pinned to its take, and the lock keeps the
    # design's own seed (#3265): only a new instruct moves it off the take.
    # Judging the seed too would treat a request repeating the take's seed
    # as an edit and silently skip the locked take.
    locked_take = bool(row["is_locked"] and row["locked_audio_path"])
    if profile_kind == "design" and _design_request_diverges(
        row, instruct=instruct, seed=None if locked_take else seed,
        engine_id=engine_id,
    ):
        # Design from the request's attributes and seed; only the gaps it
        # left (an omitted instruct or seed) come from the profile.
        out["diverged"] = True
        if not out["instruct"]:
            out["instruct"] = _profile_instruct(row, engine_id)
        if out["seed"] is None and row["seed"] is not None:
            out["seed"] = row["seed"]
    elif row["is_locked"] and row["locked_audio_path"]:
        out["ref_audio_path"] = contained_join(VOICES_DIR, row["locked_audio_path"])
        if not out["ref_text"]:
            out["ref_text"] = row["ref_text"]
        if not out["instruct"]:
            out["instruct"] = _profile_instruct(row, engine_id)
        if out["seed"] is None and row["seed"] is not None:
            out["seed"] = row["seed"]
    elif profile_kind == "design":
        # Rendered sample (if present) carries the voice identity; instruct
        # alone is the fallback for legacy archetype rows.
        out["ref_audio_path"] = contained_join(VOICES_DIR, row["ref_audio_path"])
        if out["ref_audio_path"] and not out["ref_text"] and row["ref_text"]:
            out["ref_text"] = row["ref_text"]
        if not out["instruct"]:
            out["instruct"] = _profile_instruct(row, engine_id)
        if out["seed"] is None and row["seed"] is not None:
            out["seed"] = row["seed"]
    elif row["instruct"] and not row["is_locked"] and not row["ref_audio_path"]:
        # Legacy design-shaped row (pre-0004 archetype materialization failure
        # path): instruct-only conditioning.
        if not out["instruct"]:
            out["instruct"] = _profile_instruct(row, engine_id)
        if out["seed"] is None and row["seed"] is not None:
            out["seed"] = row["seed"]
    else:
        out["ref_audio_path"] = contained_join(VOICES_DIR, row["ref_audio_path"])
        if not out["ref_text"] and row["ref_text"]:
            out["ref_text"] = row["ref_text"]
        elif out["ref_audio_path"] and not out["ref_text"]:
            # Empty stored transcript → the caller's auto-transcribe will run;
            # cache its result onto the profile so it runs ONCE, not on every
            # generate (#1032 perf regression).
            out["persist_ref_text"] = True
            out["ref_audio_file"] = row["ref_audio_path"]
        if not out["instruct"] and row["instruct"]:
            out["instruct"] = row["instruct"]
        if out["seed"] is None and row["seed"] is not None:
            out["seed"] = row["seed"]
    explicit_auto = isinstance(language, str) and language.strip().lower() == "auto"
    if explicit_auto:
        out["language"] = None
    # #533: a profile's stored language must drive generation when the request
    # didn't pin one. An EXPLICIT non-Auto request language still wins; we
    # only fill an omitted value. Explicit Auto chooses language-agnostic
    # synthesis from the target script, even when the reference voice has a
    # saved language. `row` is a sqlite3.Row, so guard the column lookup
    # for pre-language DBs mid-upgrade.
    if out["language"] is None and not explicit_auto:
        try:
            prof_lang = row["language"]
        except (KeyError, IndexError):
            prof_lang = None
        if prof_lang and prof_lang != "Auto":
            out["language"] = prof_lang
            out["language_from_profile"] = True
    stored_ref_text = row["ref_text"]
    if out["ref_text"] and out["ref_text"] == stored_ref_text and is_legacy_cut_transcript(row):
        # #3062: a voice saved or locked from a take before the fix carries a
        # cut prefix of the take's text; transcribe the clip instead. The
        # request may echo the stored value, so both are checked.
        out["ref_text"] = None
        if out["ref_audio_path"] and not locked_take and profile_kind != "design":
            # Replace the cut prefix with the transcript once (#1032). Locked
            # transcripts are never persisted (unlock must not keep them).
            out["persist_ref_text"] = True
            out["replace_ref_text"] = stored_ref_text
            out["ref_audio_file"] = row["ref_audio_path"]
    elif out["ref_text"]:
        # A stored transcript may hold script markup the take never spoke (#3062).
        out["ref_text"] = strip_script_markup(out["ref_text"]) or None
    return out


def _note_generate_progress() -> None:
    """Tell the pool guard this render just finished a unit of work (#1391).

    Every multi-part render calls this after each part. A job that keeps
    completing chunks is working, however slowly, and must not be abandoned as
    "too heavy for the available compute" the way #1338/#1348/#1391 were —
    while a job that produces nothing for a whole base budget still dies on
    time. Never raises: a liveness signal that can break a render is worse
    than no signal.
    """
    try:
        from services.model_manager import report_generate_progress

        report_generate_progress()
    except Exception:  # noqa: BLE001 — diagnostics must not break synthesis
        pass


def _trim_output_edges(audio_out, sample_rate):
    """Strip the engine's own lead-in/tail silence from a finished take.

    Engines pad every render with near-silence at both ends, so a plain
    Generate used to start and end with an audible blank. Same helper and
    floor as the dub path (50 ms lead-in and 150 ms tail kept; internal pauses
    and dead renders untouched). Non-tensor output passes through unchanged.
    """
    import torch
    from services.audio_dsp import trim_speech_padding

    if not torch.is_tensor(audio_out):
        return audio_out
    return trim_speech_padding(audio_out, sample_rate)


def _wants_edge_trim(effect_preset, duration=None):
    """Edge trim applies unless the user asked for raw model output or an
    explicit target duration (trimming would shorten what they asked for)."""
    return (effect_preset or "broadcast") != "raw" and not duration


def _absorb_span_margins(items, edge_silence_samples):
    """Shorten each ('s', n) pause by the silence its neighbouring spans keep."""
    out = []
    for i, (kind, value) in enumerate(items):
        if kind == "s":
            if i > 0 and items[i - 1][0] == "a":
                value -= edge_silence_samples(items[i - 1][1])[1]
            if i + 1 < len(items) and items[i + 1][0] == "a":
                value -= edge_silence_samples(items[i + 1][1])[0]
            if value <= 0:
                continue
        out.append((kind, value))
    return out


def _render_with_pauses(gen_span, segments, sample_rate, *, trim_spans=False,
                        max_chunk_chars=0, crossfade_ms=0, dropped_sink=None,
                        pause_fill=None, trim_chunks=False):
    """Synthesize ``[(text, pause_ms), ...]`` spans and stitch silence between
    them (issue #276).

    ``trim_spans`` strips each span's engine padding first and counts the
    short lead-in and tail a trim keeps toward the pause, so a requested
    pause is the silence the user hears between speech.

    ``gen_span(text) -> torch.Tensor`` synthesizes one text span (raw model
    output). A silence buffer of ``pause_ms`` is inserted after a span when
    requested, matching the audio tensor's channel dims / dtype / device.
    Returns the concatenated waveform. Kept model-free (``gen_span`` is injected)
    so the stitching is unit-testable without loading the TTS model.

    A span longer than ``max_chunk_chars`` is split with the same sentence
    splitter as marker-free text and its chunks crossfaded, exactly like the
    no-pause path: a pause marker does not make the text around it short, and
    a 1,000+ char span sent in one shot degrades the same way unchunked text
    does. Each chunk of a split span is rendered with
    ``gen_span(chunk, chunk_index=k)`` where ``k`` counts engine calls across
    the whole input, so callers can derive a per-chunk seed. A span that fits
    keeps the plain ``gen_span(text)`` call. ``max_chunk_chars <= 0`` disables
    splitting.

    ``pause_fill`` is ``"silence"`` or ``"room_tone"`` (#3611); None uses the
    Settings choice (``services.audio_dsp.pause_fill_mode``).

    A segment may carry a third item, a speed multiplier from SSML-lite
    (``[slow]``/``[fast]``/``[emphasis]``); when it is not None, ``gen_span``
    also receives ``speed_factor=``. ``trim_chunks`` strips engine padding
    from every chunk of a split span before the crossfade (Trim engine silence).
    """
    import torch

    from services.chunked_tts import concatenate_audio_chunks, split_text_into_chunks

    items = []  # ('a', tensor) for audio, ('s', n_samples) for silence
    calls = 0  # engine calls so far — the chunk index handed to gen_span
    for segment in segments:
        span_text, pause_ms = segment[0], segment[1]
        factor = segment[2] if len(segment) > 2 else None
        # Old callers' gen_span takes no speed_factor: pass it only when set.
        extra = {} if factor is None else {"speed_factor": factor}
        if span_text and span_text.strip():
            chunks = split_text_into_chunks(span_text, max_chunk_chars) if max_chunk_chars > 0 else [span_text]
            if len(chunks) > 1:
                parts = []
                for chunk_text in chunks:
                    part = gen_span(chunk_text, chunk_index=calls, **extra)
                    if trim_chunks and part is not None:
                        part = _trim_output_edges(part, sample_rate)
                    parts.append(part)
                    calls += 1
                    _note_generate_progress()
                audio = concatenate_audio_chunks(
                    parts, sample_rate, crossfade_ms, texts=chunks, sink=dropped_sink)
                if all(part is None or part.shape[-1] == 0 for part in parts):
                    # Every chunk came back empty (already reported above): leave
                    # the span out so its 1-D fallback cannot break the final join.
                    audio = None
            else:
                audio = gen_span(span_text, **extra)
                calls += 1
                _note_generate_progress()
            if audio is not None:
                if trim_spans:
                    audio = _trim_output_edges(audio, sample_rate)
                items.append(("a", audio))
        if pause_ms > 0:
            n = int(round(sample_rate * pause_ms / 1000.0))
            if n > 0:
                items.append(("s", n))

    ref = next((t for kind, t in items if kind == "a"), None)
    if ref is None:
        # No speakable text (e.g. the input was only pause markers) — emit the
        # requested silence so the caller still gets a valid clip.
        total = sum(n for kind, n in items if kind == "s") or 1
        return torch.zeros(total, dtype=torch.float32)

    from services.audio_dsp import edge_silence_samples, fill_gaps

    if trim_spans:
        # A trimmed span keeps a short lead-in and its word's decay (#4711);
        # count that silence toward the pause so the gap the user hears
        # between speech is the pause they asked for.
        items = _absorb_span_margins(items, edge_silence_samples)

    # Digital silence or room tone, per Settings (#3611).
    return torch.cat(fill_gaps(items, sample_rate, pause_fill), dim=-1)


def _span_duration(segments, duration, chunk_index=None, speed_factor=None):
    """The explicit ``duration`` a span render passes to the engine, or None.

    An overall duration cannot be split across spans, so only a take that is
    one span, rendered unsplit at the take's own speed, keeps it.
    """
    if not duration or len(segments) != 1 or chunk_index is not None:
        return None
    factor = segments[0][2] if len(segments[0]) > 2 else None
    return duration if speed_factor is None and factor is None else None


def _plan_generate(text, joins, effect_preset, duration=None, max_chunk_chars=0):
    """Plan a Generate render: ``(segments, use_span_renderer, trim_spans)``.

    ``joins`` is a :class:`services.generate_markup.JoinOptions` or None.
    Trim engine silence trims every span even for the raw preset; otherwise
    spans are trimmed whenever the whole take would be, and a span that
    carries the explicit duration keeps its edges like plain text does (#4562).
    """
    from services.generate_markup import needs_span_render, plan_spans

    segments = plan_spans(text, joins)
    use_spans = needs_span_render(segments, joins, text)
    span_duration = _span_duration(segments, duration)
    if span_duration and max_chunk_chars > 0:
        from services.chunked_tts import split_text_into_chunks

        # A span the renderer splits sends no duration to any chunk, so it
        # is trimmed like any other (same split _render_with_pauses makes).
        if len(split_text_into_chunks(segments[0][0], max_chunk_chars)) > 1:
            span_duration = None
    trim_spans = bool(joins and joins.trim_engine_silence) or _wants_edge_trim(
        effect_preset, span_duration)
    return segments, use_spans, trim_spans


def _span_speed(speed, factor):
    """The request speed scaled by a span's SSML-lite factor (None = unchanged)."""
    if factor is None or speed is None:
        return speed if factor is None else factor
    return speed * factor


def _sanitize_audio(audio_out):
    """Replace non-finite samples (NaN / ±inf) with silence so a model glitch
    can't produce an unreadable WAV (#629). Returns the input unchanged when it's
    already finite or isn't a tensor. Never raises."""
    try:
        import torch
        if torch.is_tensor(audio_out) and not bool(torch.isfinite(audio_out).all()):
            logger.warning(
                "Generated audio contained non-finite samples (NaN/inf) — "
                "sanitizing to silence to keep the WAV decodable (#629)."
            )
            return torch.nan_to_num(audio_out, nan=0.0, posinf=0.0, neginf=0.0)
    except Exception as exc:
        logger.warning("Generated audio validation failed")
        raise RuntimeError(
            "Generated audio could not be validated. Retry the generation."
        ) from exc
    return audio_out


@_render_timed('effects')
def _apply_effect_chain(audio_out, sample_rate, effect_preset, *, skip_mastering=False,
                        trim_edges=False):
    """Shared post-DSP for /generate: preset validation → edge trim →
    mastering → effect chain → loudness normalization.

    ``trim_edges`` is for a finished whole take only: streamed preview chunks
    leave it off so they keep the same timing as the assembled take.

    ``skip_mastering`` honors a backend's ``applies_own_mastering`` flag
    (issue #312): studio engines (e.g. VoxCPM2's native 48 kHz output)
    opt out of the broadcast highpass + Compressor pre-stage that's tuned
    for VoiceStudio's 24 kHz clone output. Loudness normalization still runs —
    it's a benign peak scale. Mirrors ``_run_tts`` in openai_compat.py.
    """
    from services.audio_dsp import (
        EFFECT_PRESETS, apply_mastering, normalize_audio,
        apply_effects_chain, get_effect_chain,
    )

    # #629: a numerical glitch in the model (observed on MPS) can leave NaN/±inf
    # samples, which write an unreadable WAV that then fails decoding with an
    # opaque "ffmpeg returned error code: 183 / Invalid data" — surfaced to the
    # user as a misleading "ran out of memory". Replace non-finite samples with
    # silence here, before any DSP/encode touches the audio, so the output is
    # always a valid WAV. Covers the raw path too (it returns just below).
    audio_out = _sanitize_audio(audio_out)

    preset = effect_preset or "broadcast"
    if preset not in EFFECT_PRESETS:
        raise ValueError(
            f"Unknown effect preset: {preset!r}. "
            f"Valid: {list(EFFECT_PRESETS.keys())}"
        )

    if preset == "raw":
        # Raw: skip all DSP — return raw model output
        return audio_out

    if trim_edges:
        audio_out = _trim_output_edges(audio_out, sample_rate)

    if not skip_mastering:
        audio_out = apply_mastering(audio_out, sample_rate=sample_rate)
    chain = get_effect_chain(preset)
    if chain:
        audio_out = apply_effects_chain(
            audio_out, sample_rate=sample_rate, chain=chain,
        )
    return normalize_audio(audio_out, target_dBFS=-2.0)


def _safe_exc_text(e: BaseException) -> str:
    """``f"{type(e).__name__}: {e}"`` — the house style used for
    unrecognized-error formatting throughout the backend (grep
    ``type(e).__name__`` in settings.py / asr_backend.py / model_manager.py
    / engines.py) — with a guard against leaking a raw container repr.

    #977: an AssertionError raised deep inside a vendored dependency
    (mlx-audio's Kokoro pipeline) had ``.args`` shaped like
    ``('du', {'a': 'American English', ...})`` — a tuple containing a dict.
    ``str(e)`` on that renders the WHOLE table straight into the user-facing
    message. Any engine's ``generate()`` can raise something shaped like
    this (not just Kokoro), so guard generically: if any element of
    ``e.args`` is a container rather than a plain string, don't interpolate
    ``str(e)`` at all — name the exception type and point at the log
    instead.
    """
    args = getattr(e, "args", ())
    if any(isinstance(a, (dict, list, tuple, set, frozenset)) for a in args):
        return f"{type(e).__name__} — see Settings → Logs → Backend for details"
    return f"{type(e).__name__}: {e}"


def _exception_chain(e):
    """Yield ``e`` plus every ``__cause__``/``__context__`` beneath it
    (cycle-safe). Engines and hub libraries routinely wrap the original
    transport/allocator error, so classification must look at the whole
    chain, not just the outermost message."""
    seen = set()
    stack = [e]
    while stack:
        exc = stack.pop()
        if exc is None or id(exc) in seen:
            continue
        seen.add(id(exc))
        yield exc
        stack.append(exc.__cause__)
        stack.append(exc.__context__)


# #880: transport-level exception type names from httpx (huggingface_hub ≥1.x
# downloads over it) and requests/urllib3 (older engine deps). Any of these
# anywhere in the exception chain means the network — not memory — killed the
# generation.
_NETWORK_EXC_NAMES = frozenset({
    # httpx
    "ConnectError", "ConnectTimeout", "ReadTimeout", "ReadError",
    "WriteError", "WriteTimeout", "PoolTimeout", "NetworkError",
    "TransportError", "RemoteProtocolError", "ProxyError", "CloseError",
    # requests / urllib3
    "ConnectionError", "ChunkedEncodingError", "MaxRetryError",
    "NewConnectionError", "ProtocolError",
    # stdlib socket-level drops mid-download
    "ConnectionResetError", "ConnectionAbortedError", "ConnectionRefusedError",
    # huggingface_hub: failed first-use download with nothing in the disk cache
    "LocalEntryNotFoundError",
})

# Same class, but the transport error was stringified into a wrapper message
# (so the type name is gone). All lowercase; matched against .lower().
_NETWORK_MSG_SIGNATURES = (
    "client has been closed",    # httpx closed-client lifecycle error (#880)
    "cannot send a request",     # httpx: same error, message head
    "connection error",          # requests / huggingface_hub wording
    "connection reset",          # ECONNRESET mid-download
    "read timed out",            # requests/urllib3 timeout wording
    "max retries exceeded",      # urllib3 retry exhaustion
    "temporary failure in name resolution",  # DNS down (glibc)
    "name or service not known",             # DNS down (glibc)
    "getaddrinfo failed",                    # DNS down (Windows)
)

# #1335: a TLS connection cut mid-download. core/failure.py already classifies
# this for the dub/transcribe surfaces (TLS_CONNECTION_DROPPED, #1301), but
# /generate has its own taxonomy and never learned it — so the reporter got a
# bare 500 carrying `_ssl.c:1016`, which means nothing to anyone. It is a
# dropped download, so the network branch is the right owner: retry, not Flush.
#
# Gated on an "ssl" marker rather than matched bare (CodeRabbit): "eof occurred
# in violation of protocol" is OpenSSL's wording, but nothing stops an
# unrelated component from saying something similar, and mislabelling a local
# fault as a network problem sends the user to check their connection for a
# failure that has nothing to do with it. The real message always carries the
# marker: "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of
# protocol (_ssl.c:1016)".
_TLS_DROP_SIGNATURES = (
    "unexpected_eof_while_reading",
    "eof occurred in violation of protocol",
)


def _is_network_failure(e) -> bool:
    """True iff the failure (anywhere in its chain) is an HTTP-client
    lifecycle / network-transport error — e.g. a first-use model download
    from the HF Hub dying mid-generation (#880)."""
    for exc in _exception_chain(e):
        if type(exc).__name__ in _NETWORK_EXC_NAMES:
            return True
        low = str(exc).lower()
        if any(sig in low for sig in _NETWORK_MSG_SIGNATURES):
            return True
        if "ssl" in low and any(sig in low for sig in _TLS_DROP_SIGNATURES):
            return True
    return False


# Signatures of an *actual* out-of-memory condition. All lowercase.
_OOM_MSG_SIGNATURES = (
    "out of memory",               # CUDA / MPS / generic torch wording
    "not enough memory",           # torch CPU DefaultCPUAllocator
    "cannot allocate memory",      # OS-level ENOMEM
    "std::bad_alloc",              # C++ allocator failure
    "cublas_status_alloc_failed",  # cuBLAS workspace allocation
    "cuda_error_out_of_memory",    # raw CUDA driver error name
    "paging file is too small",    # Windows [WinError 1455] mapping DLLs
    "out_of_device_memory",        # Intel XPU: UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY
)


def _is_oom_failure(e) -> bool:
    """True iff the failure (anywhere in its chain) actually looks like an
    out-of-memory condition — the only case where the Flush hint is honest."""
    for exc in _exception_chain(e):
        if isinstance(exc, MemoryError):
            return True
        # torch.cuda.OutOfMemoryError subclasses RuntimeError; match by name
        # so this needs no torch import (and covers other frameworks' twins).
        if type(exc).__name__ == "OutOfMemoryError":
            return True
        low = str(exc).lower()
        if any(sig in low for sig in _OOM_MSG_SIGNATURES):
            return True
    return False


# #919: an engine that requires a model path / env var which isn't set (or is
# set to a directory missing its model files) fails with a *configuration*
# error, not a runtime one. The reporting user selected sherpa-onnx and hit
# "OMNIVOICE_SHERPA_MODEL not set. Point it to a sherpa-onnx TTS model
# directory …" — a pure setup problem — yet the OOM catch-all told them (on a
# 63 GB-RAM box) to press Flush for memory they never ran out of. Classify the
# whole CLASS of "engine not configured / required env var not set" errors so
# any current or future opt-in engine (sherpa/Confucius4/dots/MOSS …) surfaces
# actionable setup guidance instead of the memory hint. All lowercase; matched
# over the whole exception chain (engines wrap the original error).
_CONFIG_MSG_SIGNATURES = (
    "not set. point it to",      # sherpa: OMNIVOICE_SHERPA_MODEL not set
    "no model.onnx found in",    # sherpa: dir set but the model file is missing
    "not configured",            # generic "engine not configured" wording
    "venv not found. set",       # confucius4/dots/MOSS dedicated-venv opt-ins
    "unavailable: omnivoice_",   # is_available() reason wrapped by _ensure_loaded
)

# An OMNIVOICE_* engine env var named alongside "not set" / "point it to" /
# "set omnivoice_…" is the strongest config-missing signal and generalizes to
# any engine gated on such a var (issue #919 class).
_CONFIG_ENV_RE = re.compile(r"omnivoice_[a-z0-9_]+")


def _is_config_failure(e) -> bool:
    """True iff the failure is a *configuration* problem — a required engine
    model path / env var that isn't set (or points nowhere) — rather than a
    runtime fault. The remedy is to set the value, never to Flush VRAM."""
    for exc in _exception_chain(e):
        low = str(exc).lower()
        if any(sig in low for sig in _CONFIG_MSG_SIGNATURES):
            return True
        if _CONFIG_ENV_RE.search(low) and (
            "not set" in low or "point it to" in low or "set omnivoice_" in low
        ):
            return True
    return False


# Exception types that mean "the budget ran out", not "something broke".
# asyncio.TimeoutError is an alias of the builtin on 3.11+, but the engines'
# own wrappers are separate classes, so match by name across the chain.
_TIMEOUT_EXC_NAMES = frozenset({
    "TimeoutError", "GpuJobTimeoutError", "FuturesTimeoutError",
})

# Same class, stringified into a wrapper (all lowercase).
_TIMEOUT_MSG_SIGNATURES = (
    "timed out",
    "timeout expired",
    "exceeded its time budget",
)


def _is_timeout_failure(e) -> bool:
    """True iff the generation ran out of *time* rather than failing (#1368).

    A bare ``TimeoutError`` used to fall through to the unrecognized-error
    catch-all, so the user was told to "retry once and report it with the full
    trace" for the one failure mode whose cause is fully known and whose
    message is usually EMPTY — ``TimeoutError:`` with nothing after the colon
    tells them nothing at all.

    Deliberately checked before the OOM branch: a job killed at its deadline is
    not an allocation failure, and Flush is the wrong remedy for it.
    """
    for exc in _exception_chain(e):
        if isinstance(exc, TimeoutError) or type(exc).__name__ in _TIMEOUT_EXC_NAMES:
            return True
        low = str(exc).lower()
        if any(sig in low for sig in _TIMEOUT_MSG_SIGNATURES):
            # "read timed out" is a download dying, which _is_network_failure
            # owns and explains better; don't steal it.
            if "read timed out" in low:
                continue
            return True
    return False


def _is_media_process_launch_failure(exc: BaseException) -> bool:
    """Identify an ffmpeg/ffprobe launch ENOENT without guessing from a file name."""
    if not isinstance(exc, FileNotFoundError):
        return False

    # A regular missing reference/model file may itself be named "ffmpeg".
    # Require the innermost raise site to be Python's process launcher so that
    # basename collisions keep the normal missing-file diagnosis (#1677).
    traceback_cursor = exc.__traceback__
    if traceback_cursor is None:
        return False
    while traceback_cursor.tb_next is not None:
        traceback_cursor = traceback_cursor.tb_next
    origin_module = traceback_cursor.tb_frame.f_globals.get("__name__", "")
    if origin_module != "subprocess" and not origin_module.startswith("asyncio."):
        return False

    filename = getattr(exc, "filename", None)
    if not filename:
        return "[winerror 2]" in str(exc).lower()
    return os.path.basename(str(filename)).lower() in {
        "ffmpeg", "ffmpeg.exe", "ffprobe", "ffprobe.exe",
    }


def _legacy_nvidia_note() -> str:
    """The pre-Volta NVIDIA advice when device 0 is such a card, else ``""``."""
    try:
        import torch

        from core.device_caps import arch_unsupported, is_legacy_nvidia_arch, legacy_nvidia_advice

        mismatch = arch_unsupported(torch)
        if mismatch is not None and is_legacy_nvidia_arch(mismatch[0]):
            return legacy_nvidia_advice(torch.cuda.get_device_name(0), mismatch[0])
    except Exception:  # noqa: BLE001 - classification only; fall back to the generic text
        pass
    return ""


def _abandoned_render_refusal() -> HTTPException:
    """Not this request's failure: an abandoned render still holds the compile
    thread (#4705). Owned wait/restart remedy, retryable, not a 500 report."""
    from core.failure import COMPILED_INFERENCE_ABANDONED_MESSAGE

    logger.warning("Generate refused: an abandoned render still holds the model")
    return HTTPException(
        status_code=503, detail=COMPILED_INFERENCE_ABANDONED_MESSAGE,
        headers={"Retry-After": "30", "X-OmniVoice-Retryable": "true"},
    )


def _oom_friendly_reraise(e):
    """Best-effort cache flush + the user-facing OOM hint shared by both
    inference paths."""
    # Not an engine fault: the pool is full, the MLX runner's queue is full, or
    # an abandoned render still holds the compile thread (#4705). Each has its
    # own owned reply. By name too: model_manager can load under two module
    # names (two classes).
    from core.failure import is_compiled_inference_abandoned

    if isinstance(e, (GpuPoolBusyError, BrokerQueueFull)) or is_compiled_inference_abandoned(e):
        raise e
    from services.inference_cancellation import InferenceCancelled
    if isinstance(e, InferenceCancelled):
        raise e  # stopped on request, not an engine failure

    import gc
    from services.model_manager import release_device_cache

    gc.collect()
    release_device_cache()
    # #278: don't mislabel a torch.compile/Triton/Inductor crash as an
    # out-of-memory condition. (model_manager's generate wrapper already
    # retries these eagerly; this only triggers if that retry also died.)
    from services.model_manager import _is_compile_runtime_failure
    if _is_compile_runtime_failure(e):
        raise RuntimeError(
            f"TTS engine hit a torch.compile/Triton error (not out of memory). "
            f"Disable torch.compile in Settings → Performance, use the Flush "
            f"button to reload the model, then regenerate. Underlying error: {e}"
        ) from e
    # #437: a Permission-denied / exec failure (e.g. a bundled engine binary
    # that lost its +x bit) is NOT an OOM — don't send the user to the Flush
    # button; tell them what's actually wrong.
    es = str(e)
    # #1677: Windows CreateProcess reports a missing executable as a bare
    # ``FileNotFoundError: [WinError 2] ...`` with no filename, while POSIX
    # includes the missing ffmpeg/ffprobe name. The bundled-media downloader
    # now republishes PATH as soon as it finishes, but a failed/blocked
    # download still needs an actionable recovery rather than the unknown-
    # error dead end. Keep missing reference/model files on their own path.
    for _exc in _exception_chain(e):
        if _is_media_process_launch_failure(_exc):
            raise RuntimeError(
                "A required media program couldn't be launched. Open "
                "Settings → Audio tools and use "
                "Download/Repair for the media engine, then retry. If Audio "
                "tools is already ready, repair the selected TTS engine and "
                f"restart VoiceStudio. Underlying error: {_safe_exc_text(_exc)}"
            ) from e
    if isinstance(e, PermissionError) or "Permission denied" in es or "Errno 13" in es:
        raise RuntimeError(
            f"A required engine binary couldn't be executed (permission denied). "
            f"This usually means a bundled binary lost its execute bit — reinstall, "
            f"or run `chmod +x` on the engine binary named in the error. "
            f"Underlying error: {e}"
        ) from e
    # #629: a decode/ffmpeg failure on the rendered audio is NOT out of memory —
    # it's unreadable audio (usually a transient numerical glitch). Say so rather
    # than sending the user down the OOM path.
    if "ffmpeg returned error" in es or "Decoding failed" in es or "Invalid data found" in es:
        raise RuntimeError(
            f"The engine produced unreadable audio (a decode step failed) — this is "
            f"usually a transient glitch. Use the Flush button to reload the model, "
            f"then regenerate. Underlying error: {e}"
        ) from e
    # #664: a bad voice-design instruct (free-form prose, mixed EN/ZH, or
    # conflicting tags) raises "Unsupported instruct items …" / "Cannot mix …
    # in a single instruct" / "Conflicting instruct items …" from omnivoice's
    # _resolve_instruct. That's a USER-INPUT validation error, not an OOM. Match
    # on the message signature (NOT the type — a lower layer can wrap the original
    # ValueError, which is why the route's `except ValueError` guard misses it)
    # and re-raise as a clean ValueError so the route returns a 400 with the
    # instruct guidance, instead of a 500 telling the user to Flush for memory
    # they never ran out of. (Complements the client-side guard in #658/#612.)
    _low = es.lower()
    if ("unsupported instruct items" in _low
            or "conflicting instruct items" in _low
            or "in a single instruct" in _low):
        raise ValueError(es) from e
    # #705: a corrupt or wrong-architecture native component (a .dll / .pyd / .exe
    # — torch, ffmpeg, or a bundled engine binary) fails to load/spawn on Windows
    # with "[WinError 193] %1 is not a valid Win32 application". That is NOT OOM,
    # and Flush won't help — reinstalling/repairing the component is the real fix.
    if "[winerror 193]" in _low or "is not a valid win32 application" in _low:
        raise RuntimeError(
            f"A native component (a DLL / .pyd / .exe — e.g. torch, ffmpeg, or an "
            f"engine binary) is corrupt or built for the wrong architecture "
            f"([WinError 193]). Reinstall or repair that component — the Flush "
            f"button won't help here. Underlying error: {e}"
        ) from e
    # #1227: Windows Smart App Control / an App Control (WDAC) policy blocked
    # a file the engine needs — "[WinError 4551] An Application Control policy
    # has blocked this file". WinError 1260 is the same class from the older
    # Software Restriction / AppLocker policies. Not OOM, and Flush can't help:
    # the OS is refusing to load the binary at all.
    if ("[winerror 4551]" in _low or "[winerror 1260]" in _low
            or "application control policy" in _low):
        raise RuntimeError(
            f"Windows blocked a file VoiceStudio needs from running — an "
            f"Application Control policy (Smart App Control, WDAC, or "
            f"AppLocker) refused to load it. On a personal PC: Windows "
            f"Security → App & browser control → Smart App Control → Off "
            f"(note Windows only lets you turn it off once — re-enabling "
            f"needs a Windows reset), then restart VoiceStudio. On a managed/"
            f"work PC ask IT to allow the VoiceStudio install folder. The Flush "
            f"button won't help. Underlying error: {e}"
        ) from e
    # #1221: libsndfile/soundfile could not read or write an audio file. Its
    # errors are bare ("LibsndfileError: System error.") so they used to fall
    # through to the unrecognized catch-all. audio_io._describe_write_failure
    # already names the target for the WRITE path; this covers every other
    # libsndfile surface (reading a reference clip, a decode) with the causes
    # that actually produce an OS-level audio I/O failure.
    if "libsndfile" in _low or "writing the audio file failed" in _low:
        raise RuntimeError(
            f"An audio file couldn't be read or written (libsndfile failed at "
            f"the OS level). This is a file/disk problem, not a memory one: "
            f"check the drive isn't full, the output and temp folders exist "
            f"and are writable, and that antivirus or OneDrive isn't locking "
            f"them (add a VoiceStudio exclusion if you use one). If it happens "
            f"only with one reference clip, re-import that clip. Underlying "
            f"error: {e}"
        ) from e
    # #715: a "[Errno 32] Broken pipe" (BrokenPipeError) surfacing from
    # generation is NOT out of memory — it means the backend's stdout/stderr
    # pipe to the desktop shell that launched it closed mid-render (an orphaned
    # backend whose parent shell exited or relaunched). main.py wraps
    # sys.stdout/stderr to swallow EPIPE, but a C-level write inside the native
    # engine/torch can still raise one past that guard. Flush won't help —
    # relaunching the app re-parents the backend to a live shell.
    # #756: the GPU's compute capability isn't in this PyTorch build's arch list,
    # so CUDA can't launch kernels ("no kernel image is available for execution").
    # NOT OOM. get_best_device() now falls back to CPU up front, but classify the
    # raw error too in case CUDA was forced (OMNIVOICE_FORCE_CUDA) or a sub-path
    # still ran on the GPU — point at the real fix, not the Flush button.
    if "no kernel image is available" in _low:
        _legacy = _legacy_nvidia_note()
        if _legacy:
            raise RuntimeError(
                f"{_legacy} Switch the compute device to CPU in Settings. "
                f"The Flush button won't help. Underlying error: {e}"
            ) from e
        raise RuntimeError(
            f"Your GPU isn't supported by the installed PyTorch build (CUDA can't "
            f"launch kernels for its compute capability). Switch the compute device "
            f"to CPU in Settings, or install a matching PyTorch (e.g. a cu128 build "
            f"for newer GPUs). The Flush button won't help. Underlying error: {e}"
        ) from e
    if isinstance(e, BrokenPipeError) or "broken pipe" in _low or "errno 32" in _low:
        raise RuntimeError(
            f"The backend lost its output pipe mid-generation — the desktop app "
            f"that launched it closed or relaunched ([Errno 32] Broken pipe). "
            f"Restart the app and try again; the Flush button won't help here. "
            f"Underlying error: {e}"
        ) from e
    # #880: an httpx/requests transport failure surfacing from generation —
    # most commonly a first-use model download from the HF Hub dying with
    # httpx's "Cannot send a request, as the client has been closed" (the
    # shared client got closed mid-lifecycle), a connect/read timeout, or a
    # dropped connection — is NOT out of memory. The model never finished
    # loading, so Flush is the wrong remedy; retrying is. Matched over the
    # whole exception chain (type names + stringified signatures) because
    # engines wrap the original transport error.
    if _is_network_failure(e):
        raise RuntimeError(
            f"A model download or network call failed mid-generation (usually "
            f"the engine fetching its model files on first use). This is a "
            f"network problem, not a memory problem — flushing VRAM won't "
            f"help. Retry the generation; if it keeps failing, check your "
            f"internet connection and any HF_ENDPOINT/mirror setting. "
            f"Underlying error: {e}"
        ) from e
    # #919: a required engine model path / env var that isn't set is a pure
    # CONFIGURATION problem, not a runtime one. sherpa-onnx's
    # "OMNIVOICE_SHERPA_MODEL not set. Point it to …" used to fall through to
    # the OOM catch-all, telling a user with 63 GB of RAM to press Flush. Point
    # at the real fix — set the variable — and never mention memory or Flush.
    # The underlying error already names the exact variable + what to point it
    # at (and Model Catalogue shows a copy-paste setup line), so keep it
    # front-and-center. Checked before the OOM branch so a config error can
    # never be mislabeled as memory.
    if _is_config_failure(e):
        raise RuntimeError(
            f"This TTS engine isn't set up yet — it needs a model path or "
            f"environment variable that isn't configured, so nothing was "
            f"generated. Set it as the underlying error describes (it names the "
            f"exact variable and what to point it at), then restart VoiceStudio — "
            f"or pick a ready engine in Model Catalogue. This is a setup "
            f"problem, not a memory one. Underlying error: {e}"
        ) from e
    # #880 (the class bug): the OOM hint used to be the catch-all fallback,
    # so ANY unrecognized error told the user to press Flush for memory they
    # never ran out of. Only claim OOM when something in the chain actually
    # looks like one; everything else surfaces as what it is — unrecognized —
    # with the real error front and center.
    # #1368: a generate killed at its deadline is not an unrecognized fault.
    # It arrived as a bare `TimeoutError:` with an EMPTY message, so the
    # catch-all below asked the user to report a trace that says nothing.
    # Checked before the OOM branch — a job that ran out of time did not run
    # out of memory, and Flush is the wrong remedy.
    if _is_timeout_failure(e):
        # `TimeoutError` is routinely raised with no message, so the usual
        # "Underlying error: …" tail rendered as a bare `TimeoutError:` —
        # a sentence stopping mid-thought. Append it only when it says
        # something (#1368).
        # Test the MESSAGE, not _safe_exc_text() — that always prefixes the
        # type name, so it is never empty and the check would never fire.
        _tail = f" Underlying error: {_safe_exc_text(e)}" if str(e).strip() else ""
        raise RuntimeError(
            "The engine hit its time limit before finishing, so generation was "
            "stopped. Nothing is broken and flushing memory won't help. The "
            "usual causes are a first-use model download still in progress "
            "(retry once it finishes — it resumes), a very long input, or an "
            "engine running on CPU. Shorter text, or raising "
            "OMNIVOICE_GENERATE_TIMEOUT_S, will get it through."
            + _tail
        ) from e
    # #1334: Windows refusing to back a large model mapping (WinError 1455) is
    # a paging-file limit, not a working-set shortage. It was matching the OOM
    # branch below and telling the user to press Flush — advice that cannot
    # work, as the shared hint for this class says outright ("closing other
    # apps usually won't fix it"). Checked first so the specific case wins.
    _low_1455 = str(e).lower()
    if "paging file is too small" in _low_1455 or (
        "1455" in _low_1455 and ("winerror" in _low_1455 or "os error" in _low_1455)
    ):
        from core.failure import _HINTS
        raise RuntimeError(
            "Windows ran out of virtual memory while mapping the model — its "
            "paging file is smaller than the model needs. This is not your RAM "
            "being full, it is not a network problem, and Flush cannot help. "
            + _HINTS["WINDOWS_PAGING_FILE_TOO_SMALL"]
            + f" Underlying error: {e}"
        ) from e
    from core.failure import _HINTS, classify
    if classify(str(e)) == "POCKETTTS_GATED_WEIGHTS":
        raise RuntimeError(
            "PocketTTS voice cloning uses gated weights this install can't "
            "download yet; its built-in voices still work. "
            + _HINTS["POCKETTTS_GATED_WEIGHTS"]
            + f" Underlying error: {_safe_exc_text(e)}"
        ) from e
    if classify(str(e)) == "HF_AUTH_FAILED":
        # A gated or private model file (e.g. Sesame CSM's default-voice
        # prompts) is an access problem, not an unknown fault.
        raise RuntimeError(
            "This model needs files from a gated Hugging Face repository that "
            "this install can't access yet. " + _HINTS["HF_AUTH_FAILED"]
            + f" Underlying error: {_safe_exc_text(e)}"
        ) from e
    if _is_oom_failure(e):
        # The flush at the top ran while this traceback still pinned the
        # failed generation's activations; release them so the NEXT request
        # has room instead of failing the same way until a restart.
        from services.model_manager import release_after_oom
        release_after_oom(e)
        raise RuntimeError(
            f"TTS engine stopped mid-generation. This usually means it ran out of memory. "
            f"Try the Flush button to reload the model, then regenerate. Underlying error: {e}"
        ) from e
    raise RuntimeError(
        f"TTS engine stopped mid-generation with an error VoiceStudio doesn't "
        f"recognize. Retry once; if it keeps failing, please report it with "
        f"the full trace. Underlying error: {_safe_exc_text(e)}"
    ) from e


def _generate_timeout_s(
    text: str,
    *,
    engine: object = None,
    execution_device=None,
    min_vram_gb=0.0,
    hardware_family=None,
    vram_gb=None,
    verify_speech=False,
) -> float:
    """Wall-clock budget for one generate, scaled to the request.

    Thin alias for the canonical helper, which moved to
    ``services.model_manager.generate_timeout_s`` (#1190) so /v1/audio/speech,
    batch, dub and archetype previews share it instead of each re-deriving (or,
    as they did, silently keeping the flat 300s).

    ``min_vram_gb`` is the engine's declared VRAM floor. A GPU below it pages to
    system RAM and renders slower than this machine's CPU, so it must not be
    budgeted as fast hardware (#1804) — the same figure the dispatch already
    hands the guard so a timeout message can name the card (#1226/#1222).
    """
    from core.generate_budget import speech_review_budget_s
    from services.model_manager import generate_timeout_s

    budget = generate_timeout_s(
        text,
        engine=engine,
        execution_device=execution_device,
        min_vram_gb=min_vram_gb,
        hardware_family=hardware_family,
        vram_gb=vram_gb,
    )
    return speech_review_budget_s(budget) if verify_speech else budget


def _run_inference(
    model, text, language, ref_audio_path, ref_text, instruct, duration,
    num_step, guidance_scale, speed, t_shift, denoise,
    postprocess_output, layer_penalty_factor, position_temperature,
    class_temperature, used_seed, effect_preset="broadcast",
    max_chunk_chars=None, crossfade_ms=None, *, dropped_sink=None,
    joins=None, review=None,
):
    import torch
    try:
        if used_seed is not None:
            torch.manual_seed(used_seed)

        kwargs = {}
        if t_shift is not None: kwargs["t_shift"] = t_shift
        if layer_penalty_factor is not None: kwargs["layer_penalty_factor"] = layer_penalty_factor
        if position_temperature is not None: kwargs["position_temperature"] = position_temperature
        if class_temperature is not None: kwargs["class_temperature"] = class_temperature

        sr = model.sampling_rate if hasattr(model, 'sampling_rate') else 24000

        from services.tts_backend import generate_with_cached_ref, seed_engine_call

        def _gen(gen_text, gen_duration, gen_speed=speed):
            """One generate call for this request's voice, reference encoded once."""
            return trace_call("synthesis", generate_with_cached_ref,
                model, ref_audio=ref_audio_path, ref_text=ref_text,
                text=gen_text, language=language, instruct=instruct,
                duration=gen_duration, num_step=num_step,
                guidance_scale=guidance_scale, speed=gen_speed, denoise=denoise,
                postprocess_output=postprocess_output, **kwargs
            )

        def render(chunk, length, pace=speed):
            def generate(seed):
                seed_engine_call(seed)
                return _gen(chunk, length, pace)[0]

            if review is None:
                return retry_empty_take(_gen(chunk, length, pace)[0],
                                        lambda: generate(next_seed(used_seed)),
                                        voice_is_fixed=bool(ref_audio_path))
            return review.render(chunk, sr, ref_audio_path, used_seed, pace, recovering_generate(
                generate, used_seed, voice_is_fixed=bool(ref_audio_path)))

        # Inline [pause Nms] markers (issue #276), SSML-lite tags and the
        # opt-in paragraph gaps: split the text and stitch silence
        # between independently-synthesized spans. Plain text with default
        # joins takes the unchanged single-shot path below.
        from services.chunked_tts import (
            DEFAULT_CROSSFADE_MS, DEFAULT_MAX_CHUNK_CHARS,
            concatenate_audio_chunks, next_seed, recovering_generate,
            retry_empty_take, split_text_into_chunks,
        )
        _max_chars = DEFAULT_MAX_CHUNK_CHARS if max_chunk_chars is None else max_chunk_chars
        _xfade_ms = DEFAULT_CROSSFADE_MS if crossfade_ms is None else crossfade_ms
        segments, has_pause, trim_spans = _plan_generate(
            text, joins, effect_preset, duration, _max_chars)

        if has_pause:
            def _gen_span(span_text, chunk_index=None, speed_factor=None):
                # An explicit overall `duration` can't be split across spans, so
                # it only applies to a take that is one unsplit span. Every
                # span and chunk restarts from the take's seed (#3730).
                seed_engine_call(used_seed)
                span_duration = _span_duration(segments, duration, chunk_index, speed_factor)
                return render(span_text, span_duration, _span_speed(speed, speed_factor))
            audio_out = _render_with_pauses(
                _gen_span, segments, sr, trim_spans=trim_spans,
                max_chunk_chars=_max_chars, crossfade_ms=_xfade_ms, dropped_sink=dropped_sink,
                trim_chunks=bool(joins and joins.trim_engine_silence))
        else:
            # Wave 1.2: long text is split at sentence boundaries and the
            # per-chunk audio crossfaded — removes the length ceiling. Short
            # text takes the single-shot path below unchanged. [pause] inputs
            # use the stitcher above, which chunks each long span the same way.
            text_chunks = split_text_into_chunks(text, _max_chars)
            if len(text_chunks) > 1:
                parts = []
                for chunk_text in text_chunks:
                    # One take, one voice: each chunk restarts from the take's
                    # seed instead of an advancing one (#3730).
                    seed_engine_call(used_seed)
                    parts.append(render(chunk_text, None))
                    _note_generate_progress()
                audio_out = concatenate_audio_chunks(parts, sr, _xfade_ms,
                                                     texts=text_chunks,
                                                     sink=dropped_sink)
            else:
                audio_out = render(text, duration)

        # Apply DSP effect preset. The VoiceStudio model never masters its own
        # output, so mastering always runs here (unchanged behavior).
        # Pause renders were trimmed per span above; trimming the whole take
        # would also eat a deliberate leading/trailing [pause].
        return _apply_effect_chain(
            audio_out, sr, effect_preset,
            trim_edges=not has_pause and _wants_edge_trim(effect_preset, duration),
        )

    except ValueError as e:
        # Don't wrap validation errors in OOM message
        raise e
    except Exception as e:
        _oom_friendly_reraise(e)


def _backend_supports_seed(backend) -> bool:
    """Whether this adapter accepts per-request seed controls."""
    from services.tts_backend import backend_accepts_seed

    return backend_accepts_seed(backend)


def _run_backend_inference(
    backend, text, language, ref_audio_path, ref_text, instruct, duration,
    num_step, guidance_scale, speed, denoise, postprocess_output,
    used_seed, effect_preset="broadcast",
    max_chunk_chars=None, crossfade_ms=None, *, t_shift=None,
    layer_penalty_factor=None, position_temperature=None,
    class_temperature=None, dropped_sink=None, preset_voice=None,
    emotion_kwargs=None, joins=None, review=None, blend_kwargs=None,
):
    """Engine-aware twin of :func:`_run_inference` (issue #312).

    Runs the request through a pluggable ``TTSBackend`` adapter instead of the
    VoiceStudio model directly. A crash-isolated OmniVoice proxy advertises
    ``supports_native_omnivoice_controls`` and receives the same advanced
    controls and per-call seed as the native path; other adapters keep the
    narrower protocol unchanged.
    """
    import torch
    from services.tts_backend import seed_engine_call, speaks_in_default_voice
    try:
        if used_seed is not None:
            torch.manual_seed(used_seed)

        if language and language.lower() == "auto":
            language = None

        gen_kwargs = dict(
            language=language, ref_audio=ref_audio_path, ref_text=ref_text,
            instruct=instruct, num_step=num_step, guidance_scale=guidance_scale,
            speed=speed, denoise=denoise, postprocess_output=postprocess_output,
        )
        if preset_voice:
            gen_kwargs["voice"] = preset_voice
        if emotion_kwargs and (getattr(backend, "supports_emotion", False) or getattr(backend, "emotion_presets", ())):
            gen_kwargs.update(emotion_kwargs)
        if blend_kwargs:
            gen_kwargs.update(blend_kwargs)
        native_proxy = bool(
            getattr(backend, "supports_native_omnivoice_controls", False)
        )
        if native_proxy:
            gen_kwargs.update({
                key: value for key, value in {
                    "t_shift": t_shift,
                    "layer_penalty_factor": layer_penalty_factor,
                    "position_temperature": position_temperature,
                    "class_temperature": class_temperature,
                }.items() if value is not None
            })
        sr = backend.sample_rate

        # Inline [pause Nms] markers (issue #276), SSML-lite tags and the
        # opt-in gaps work for every engine — the silence stitching is model-free.
        from services.chunked_tts import (
            DEFAULT_CROSSFADE_MS, DEFAULT_MAX_CHUNK_CHARS,
            concatenate_audio_chunks, recovering_generate,
            split_text_into_chunks,
        )
        _max_chars = DEFAULT_MAX_CHUNK_CHARS if max_chunk_chars is None else max_chunk_chars
        _xfade_ms = DEFAULT_CROSSFADE_MS if crossfade_ms is None else crossfade_ms
        segments, has_pause, trim_spans = _plan_generate(
            text, joins, effect_preset, duration, _max_chars)

        def render(chunk, length, pace=speed):
            def generate(seed):
                params = {**gen_kwargs, **seed_engine_call(seed, backend), "speed": pace}
                return trace_call("synthesis", backend.generate, chunk, duration=length, **params)

            attempt = recovering_generate(
                generate, used_seed, voice_is_fixed=bool(
                    ref_audio_path or preset_voice or blend_kwargs or speaks_in_default_voice(backend)))
            if review is None:
                return attempt(used_seed)
            return review.render(chunk, sr, None if blend_kwargs else ref_audio_path, used_seed, pace, attempt)

        if has_pause:
            def _gen_span(span_text, chunk_index=None, speed_factor=None):
                span_duration = _span_duration(segments, duration, chunk_index, speed_factor)
                return render(span_text, span_duration, _span_speed(speed, speed_factor))
            audio_out = _render_with_pauses(
                _gen_span, segments, sr, trim_spans=trim_spans,
                max_chunk_chars=_max_chars, crossfade_ms=_xfade_ms, dropped_sink=dropped_sink,
                trim_chunks=bool(joins and joins.trim_engine_silence))
        else:
            # Wave 1.2: sentence-boundary chunking for long text (see
            # _run_inference for the rationale; behavior is identical here).
            text_chunks = split_text_into_chunks(text, _max_chars)
            if len(text_chunks) > 1:
                parts = []
                for chunk_text in text_chunks:
                    parts.append(render(chunk_text, None))
                    _note_generate_progress()
                audio_out = concatenate_audio_chunks(parts, sr, _xfade_ms,
                                                     texts=text_chunks,
                                                     sink=dropped_sink)
            else:
                audio_out = render(text, duration)

        return _apply_effect_chain(
            audio_out, sr, effect_preset,
            skip_mastering=getattr(backend, "applies_own_mastering", False),
            trim_edges=not has_pause and _wants_edge_trim(effect_preset, duration),
        )

    except ValueError as e:
        # Don't wrap validation errors in OOM message
        raise _language_rejection_or(e, backend, language)
    except Exception as e:
        rewritten = _language_rejection_or(e, backend, language)
        if rewritten is not e:
            raise rewritten from e
        _oom_friendly_reraise(e)


# #1257: the language picker offers all 646 languages regardless of engine,
# because MLXAudioBackend.supported_languages() returns ["multi"] on the stated
# assumption that "each engine silently ignores languages it doesn't know".
# That assumption is false — the underlying library raises, and the reporter got
# a bare 400 that recited 23 language codes without saying which engine was
# refusing, or that switching engines was the fix.
# Each signature must be about the LANGUAGE itself. "Unsupported language" as a
# bare prefix also matches "Unsupported language model configuration" — a model
# problem handed engine-switch advice it has no use for (#1257 review) — so the
# looser wordings require the rejected thing to end there or be a code/name.
_LANGUAGE_REJECTION_SIGNATURES = (
    "invalid language code",
    "language not supported",
    "language is not supported",
    "unsupported language code",
)

# Messages that already name the engine and list what it does support; wrapping
# them with generic advice would only repeat the same thing twice.
_SELF_DESCRIBING_LANGUAGE_REJECTIONS = (
    "doesn't support language",
    "does not support language",
)

#: `unsupported language: xx` / `unsupported language 'xx'` — but not
#: `unsupported language model ...`.
_LANGUAGE_REJECTION_RE = re.compile(
    r"unsupported language\s*[:=]|unsupported language\s*['\"]|"
    r"unsupported language\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _classify_language_failure(message: str) -> str:
    """Sort an engine failure message: "self_describing", "generic" or "other"."""
    folded = message.casefold()
    for needle in _SELF_DESCRIBING_LANGUAGE_REJECTIONS:
        if needle in folded:
            return "self_describing"
    for needle in _LANGUAGE_REJECTION_SIGNATURES:
        if needle in folded:
            return "generic"
    return "generic" if _LANGUAGE_REJECTION_RE.search(message) else "other"


def _is_language_rejection(text: str) -> bool:
    """True when an engine failure message is about the language it was handed."""
    return _classify_language_failure(text) != "other"


def _profile_language_rejection_detail(exc: BaseException, language) -> str:
    """Message for a refusal of a language that came from the voice profile."""
    parts = [
        f"This voice profile is saved with the language '{language}', which "
        "the active engine refuses.",
        "Leaving the picker on Auto does not override that, because Auto "
        "falls back to the language stored on the profile.",
        "Either edit the profile and give it a language the engine supports, "
        "select a supported language yourself for this render, or "
        "switch engine in Model Catalogue (the VoiceStudio engine has the "
        "widest language coverage).",
        f"Engine's own message: {exc}",
    ]
    return " ".join(parts)


def _language_rejection_payload(exc, language, *, from_profile):
    """Stable, non-retryable error metadata for both response transports."""
    from core.public_errors import stream_failure
    failure = stream_failure("invalid_request")
    failure["terminal"] = True
    if from_profile:
        failure.update(
            code="profile_language_rejected", language=language,
            detail=_profile_language_rejection_detail(_root_language_error(exc), language),
        )
    return failure


def _language_rejection_http_error(exc, language, *, from_profile) -> HTTPException:
    """Build (not raise) the 400 for a language refusal."""
    root = _root_language_error(exc)
    if not from_profile:
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail={
        "code": "profile_language_rejected",
        "language": language,
        "message": _profile_language_rejection_detail(root, language),
    })


def _language_rejection_or(e: BaseException, backend, language):
    """Return `e`, or a ValueError carrying engine-aware advice (#1257)."""
    if _classify_language_failure(str(e)) != "generic":
        return e
    engine_name = next(
        (n for n in (getattr(backend, "display_name", None),
                     getattr(type(backend), "id", None)) if n),
        type(backend).__name__,
    )
    quoted = f" '{language}'" if language else ""
    friendly = ValueError(
        f"{engine_name} rejected the requested language{quoted}. Engines "
        "each cover their own set of languages: choose one this engine "
        "supports, or switch engine in Model Catalogue (the VoiceStudio "
        "engine has the widest coverage), then regenerate. "
        f"Engine's own message: {e}"
    )
    friendly.engine_language_error = e
    return friendly


def _root_language_error(exc: BaseException) -> BaseException:
    """The engine's original error, unwrapping `_language_rejection_or`."""
    return getattr(exc, "engine_language_error", exc)


def _persist_profile_ref_text(
    profile_id: str, ref_text: str, replace: Optional[str] = None,
    ref_audio_file: Optional[str] = None,
) -> None:
    """Cache an auto-transcribed reference transcript onto its profile row.

    #1032 perf regression: profiles saved without a transcript re-ran a FULL
    ASR model load + transcribe on every /generate (the #308 auto-transcribe
    path). Persisting the first transcript makes subsequent generates read it
    from the row like a user-entered one. The guarded UPDATE only ever fills
    an empty column — it can never overwrite a transcript the user typed or a
    lock wrote — and a failure is logged, never raised (best-effort, same
    contract as the transcribe itself).

    ``replace`` is a cut legacy transcript (#3062) the new one may overwrite;
    it only matches while the row still holds exactly that value.

    The transcript belongs to the clip that was transcribed, so the row must
    still be unlocked and, given ``ref_audio_file``, still point at that clip:
    a lock or an audio replace that lands mid-transcribe (a lock may leave the
    transcript empty, #3062) must not receive the old clip's words."""
    try:
        with db_conn() as conn:
            updated = conn.execute(
                "UPDATE voice_profiles SET ref_text=? "
                "WHERE id=? AND (ref_text IS NULL OR ref_text='' OR ref_text=?) "
                "AND COALESCE(is_locked, 0)=0 "
                "AND (? IS NULL OR ref_audio_path=?)",
                (ref_text, profile_id, replace or "", ref_audio_file, ref_audio_file),
            ).rowcount
        if updated:
            event_bus.emit("profiles", {"action": "updated", "id": profile_id})
    except Exception as e:  # noqa: BLE001 — cache write must not break generate
        logger.warning(
            "could not persist auto-transcribed ref_text onto profile %s: %s",
            log_safe(profile_id), log_safe(e),
        )


_recovery_lock = threading.Lock()
_writing_music: set[str] = set()


def _finished_writing(track_id):
    with _recovery_lock:
        _writing_music.discard(track_id)


async def _finalize_generation(
    audio_tensor, sample_rate, *, text, history_mode, ref_audio_path,
    language, instruct, resolved_profile_id, used_seed, start_time,
    already_marked=False, design_recipe=None, wav_bits=16, include_wav_bytes=False,
    engine_id=None,
):
    """Shared tail of a successful generation: watermark → save WAV →
    history row (self-healing) → retention prune → event emit.

    Used verbatim by both the classic whole-file response path and the
    streaming-preview path (``stream=true``), so the on-disk artifact —
    watermark, filename, history row, retention behavior — is identical
    regardless of how the audio was delivered to the client.

    ``already_marked`` is for audio that arrives provenance-marked: a remote
    worker marks at the tensor stage before it encodes (with ``force=True``,
    so the *requesting* user's preference governs, not the GPU owner's), and
    embedding a second AudioSeal payload over the first degrades detection of
    both. The take users keep carries exactly one whole-take mark either way.

    Returns ``(watermarked_tensor, meta)`` where ``meta`` carries
    ``id`` / ``filename`` / ``duration`` / ``gen_time``.
    """
    # Invisible AudioSeal provenance watermark on the final audio. Embedding
    # was previously only wired into the dub pipeline (dub_generate.py), so
    # plain TTS came out unmarked despite the setting being on — and the same
    # class of gap later bit /v1/audio/speech (#1169), which is why ALL
    # producers now share the mark_synthetic chokepoint. It self-gates on the
    # user's watermark setting + AudioSeal availability and passes the audio
    # through unchanged on any failure, so it never breaks generation.
    # Dispatched to the dedicated watermark pool, not the GPU pool (#1190):
    # AudioSeal embedding is CPU work that holds no VRAM, so occupying a GPU
    # worker with it only delays the next generate on 1-worker hosts.
    if not already_marked:
        from services.watermark import mark_synthetic_async
        audio_tensor = await mark_synthetic_async(
            audio_tensor, sample_rate, context="generate.finalize",
        )
    gen_time = round(time.time() - start_time, 2)

    for _ in range(16):
        audio_id = f"music-take-{uuid.uuid4().hex}" if history_mode == "music" else str(uuid.uuid4())[:8]
        audio_filename = f"{audio_id}.wav"
        audio_path = os.path.join(OUTPUTS_DIR, audio_filename)
        try:
            with _recovery_lock:
                reservation = os.open(audio_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                if history_mode == "music":
                    _writing_music.add(audio_id)
        except FileExistsError:
            continue
        os.close(reservation)
        break
    else:
        raise OSError("Could not reserve a unique recording filename")
    tagged = False

    def _save_take():
        nonlocal tagged
        try:
            save_generation_wav(audio_path, audio_tensor, sample_rate, bits=wav_bits)
            if history_mode == "music":
                from services.music_tags import portable_recipe, read_recipe, staged_wav

                try:
                    data = portable_recipe(read_recipe(instruct), text, used_seed)
                    with staged_wav(Path(audio_path), data) as copy:
                        copy.replace(audio_path)
                    tagged = True
                except Exception:
                    logger.warning("Song tagging failed; keeping the original waveform")
            # Capture before creating the history row: concurrent retention cannot
            # see or remove this take yet. Encoding and disk I/O stay off the loop.
            return Path(audio_path).read_bytes() if include_wav_bytes else None
        except Exception:
            _finished_writing(audio_id)
            Path(audio_path).unlink(missing_ok=True)
            raise

    saving = asyncio.create_task(asyncio.to_thread(_save_take))
    try:
        response_bytes = await asyncio.shield(saving)
    except asyncio.CancelledError:
        # Cancelling an await cannot stop its writer thread. Wait for that
        # thread before removing the unpublished take, including repeated
        # cancellation from disconnect/shutdown, so it cannot recreate the WAV.
        while not saving.done():
            try:
                await asyncio.shield(saving)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            saving.result()
        except Exception:
            pass  # Preserve cancellation if the interrupted write also failed.
        _finished_writing(audio_id)
        Path(audio_path).unlink(missing_ok=True)
        raise

    audio_dur = round(audio_tensor.shape[-1] / sample_rate, 2)

    # #710: the clip is already generated and saved above. A history-write
    # failure — e.g. "no such table: generation_history" on a DB that missed
    # schema init — must NOT 500 the user's generation. Self-heal the schema
    # once and retry; if it still fails, log and return the audio anyway.
    take_mode = history_mode or ("clone" if ref_audio_path else "design")
    if take_mode != "design":
        design_recipe = None

    # The whole text, not a prefix: a take can become a voice whose reference
    # transcript is this text, and a cut one ends in words the take never
    # finishes, which OmniVoice then speaks at every chunk seam (#3062).
    recorded = False

    def _write_history():
        nonlocal recorded
        with db_conn() as conn:
            conn.execute(
                "INSERT INTO generation_history (id, text, mode, language, instruct, profile_id, audio_path, duration_seconds, generation_time, seed, design_recipe, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (audio_id, text, take_mode,
                 language or "Auto", instruct or "", resolved_profile_id,
                 audio_filename, audio_dur, gen_time, used_seed, design_recipe, time.time())
            )
        recorded = True

    try:
        _write_history()
    except sqlite3.OperationalError as e:
        logger.warning("generation history write failed (%s); healing schema + retrying", e)
        try:
            ensure_schema()
            _write_history()
        except Exception as e2:
            logger.warning("history write still failed after schema heal; returning audio anyway: %s", e2)
    except Exception as e:
        logger.warning("generation history write failed; returning audio anyway: %s", e)
    wav_only = take_mode == "music" and (not recorded or not tagged)
    original_id = audio_id
    if wav_only and tagged:
        # A recovery filename persists across restarts. Never infer eligibility
        # from an ordinary WAV left behind by a deleted history entry.
        recovery_id = f"music-recovery-{uuid.uuid4().hex}"
        recovery_name = recovery_id + ".wav"
        try:
            with _recovery_lock:
                os.replace(audio_path, os.path.join(OUTPUTS_DIR, recovery_name))
            audio_id, audio_filename = recovery_id, recovery_name
            wav_only = False
        except OSError:
            logger.warning("Recovery publication failed; keeping original WAV download")
    _finished_writing(original_id)
    # Retention cap: without it, takes (rows + WAVs in OUTPUTS_DIR) grow
    # unbounded forever. Best-effort — a prune failure must never affect
    # the generation that just succeeded.
    try:
        _prune_history_over_cap(keep_id=audio_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("history retention prune failed (non-fatal): %s", e)
    event_bus.emit("generation_history", {"action": "created", "id": audio_id})

    # Opt-in analytics (core/analytics.py): no-op unless the user turned it on.
    # Metadata only — text_length is the LENGTH of the text, never the text; the
    # allowlist in analytics.sanitize_properties() enforces that regardless.
    try:
        from core.analytics import capture as _ph

        _ph("speech_generated", {
            "mode": history_mode,
            "feature": history_mode if history_mode in ("convert", "sfx", "music") else ("clone" if ref_audio_path else "design"),
            "action": "generate",
            "outcome": "complete",
            **({"engine_id": engine_id} if engine_id else {}),
            "language": language or "auto",
            "duration_seconds": audio_dur,
            "gen_time_seconds": gen_time,
            "text_length": len(text or ""),          # the LENGTH. never the text.
            "has_profile": bool(resolved_profile_id),
        })
    except Exception:  # noqa: BLE001 — analytics may never break a generation…
        # …but it must not fail SILENTLY either: a typo'd variable here would
        # otherwise mean the event simply never fires and nobody ever knows.
        logger.warning("analytics: speech_generated capture failed", exc_info=True)

    return audio_tensor, {
        "id": audio_id,
        "filename": audio_filename,
        "duration": audio_dur,
        "gen_time": gen_time,
        **({"wav_only": True} if wav_only else {}),
        **({"_wav_bytes": response_bytes} if include_wav_bytes else {}),
    }


def _pcm16_b64(wav_tensor) -> str:
    """Mono 16-bit little-endian PCM, base64-encoded — the streaming-preview
    wire format (same conversion as /ws/tts). N-D tensors take channel 0."""
    import base64

    from services.audio_io import pcm16_mono

    return base64.b64encode(pcm16_mono(wav_tensor).numpy().tobytes()).decode("ascii")


def _apply_routing_headers(headers, engine_notice):
    """Attach the local engine-routing notice to a response."""
    if not engine_notice:
        return headers
    from services.engine_routing import header_safe_reason
    headers["X-OmniVoice-Routing"] = engine_notice[0]
    safe = header_safe_reason(engine_notice[1]) if engine_notice[1] else ""
    if safe:
        headers["X-OmniVoice-Routing-Reason"] = safe
    return headers

@router.get("/generate/budget")
def generate_budget(engine: Optional[str] = None):
    """Active generate budgets, so the UI's backstop follows operator overrides.

    ``engine`` (default: the active engine) selects the local route the
    CPU-ceiling hint is reported for."""
    from services.model_manager import generate_budget_s

    return generate_budget_s(engine)


def _parse_emotion_vector(raw: Optional[str]) -> Optional[list[float]]:
    """Validate IndexTTS2's eight-dimensional emotion vector at the API boundary.

    The engine expects [happy, angry, sad, afraid, disgusted, melancholic,
    surprised, calm], each 0..1. Validate before loading any models so a
    malformed request does not occupy GPU memory.
    """
    if raw is None or not raw.strip():
        return None
    import json
    import math

    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="Emotion vector must be a JSON array of eight numbers."
        ) from exc
    if not isinstance(value, list) or len(value) != 8:
        raise HTTPException(
            status_code=422, detail="Emotion vector must contain exactly eight values."
        )
    if any(
        isinstance(item, bool)
        or not isinstance(item, (int, float))
        # Compare integer bounds *before* converting to a float: a valid
        # 400-digit JSON integer exceeds float's range and math.isfinite()
        # would otherwise raise OverflowError (500 instead of HTTP 422).
        or not 0 <= item <= 1
        or not math.isfinite(item)
        for item in value
    ):
        raise HTTPException(
            status_code=422, detail="Each emotion vector value must be a number from 0 to 1."
        )
    return [float(item) for item in value]


@router.post("/generate", dependencies=[Depends(require_consumer)])
async def generate_speech(
    text: str = Form(...),
    language: Optional[str] = Form(None),
    ref_audio: Optional[UploadFile] = File(None),
    ref_text: Optional[str] = Form(None),
    instruct: Optional[str] = Form(None),
    # Voice Design draft (JSON: description + picks) kept with a design take for
    # reopening it later. Validated and re-derived server-side; never used to synthesise.
    design_recipe: Optional[str] = Form(None),
    duration: Optional[float] = Form(None),
    num_step: Optional[int] = Form(None),
    guidance_scale: float = Form(2.0),
    speed: float = Form(1.0),
    t_shift: Optional[float] = Form(None),
    denoise: bool = Form(True),
    postprocess_output: Optional[bool] = Form(None),
    layer_penalty_factor: Optional[float] = Form(None),
    position_temperature: Optional[float] = Form(None),
    class_temperature: Optional[float] = Form(None),
    # IndexTTS2 cloning: emotion timbre is independent of the speaker reference.
    # Optional; existing engines and requests retain their previous behavior.
    emo_profile_id: Optional[str] = Form(None, max_length=128),
    emo_text: Optional[str] = Form(None, max_length=500),
    emo_alpha: Optional[float] = Form(None, ge=0.0, le=1.0),
    emo_vector: Optional[str] = Form(None),
    # #3422: a Stories line's [emotion:] direction (previews and stems), applied
    # exactly as the full render applies it; ignored by engines without emotion.
    emotion: Optional[str] = Form(None, max_length=200),
    profile_id: Optional[str] = Form(None),
    blend_profile_id: Optional[str] = Form(None, max_length=128),
    blend_weight: Optional[float] = Form(None, gt=0, lt=1),
    seed: Optional[int] = Form(None),
    effect_preset: str = Form("broadcast"),
    wav_bits: Literal["16", "24", "32"] = Form("16"),
    engine: Optional[str] = Form(None),
    # #2938: one of the engine's built-in voices (``preset_voices`` in the engine
    # list). Only for engines that ship presets and no cloning reference.
    preset_voice: Optional[str] = Form(None),
    caramel_best_of: int = Form(4, ge=1, le=4),
    caramel_schedule: Literal["cosine125_180", "cosine130_185", "linear120_185", "flat125"] = Form("cosine125_180"),
    # Wave 1.2 — unlimited-length generation: long text is split at sentence
    # boundaries and crossfaded. 0 disables chunking (whole text to engine).
    max_chunk_chars: int = Form(800, ge=0),
    crossfade_ms: int = Form(50, ge=0, le=1000),
    # Optional silence at blank lines, and per-chunk engine-padding trim — the Audiobook join controls
    # for one-shot generation. All off by default: renders are unchanged.
    paragraph_gap_ms: int = Form(0, ge=0, le=5000),
    trim_engine_silence: bool = Form(False),
    # Expressive-TTS Spec 01: apply the user pronunciation dictionary + inline
    # [[…]] overrides to the text before synthesis. Default ON; the
    # OMNIVOICE_PRONUNCIATION env var can disable it for power users. Omitting it
    # with an empty dictionary is byte-identical to legacy behavior.
    pronounce: bool = Form(True),
    spell_initialisms: bool = Form(False),
    # Streaming preview: when true, the response is application/x-ndjson —
    # one JSON event per line ("start" → N × "chunk" (base64 PCM16 preview of
    # each text chunk, playable the moment it arrives) → "done" with the saved
    # take's metadata, or "error"). The final WAV on disk (watermark, history
    # row, retention) is produced by the exact same finalize path as the
    # classic flow, so streaming is purely a delivery channel — engine-agnostic
    # (text-level chunking, no per-engine token streaming).
    stream: bool = Form(False),
    verify_speech: bool = Form(False),
    request: Request = None,
):
    """Generate a voice take through the selected TTS engine.

    Validate engine-specific emotion conditioning before loading models,
    resolve saved voice references, and send the same controls through
    classic WAV and streaming generation.
    """
    if stream and verify_speech is True:
        raise HTTPException(status_code=422, detail="Speech review requires whole-file generation.")
    # #502: NFC-normalize the input text so decomposed (NFD) diacritics — common
    # in pasted Vietnamese and other Latin-with-marks text — are composed to the
    # single codepoints the tokenizer/model expect, instead of base-letter +
    # combining-mark sequences that render as distorted/garbled speech. NFC is a
    # no-op for already-composed text; mirrors the duration estimator
    # (utils/duration.py) so the estimate and the synthesis see the same text.
    import unicodedata
    text = unicodedata.normalize("NFC", text)

    from services.generate_markup import JoinOptions, plan_spans

    joins = JoinOptions(paragraph_gap_ms, trim_engine_silence)
    try:
        # Refuse an over-long silence budget before any model or GPU work.
        plan_spans(text, joins)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # ── Engine resolution (issue #312) ──────────────────────────────────────
    # The request runs on the engine selected in Settings (POST /engines/select,
    # env var OMNIVOICE_TTS_BACKEND wins), or an explicit per-request `engine`
    # override — same pattern as /ws/tts's `engine` field and /v1/audio/speech's
    # `model`. Omitting both keeps the historical default (VoiceStudio), so
    # existing API consumers see no change.
    from services.tts_backend import (
        OmniVoiceBackend, _mask_hf_tokens, active_backend_id, get_backend_class,
    )

    from services.omnivoice_runner import effective_engine_id

    # With the MLX runner chosen, `omnivoice` is served by `omnivoice-mlx`
    # (no-op for any other id and for the default PyTorch runner).
    engine_id = effective_engine_id(engine or active_backend_id())
    from services.performance_profiles import tts_defaults

    sampling_defaults = tts_defaults(engine_id)
    try:
        backend_cls = get_backend_class(engine_id)
        from core.api_activity import update_current
        update_current(stage="queued", engine=backend_cls.id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown TTS engine: {engine_id!r}. "
                "See GET /engines/tts for the list of valid engine ids."
            ),
        )
    if num_step is None:
        num_step = sampling_defaults.get("num_step", 16)
    if postprocess_output is None:
        postprocess_output = sampling_defaults.get("postprocess_output", True)
    # Validate expressive controls before model loads or GPU routing. A
    # request must not silently lose emotion when switching to an engine
    # without this capability, or send conflicting emotion sources.
    import math

    emo_profile_id = emo_profile_id if isinstance(emo_profile_id, str) else None
    emotion_vector = _parse_emotion_vector(emo_vector)
    emotion_text = (emo_text or "").strip() or None
    if emo_alpha is not None and not math.isfinite(emo_alpha):
        raise HTTPException(status_code=422, detail="Emotion strength must be finite.")
    if emo_profile_id and (emotion_text or emotion_vector is not None or (emotion or "").strip()):
        raise HTTPException(status_code=422, detail="Choose a single emotion source.")
    if emotion_text and emotion_vector is not None:
        raise HTTPException(
            status_code=422, detail="Choose an emotion description OR an emotion vector."
        )
    # A line's emotion (#3422) takes the strength just as a description does.
    if emo_alpha is not None and not (emotion_text or emo_profile_id or (emotion or "").strip()):
        raise HTTPException(
            status_code=422, detail="Emotion strength requires a description or recording."
        )
    if (emo_profile_id or emotion_text or emotion_vector is not None) and not getattr(
        backend_cls, "supports_emotion", False
    ):
        raise HTTPException(
            status_code=422,
            detail=f"{engine_id} does not support emotion controls. Choose IndexTTS2.",
        )
    emotion_kwargs = {}
    if engine_id == "caramel-2":
        if emotion and emotion.strip() and emotion.strip().lower() not in backend_cls.emotion_presets:
            raise HTTPException(status_code=422, detail="Unknown Caramel-2 tone.")
        if not 2 <= num_step <= 64:
            raise HTTPException(status_code=422, detail="Caramel-2 requires 2 to 64 steps.")
        emotion_kwargs.update(best_of=caramel_best_of, schedule=caramel_schedule)
    if emo_profile_id:
        with db_conn() as conn:
            source = conn.execute(
                "SELECT is_locked, locked_audio_path, ref_audio_path FROM voice_profiles WHERE id=?",
                (emo_profile_id,),
            ).fetchone()
        clip = None
        if source:
            locked = source["is_locked"] and source["locked_audio_path"]
            clip = contained_join(VOICES_DIR, locked or source["ref_audio_path"])
        if not clip or not os.path.isfile(clip):
            raise HTTPException(status_code=422, detail="Choose a saved voice with a recording.")
        emotion_kwargs["emo_audio"] = clip
        if emo_alpha is not None:
            emotion_kwargs["emo_alpha"] = emo_alpha
    elif emotion_vector is not None:
        emotion_kwargs["emo_vector"] = emotion_vector
    elif emotion_text:
        emotion_kwargs["emo_text"] = emotion_text
        if emo_alpha is not None:
            emotion_kwargs["emo_alpha"] = emo_alpha

    blend_kwargs = {}
    if isinstance(blend_profile_id, str) and blend_profile_id:
        if engine_id != "qwen3-tts" or not getattr(backend_cls, "supports_cloning", False):
            raise HTTPException(status_code=422, detail="Voice blending requires Qwen3-TTS Base.")
        if not profile_id or profile_id == blend_profile_id or ref_audio is not None:
            raise HTTPException(status_code=422, detail="Choose two different saved voices.")
        if not isinstance(blend_weight, (float, int)) or not math.isfinite(blend_weight) or not 0 < blend_weight < 1:
            raise HTTPException(status_code=422, detail="Voice blend strength must be between zero and one.")
        with db_conn() as conn:
            rows = [conn.execute(
                "SELECT is_locked, locked_audio_path, ref_audio_path FROM voice_profiles WHERE id=?", (key,),
            ).fetchone() for key in (profile_id, blend_profile_id)]
        paths = []
        for row in rows:
            path = contained_join(VOICES_DIR, (row["locked_audio_path"] if row["is_locked"] else None)
                                  or row["ref_audio_path"]) if row else None
            if not path or not os.path.isfile(path):
                raise HTTPException(status_code=422, detail="Both saved voices need a recording.")
            paths.append(path)
        blend_kwargs = {"blend_ref_audio": paths[1], "blend_weight": float(blend_weight)}
    elif isinstance(blend_weight, (float, int)):
        raise HTTPException(status_code=422, detail="Choose a second saved voice to blend.")

    # Before any routing, eviction or load, and for remote renders too: the
    # licence is accepted by the user asking for the audio. Raises the 403.
    from services.tts_backend import ensure_engine_licence
    ensure_engine_licence(backend_cls)

    if profile_id:
        with db_conn() as conn:
            if conn.execute(
                "SELECT 1 FROM voice_profiles WHERE id=?", (profile_id,)
            ).fetchone() is None:
                raise _voice_missing()

    # A design request on an engine that needs a reference clip would only
    # fail inside the engine, after a model load, and a reference on an
    # engine that can't clone would be silently dropped. Say so before any work.
    _refused = _conditioning_refusal(
        backend_cls, profile_id=profile_id, has_ref_audio=ref_audio is not None,
        instruct=instruct, seed=seed, design_recipe=design_recipe,
    )
    if _refused:
        raise HTTPException(status_code=422, detail=_refused)

    # Crash forensics (#1164): a generate is exactly the kind of work an OOM
    # kill lands on — record it (engine id only, never the text) so an
    # unclean death is attributable by the next run. Throttled + never raises.
    from core.run_sentinel import touch_activity
    touch_activity("generate", engine_id)

    _model = None
    _backend = None
    _engine_min_vram_gb = getattr(backend_cls, "min_vram_gb", 0.0)
    _routing_notice = None
    _routing = {"effective_device": None}
    _routing_hardware_family = None
    _routing_vram_gb = None

    # Single-active-engine memory discipline: hand back any OTHER resident
    # TTS engine's model before loading this one, so switching engines (or
    # a per-request engine= override, which bypasses /engines/select
    # entirely) doesn't stack two multi-GB models in memory — the
    # accumulation behind the 16 GB-Mac OOM deaths. No-op when nothing else
    # is resident, so steady-state single-engine use pays nothing. Opt out:
    # OMNIVOICE_SINGLE_ENGINE_RESIDENT=0.
    from services.engine_memory import evict_other_tts_engines
    await evict_other_tts_engines(engine_id)

    # Non-blocking breadcrumb: if free memory is already low before this
    # load, log it. A later OOM kill (the 16 GB-Mac class) then has a trail
    # pointing at the load that tipped it, instead of a silent process
    # death. Never blocks — the OS can reclaim cache, and a hard refuse
    # would brick legitimate loads.
    try:
        from services.memory_budget import log_if_low

        log_if_low(f"TTS load ({engine_id})")
    except Exception:
        pass

    # VRAM eviction runs in get_model()'s warm-return path now, so every
    # native TTS generate (this route, WS TTS, dub, batch, audiobook) is
    # covered.
    if backend_cls is OmniVoiceBackend:
        # VoiceStudio keeps its native path: it carries the full advanced
        # parameter surface (t_shift, layer/position/class controls) that
        # the generic adapter protocol doesn't. Byte-identical behavior.
        _model = await get_model()
    else:
        try:
            ok, msg = await asyncio.to_thread(backend_cls.is_available)
        except Exception as exc:
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        if not ok:
            raise HTTPException(
                status_code=400,
                detail=f"TTS engine '{engine_id}' is not available: {_mask_hf_tokens(msg)}",
            )
        # Reuse the per-process instance cache shared with the engine
        # health-check route so weights load once, not per request.
        from api.routers.engines import _get_engine_instance
        _backend = _get_engine_instance(backend_cls)

    preset_voice = (preset_voice or "").strip() or None
    if preset_voice:
        from services.tts_backend import preset_voices_of
        _presets = preset_voices_of(backend_cls)
        if getattr(backend_cls, "id", None) == "mlx-audio":
            # Per selected model, as /engines lists them (#4344).
            _presets = backend_cls().active_preset_voices()
        if not _presets:
            preset_voice = None  # engine has no presets: ignore, like other engine-specific fields
        elif preset_voice not in _presets:
            # An engine can list hundreds of speakers; show the first few.
            shown = ", ".join(_presets[:40]) + (", …" if len(_presets) > 40 else "")
            raise HTTPException(
                status_code=422,
                detail=f"Unknown preset voice {preset_voice!r}. Valid: {shown}",
            )

    # ── Routing gate (#21 — no silent CPU fallback). Computed ONCE per
    # request (host caps are constant; the per-request engine= override
    # bypasses the /engines/select gate, so this is the only place it's
    # enforced for synth).
    from core.device_caps import detect_host_caps
    from services.engine_routing import (
        routing_notice,
        runtime_compute_profile_async,
    )
    _routing = await runtime_compute_profile_async(
        backend_cls, detect_host_caps()
    )
    _engine_min_vram_gb = _routing["min_vram_gb"]
    _routing_hardware_family = _routing.get("runtime_hardware_family")
    _routing_vram_gb = _routing.get("runtime_vram_gb")
    if _routing["routing_status"] == "unavailable":
        # The engine needs an accelerator this host lacks and has no CPU path.
        raise HTTPException(status_code=400, detail=_routing["routing_reason"])
    _routing_notice = routing_notice(_routing)  # (status, reason) or None

    # ── #1033/#1037: warm the engine under the LOAD budget, not the generate
    # budget. A cold adapter lazily loads (and possibly downloads multi-GB
    # weights) inside generate(), so a fresh install's first request burned
    # its whole OMNIVOICE_GENERATE_TIMEOUT_S window on the download and died
    # with a misleading "too heavy for the available compute" 503 (#1014
    # measured it: 0% GPU util for the full 300s). Model loading gets its own,
    # larger budget (OMNIVOICE_MODEL_LOAD_TIMEOUT, default 1200s) — the same
    # split get_model() already has for the native engine. Once warm, this is
    # a no-op per request.
    if _backend is not None:
        from services import gpu_gateway
        try:
            # A folder of Sherpa-ONNX models loads the one the voice names.
            await gpu_gateway.prewarm(
                backend=_backend, engine=engine_id,
                executor=_broker_executor_for(_backend),
                request={"voice": preset_voice, "language": language}
                if engine_id == "sherpa-onnx" else None,
            )
        # Builtin TimeoutError base, not GpuJobTimeoutError — reload-proof
        # class identity (see the twin catch in openai_compat.py).
        except (TimeoutError, gpu_gateway.ModelLoadTimeout) as exc:
            logger.warning("engine load exceeded the model-load budget: %s", exc)
            raise HTTPException(
                status_code=503,
                detail=(
                    f"TTS engine '{engine_id}' did not finish loading within its "
                    f"model-load budget — on a first run this usually means the "
                    f"weight download is slow or stalled (check the engine's Weights list in Model Catalogue "
                    f"for progress), not that generation failed. Retry once the "
                    f"model shows as installed."
                ),
                headers={"Retry-After": "30", "X-OmniVoice-Retryable": "true"},
            ) from exc
        except HTTPException:
            raise
        # #2298: everything else the load can raise. A JSONResponse rather than
        # an HTTPException because the classified `hint` / `docs_topic` are
        # top-level keys the client already reads off a failure body, and
        # HTTPException would bury them under `detail`. The global 500 handler
        # produced exactly this shape — the only thing that changes is that the
        # reply now names the engine and the model load, and arrives as a 503
        # the client can treat as retryable instead of a crash.
        except Exception as exc:
            if type(exc).__name__ == "ModelLoadInterruptedByShutdown":
                raise
            from core import diagnostic_reports
            from core.public_errors import model_load_failure

            logger.error("engine model load failed")
            return JSONResponse(
                status_code=503,
                content=model_load_failure(engine_id, exc),
                headers={
                    "Retry-After": "30", "X-OmniVoice-Retryable": "true",
                    **diagnostic_reports.handled_headers(exc),
                },
            )

    ref_audio_path = None
    cleanup_ref = False
    ref_lease = None
    used_seed = seed
    resolved_profile_id = None
    # True when `language` was filled from the selected profile (not the request).
    language_from_profile = False
    history_mode = None  # profile.kind when a profile drives; else inferred at insert
    # Malformed or absent recipes become NULL; they never fail the take.
    stored_design_recipe = _design_recipe_json(design_recipe)
    # #1032: profile id to persist an auto-transcribed reference transcript to.
    # Set only for a plain (unlocked) clone profile whose stored ref_text is
    # empty — the case where every /generate re-ran a full ASR model load +
    # transcribe of the same clip. Locked profiles are excluded (their ref
    # audio is the locked take, and unlocking would leave a mismatched
    # transcript paired with the original reference); design profiles are
    # excluded (a re-render replaces the sample, stranding a stale transcript).
    persist_ref_text_profile_id = None
    persist_replace_ref_text = None
    persist_ref_audio_file = None
    # A transcript the caller sent, before a profile fills in its stored one:
    # an explicit transcript on an over-long clip gets the actionable 400
    # below instead of being silently dropped at the engine boundary (#2281).
    request_ref_text = strip_script_markup(ref_text)

    if profile_id:
        with db_conn() as conn:
            row = conn.execute("SELECT * FROM voice_profiles WHERE id=?", (profile_id,)).fetchone()
        if row is None:  # deleted while the model loaded
            raise _voice_missing()
        # Shared with POST /convert — see _resolve_profile_conditioning
        # for the resolution rules (kind-authoritative, lock wins, #533
        # language fill, #1032 transcript-cache signal).
        _cond = _resolve_profile_conditioning(
            row, ref_text=ref_text, instruct=instruct, seed=used_seed,
            language=language, engine_id=engine_id,
        )
        # An edited design is a new voice, not a take of this profile.
        resolved_profile_id = None if _cond["diverged"] else profile_id
        history_mode = _cond["kind"]
        ref_audio_path = _cond["ref_audio_path"]
        ref_text = _cond["ref_text"]
        instruct = _cond["instruct"]
        used_seed = _cond["seed"]
        language = _cond["language"]
        language_from_profile = _cond["language_from_profile"]
        if _cond["persist_ref_text"]:
            persist_ref_text_profile_id = profile_id
            persist_replace_ref_text = _cond.get("replace_ref_text")
            persist_ref_audio_file = _cond.get("ref_audio_file")
    elif ref_audio is not None:
        try:
            suffix = _ref_upload_suffix(ref_audio.filename)
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
                await copy_upload(ref_audio, f)
                ref_audio_path = f.name
                cleanup_ref = True
                ref_lease = _TempReferenceLease(ref_audio_path)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
    try:
        if blend_kwargs:
            # A blended take becomes its own voice and may be saved as a profile.
            resolved_profile_id = None
            history_mode = "clone"
            if ref_audio_path != paths[0]:
                raise HTTPException(status_code=422, detail="A saved voice changed. Generate the blend again.")
        if blend_kwargs or emotion_kwargs.get("emo_audio"):
            from core.voice_leases import VoiceFileLease

            saved_lease = VoiceFileLease()
            references = (ref_audio_path, blend_kwargs.get("blend_ref_audio"), emotion_kwargs.get("emo_audio"))
            # An uploaded speaker reference can coexist with a saved performance.
            # Its cleanup and release of saved recordings share the same worker lifetime.
            upload = ref_lease.path if ref_lease else None
            ref_lease = _TempReferenceLease(upload, on_cleanup=saved_lease.release)
            cleanup_ref = True
            for reference in references:
                if not reference or reference == upload:
                    continue
                saved_lease.hold(reference)
                if not os.path.isfile(reference):
                    raise HTTPException(status_code=422, detail="A saved recording changed. Generate again.")
        # Script markup is never spoken, so it is never part of a transcript (#3062).
        ref_text = strip_script_markup(ref_text) or None
        # After the profile settles the voice's instruct, so a direction engine adds
        # the emotion to it, as the render does.
        if emotion and emotion.strip():
            from services.expression import apply_span_emotion
            instruct = apply_span_emotion(backend_cls, emotion_kwargs, instruct,
                                          emotion.strip(), emo_alpha)

        # #2281: an engine that picks the best passage of a long clip itself
        # (OmniVoice) cannot align a whole-clip transcript. A transcript typed on
        # this request gets the actionable error before any work starts; a missing
        # one is left missing, because transcribing the full clip here produced
        # exactly the transcript the engine then rejected — and persisted it.
        ref_picks_own_passage = False
        if ref_audio_path:
            from services.tts_backend import reference_duration_s

            _ref_max = getattr(backend_cls, "max_ref_seconds", None)
            if getattr(backend_cls, "ref_strategy", None) == "best_window" and _ref_max:
                # Off the event loop: non-WAV clips decode through ffmpeg.
                _ref_seconds = await asyncio.to_thread(reference_duration_s, ref_audio_path)
                ref_picks_own_passage = _ref_seconds is not None and _ref_seconds > _ref_max
                if ref_picks_own_passage and request_ref_text:
                    from omnivoice.utils.audio import clone_ref_transcript_too_long_message

                    raise HTTPException(
                        status_code=400,
                        detail=clone_ref_transcript_too_long_message(_ref_seconds),
                    )

        # #308: a transcript-less reference is transcribed with the active ASR
        # backend (whisperx / faster-whisper / mlx-whisper) instead of the model's
        # built-in transformers pipeline, which cannot load whisper-large-v3-turbo
        # on transformers 5.3. On failure ref_text stays None and the model's
        # installed-only fallback can try without downloading another ASR model.
        if ref_audio_path and not ref_text and not ref_picks_own_passage and not blend_kwargs:
            from services.asr_backend import transcribe_reference
            # Same #730 hang risk as any whisperx transcribe — bound + reset the pool
            # so a wedged reference transcribe can't brick the backend. This path is
            # best-effort (transcribe_reference returns None on failure → the model's
            # built-in ASR fallback), so a timeout degrades to None rather than
            # failing the whole generate.
            try:
                ref_text = await _run_with_reference_lease(
                    ref_lease,
                    lambda release: run_on_gpu_pool_guarded(
                        functools.partial(transcribe_reference, ref_audio_path),
                        what="Reference transcribe",
                        # Floor budget (#1190): a reference clip is seconds of audio,
                        # so the length-scaled bonus never applies — but the timeout is
                        # explicit here too, so no dispatch relies on a hidden default.
                        timeout=_generate_timeout_s(
                            "", execution_device=_routing["effective_device"]
                        ),
                        on_abandon=release,
                    )
                )
            # TimeoutError covers both the execution bound and pool saturation:
            # this path is best-effort either way.
            except TimeoutError as e:
                logger.warning("reference transcribe hung (%s); using model ASR fallback", e)
                ref_text = None
            # #1032: cache the transcript onto its clone profile so the ASR model
            # load + transcribe above happens once per profile, not per generate.
            # Only fills an empty column — a user-entered transcript always wins.
            if ref_text and persist_ref_text_profile_id:
                _persist_profile_ref_text(
                    persist_ref_text_profile_id, ref_text, replace=persist_replace_ref_text,
                    ref_audio_file=persist_ref_audio_file,
                )

        # #2764: choosing the best 15 s window of a long reference runs the
        # installed recognizer over several windows — minutes on a CPU. Inside the
        # engine call that time was billed to the generate budget and the job was
        # abandoned ("exceeded 300s") before synthesis began. Do it here, on its own
        # floor-scaled budget; the engine then recalls the remembered choice. Best
        # effort: a timeout leaves the engine to rank inline exactly as before.
        if ref_audio_path and ref_picks_own_passage and backend_cls is OmniVoiceBackend:
            from services.tts_backend import prepare_reference_passage

            try:
                from omnivoice.utils.audio import CLONE_REF_MAX_WINDOWS

                await _run_with_reference_lease(
                    ref_lease,
                    lambda release: run_on_gpu_pool_guarded(
                        functools.partial(prepare_reference_passage, ref_audio_path),
                        what="Reference passage selection",
                        timeout=CLONE_REF_MAX_WINDOWS * _generate_timeout_s(
                            "", execution_device=_routing["effective_device"]
                        ),
                        on_abandon=release,
                    )
                )
            except TimeoutError as e:
                logger.warning("reference passage selection hung (%s); engine will rank inline", e)

        # #526: materialize a concrete seed when none was supplied (and no profile
        # pinned one) so the take is reproducible and we can hand it back via the
        # X-Seed header for the "keep this seed" control. An explicit request seed
        # or a profile's stored seed still wins — used_seed is only filled when it
        # is still None here, never overwritten.
        if used_seed is None:
            used_seed = random.randint(0, 2**31 - 1)

        # Auto is a UI/API choice, not a language token for engines.
        if isinstance(language, str) and language.strip().lower() == "auto":
            language = None

        # Resolve the final language and voice first; prepare spoken text once
        # before native/streaming inference and chunking. Inline choices remain
        # active even when the request disables saved dictionary entries.
        from services.pronunciation import prepare_speech_text, transcript_of
        prepared = await asyncio.to_thread(
            prepare_speech_text, text, language, profile_id=resolved_profile_id,
            dictionary=pronounce and pronunciation_enabled(),
            **({"spell_initialisms": True} if spell_initialisms is True else {}),
            engine=backend_cls,
        )
        # The engine input may hold phoneme markup; history keeps the words.
        text, history_text = str(prepared), transcript_of(prepared)
        # Respellings can add blank lines: re-check the silence budget on the
        # text the engine will get, so an over-long plan is a 400, not a 500.
        try:
            plan_spans(text, joins)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
    except BaseException:
        # Request preparation precedes both render cleanup scopes. Abandoned
        # readers keep their own lease token until their worker drains.
        if cleanup_ref and ref_lease is not None:
            ref_lease.finish_request()
        raise

    start_time = time.time()

    from services import gpu_gateway

    # ── Streaming preview (feat: streaming-tts-preview) ─────────────────────
    # Long scripts used to mean staring at a spinner until the ENTIRE render
    # finished. With stream=true the existing text chunks (the Wave 1.2
    # sentence-boundary splitter — unchanged) are synthesized sequentially and
    # each chunk's audio is yielded the moment it's rendered, so playback can
    # begin after the first chunk. The final file is then assembled through
    # the SAME concat → effect-chain → watermark → save → history pipeline as
    # the classic path, so the on-disk take is identical to a non-streamed
    # one that was split the same way (long streamed text starts with shorter
    # pieces, see split_text_for_streaming). [pause]-marker inputs and single-chunk (short) texts keep their
    # unchanged single-shot pipeline and stream as one chunk (that pipeline
    # still splits each long [pause] span into sentence chunks). All prep above
    # (engine warm under the #1039 model-load budget, routing gate, profile /
    # seed / normalization) already ran, so per-chunk jobs spend the generate
    # budget on generation only — and each chunk gets its own budget, so a
    # long script can't time out merely for being long.
    if stream:
        from services.chunked_tts import split_text_for_streaming, split_text_into_chunks
        from services.tts_backend import speaks_in_default_voice

        _segments, _has_pause, _ = _plan_generate(text, joins, effect_preset, duration)
        # Short first pieces start playback sooner. Not for a voice that only its
        # seed defines (more pieces, more drift) nor for a take that must fill an
        # explicit duration, which only an unsplit text can.
        _voice_is_fixed = bool(ref_audio_path or preset_voice or blend_kwargs or (
            _backend is not None and speaks_in_default_voice(_backend)))
        _split = (split_text_for_streaming
                  if duration is None and _voice_is_fixed
                  else split_text_into_chunks)
        _text_chunks = [] if _has_pause else _split(text, max_chunk_chars)
        # #1330 — see the non-streaming path: chunks the engine rendered to
        # nothing land here so the stream can say the take is missing text
        # instead of quietly handing back a short one.
        _dropped_sink: list = []

        def _render_stream_chunk(i: int, chunk_text: str):
            """One text chunk → (raw engine tensor, preview-DSP tensor, sr).

            Runs on the GPU pool. Mirrors ONE iteration of the multi-chunk
            loop in _run_inference/_run_backend_inference exactly (the take's
            seed, same generate kwargs), so concatenating the
            raw parts afterwards reproduces the non-streaming output. The
            preview copy gets the same effect chain the final file will get,
            so what the user hears mid-stream matches the saved take.
            """
            from services.chunked_tts import next_seed, retry_empty_take
            from services.tts_backend import seed_engine_call

            def synthesize(seed):
                seed_kwargs = seed_engine_call(seed, _backend)
                if _backend is not None:
                    _lang = None if (language and language.lower() == "auto") else language
                    return trace_call("synthesis", _backend.generate,
                        chunk_text, duration=None, language=_lang,
                        ref_audio=ref_audio_path, ref_text=ref_text,
                        instruct=instruct, num_step=num_step,
                        guidance_scale=guidance_scale, speed=speed,
                        denoise=denoise, postprocess_output=postprocess_output,
                        **({"voice": preset_voice} if preset_voice else {}),
                        **emotion_kwargs,
                        **blend_kwargs,
                        **({
                            key: value for key, value in {
                                "t_shift": t_shift,
                                "layer_penalty_factor": layer_penalty_factor,
                                "position_temperature": position_temperature,
                                "class_temperature": class_temperature,
                            }.items() if value is not None
                        } if getattr(
                            _backend, "supports_native_omnivoice_controls", False
                        ) else {}),
                        **seed_kwargs,
                    )
                kwargs = {}
                if t_shift is not None: kwargs["t_shift"] = t_shift
                if layer_penalty_factor is not None: kwargs["layer_penalty_factor"] = layer_penalty_factor
                if position_temperature is not None: kwargs["position_temperature"] = position_temperature
                if class_temperature is not None: kwargs["class_temperature"] = class_temperature
                # Same cached-reference path as _run_inference: chunk 0 encodes
                # the reference, chunks 1..N hit the cache instead of re-encoding.
                from services.tts_backend import generate_with_cached_ref
                return trace_call("synthesis", generate_with_cached_ref,
                    _model, ref_audio=ref_audio_path, ref_text=ref_text,
                    text=chunk_text, language=language, instruct=instruct,
                    duration=None, num_step=num_step,
                    guidance_scale=guidance_scale, speed=speed, denoise=denoise,
                    postprocess_output=postprocess_output, **kwargs
                )[0]

            try:
                # Same seed for every chunk of the take (#3730).
                raw = retry_empty_take(
                    synthesize(used_seed), lambda: synthesize(next_seed(used_seed)),
                    voice_is_fixed=_voice_is_fixed)
                if _backend is not None:
                    sr = _backend.sample_rate
                    skip = getattr(_backend, "applies_own_mastering", False)
                else:
                    sr = _model.sampling_rate if hasattr(_model, "sampling_rate") else 24000
                    skip = False
                preview = _apply_effect_chain(raw, sr, effect_preset, skip_mastering=skip)
                # The STREAMED copy is provenance-marked by the caller (#1169
                # mark, moved off this GPU job in #1190): the preview PCM
                # leaves the app the moment it's yielded, before
                # _finalize_generation marks the assembled take, so it needs
                # its own mark — but AudioSeal embedding is CPU work, and
                # doing it here held the GPU worker for the whole embed on
                # every one of N chunks. `raw` stays unmarked — the saved
                # artifact gets exactly one whole-take mark in the finalize
                # path (no double-embed on the file users keep).
                return raw, preview, sr
            except ValueError:
                raise
            except Exception as e:
                _oom_friendly_reraise(e)

        def _assemble_stream_chunks(parts, sr):
            """Concat + whole-take effect chain — the same tail the
            non-streaming multi-chunk loop runs, as one pool job."""
            from services.chunked_tts import concatenate_audio_chunks
            try:
                audio_out = concatenate_audio_chunks(parts, sr, crossfade_ms,
                                                     texts=_text_chunks,
                                                     sink=_dropped_sink)
                skip = (getattr(_backend, "applies_own_mastering", False)
                        if _backend is not None else False)
                return _apply_effect_chain(audio_out, sr, effect_preset, skip_mastering=skip,
                                           trim_edges=_wants_edge_trim(effect_preset))
            except ValueError:
                raise
            except Exception as e:
                _oom_friendly_reraise(e)

        async def _stream_events():
            """Yield progress, marked audio chunks, and final generation metadata."""
            import json

            def _line(obj) -> bytes:
                """Encode one streaming synthesis event as a compact NDJSON line."""
                if obj.get("type") == "error":
                    from core.api_activity import mark_error_current
                    mark_error_current()
                    from core import diagnostic_reports
                    # Called from the except branch whose failure it describes.
                    obj = {**obj, **diagnostic_reports.handled_fields(sys.exc_info()[1])}
                return (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")

            try:
                if _has_pause or len(_text_chunks) <= 1:
                    # Single-shot pipeline, unchanged — streamed as one chunk.
                    if _backend is not None:
                        audio_tensor = await _run_with_reference_lease(
                            ref_lease,
                            lambda release: run_on_gpu_pool_guarded(
                                functools.partial(
                                    _run_backend_inference,
                                    _backend, text, language, ref_audio_path, ref_text,
                                    instruct, duration, num_step, guidance_scale, speed,
                                    denoise, postprocess_output, used_seed, effect_preset,
                                    max_chunk_chars, crossfade_ms, t_shift=t_shift,
                                    layer_penalty_factor=layer_penalty_factor,
                                    position_temperature=position_temperature,
                                    class_temperature=class_temperature,
                                    dropped_sink=_dropped_sink,
                                    preset_voice=preset_voice,
                                    emotion_kwargs=emotion_kwargs,
                                    **({"blend_kwargs": blend_kwargs} if blend_kwargs else {}),
                                    joins=joins,
                                ),
                                what="TTS generate",
                                min_vram_gb=_engine_min_vram_gb,
                                timeout=_generate_timeout_s(
                                    text,
                                    engine=_backend,
                                    execution_device=_routing["effective_device"],
                                    min_vram_gb=_engine_min_vram_gb,
                                    hardware_family=_routing_hardware_family,
                                    vram_gb=_routing_vram_gb,
                                ),
                                on_abandon=release,
                                executor=_broker_executor_for(_backend),
                            )
                        )
                        sample_rate = _backend.sample_rate
                    else:
                        audio_tensor = await _run_with_reference_lease(
                            ref_lease,
                            lambda release: run_on_gpu_pool_guarded(
                                functools.partial(
                                    _run_inference,
                                    _model, text, language, ref_audio_path, ref_text,
                                    instruct, duration, num_step, guidance_scale, speed,
                                    t_shift, denoise, postprocess_output,
                                    layer_penalty_factor, position_temperature,
                                    class_temperature, used_seed, effect_preset,
                                    max_chunk_chars, crossfade_ms, dropped_sink=_dropped_sink,
                                    joins=joins,
                                ),
                                what="TTS generate",
                                min_vram_gb=_engine_min_vram_gb,
                                timeout=_generate_timeout_s(
                                    text,
                                    engine=_backend,
                                    execution_device=_routing["effective_device"],
                                    min_vram_gb=_engine_min_vram_gb,
                                    hardware_family=_routing_hardware_family,
                                    vram_gb=_routing_vram_gb,
                                ),
                                on_abandon=release,
                            )
                        )
                        sample_rate = _model.sampling_rate
                    yield _line({
                        "type": "start", "sample_rate": sample_rate, "channels": 1,
                        "format": "pcm16", "total_chunks": 1, "crossfade_ms": 0,
                        "seed": used_seed,
                    })
                    # Provenance-mark the streamed copy (#1169): these PCM
                    # bytes leave the app before _finalize_generation marks
                    # the saved take. Marking a copy keeps the artifact's
                    # single whole-take mark (embed_watermark returns a new
                    # tensor; audio_tensor itself is untouched).
                    # Runs on the dedicated watermark pool, not the GPU pool
                    # (#1190): AudioSeal embedding is CPU work that owns no
                    # VRAM, and on a 1-worker host it used to serialize
                    # directly ahead of the next generate.
                    from services.watermark import mark_synthetic_async
                    _preview = await mark_synthetic_async(
                        audio_tensor, sample_rate,
                        context="generate.stream_preview",
                    )
                    yield _line({"type": "chunk", "seq": 0, "pcm": _pcm16_b64(_preview)})
                else:
                    parts = []
                    sample_rate = None
                    for i, chunk_text in enumerate(_text_chunks):
                        # Bounded per chunk + pool-reset on hang (#730 class);
                        # a timeout surfaces as an "error" event below.
                        raw, preview, sample_rate = await _run_with_reference_lease(
                            ref_lease,
                            lambda release: run_on_gpu_pool_guarded(
                                functools.partial(_render_stream_chunk, i, chunk_text),
                                what="TTS generate",
                                min_vram_gb=_engine_min_vram_gb,
                                # Budget scaled to THIS chunk (#1190) — the flat
                                # 300s here is what made long streamed renders fail
                                # even after the v0.3.22 scaled budget shipped.
                                timeout=_generate_timeout_s(
                                    chunk_text,
                                    engine=_backend,
                                    execution_device=_routing["effective_device"],
                                    min_vram_gb=_engine_min_vram_gb,
                                    hardware_family=_routing_hardware_family,
                                    vram_gb=_routing_vram_gb,
                                ),
                                on_abandon=release,
                                executor=_broker_executor_for(_backend),
                            )
                        )
                        parts.append(raw)
                        # Provenance-mark the streamed copy off the GPU pool
                        # (#1169 mark, #1190 placement): CPU-only AudioSeal
                        # work must not occupy a GPU worker between chunks.
                        from services.watermark import mark_synthetic_async
                        preview = await mark_synthetic_async(
                            preview, sample_rate,
                            context="generate.stream_preview",
                        )
                        if i == 0:
                            # After the first render so lazy-loading engines
                            # report their REAL sample rate (see /ws/tts).
                            yield _line({
                                "type": "start", "sample_rate": sample_rate,
                                "channels": 1, "format": "pcm16",
                                "total_chunks": len(_text_chunks),
                                "crossfade_ms": crossfade_ms, "seed": used_seed,
                            })
                        yield _line({"type": "chunk", "seq": i, "pcm": _pcm16_b64(preview)})
                    audio_tensor = await run_on_gpu_pool_guarded(
                        functools.partial(_assemble_stream_chunks, parts, sample_rate),
                        what="TTS assemble",
                        timeout=_generate_timeout_s(text, execution_device=_routing["effective_device"]),
                    )

                _, meta = await _finalize_generation(
                    audio_tensor, sample_rate, text=history_text, history_mode=history_mode,
                    ref_audio_path=ref_audio_path, language=language,
                    instruct=instruct, resolved_profile_id=resolved_profile_id,
                    used_seed=used_seed, start_time=start_time, wav_bits=int(wav_bits),
                    design_recipe=stored_design_recipe, engine_id=engine_id,
                )
                # #1330: before `done`, say what the take is missing. Its own
                # frame rather than a `done` field so a consumer that only
                # handles known types still surfaces it, and so the shape
                # matches `error` (which clients already special-case).
                if _dropped_sink:
                    yield _line({
                        "type": "warning", "code": "dropped_chunks",
                        "count": len(_dropped_sink),
                        "text": [t for t in _dropped_sink if t],
                    })
                yield _line({
                    "type": "done", "id": meta["id"], "audio_path": meta["filename"],
                    "duration": meta["duration"], "gen_time": meta["gen_time"],
                    "seed": used_seed, "sample_rate": sample_rate,
                    "dropped_chunks": len(_dropped_sink),
                })
            except (asyncio.CancelledError, GeneratorExit):
                # Client went away mid-stream — same semantics as aborting a
                # classic /generate mid-render: nothing is saved.
                raise
            except (GpuPoolBusyError, BrokerQueueFull) as e:
                # In-band error frame carries the machine-readable retryable
                # marker (#1190) — an NDJSON consumer can back off instead of
                # guessing from the prose.
                logger.error("Streaming generation capacity unavailable")
                from core.public_errors import stream_failure
                failure = stream_failure("generation_busy")
                failure["retry_after"] = getattr(e, "retry_after", 30)
                yield _line({"type": "error", **failure})
            except GpuJobTimeoutError:
                # The worker started and spent its full execution budget. That
                # is compute time, not queue pressure (#1588).
                logger.error("Streaming generation exceeded its compute budget")
                from core.public_errors import stream_failure
                failure = stream_failure(
                    "generation_timeout",
                    device=_routing.get("effective_device"),
                )
                failure["retry_after"] = 30
                yield _line({"type": "error", **failure})
            except ReferenceTranscriptRequiredError:
                # A transcript-less clone reached an engine whose runtime
                # hard-requires one (#4223). The owned remedy is fixed text
                # from core.failure, so the frame never echoes the exception.
                logger.error("Streaming generation request lacks a clone transcript")
                from core.public_errors import stream_failure
                yield _line({
                    "type": "error", **stream_failure("reference_transcript_required"),
                })
            except ValueError as e:
                logger.error("Streaming generation request rejected")
                from core.public_errors import stream_failure
                failure = (
                    _language_rejection_payload(e, language, from_profile=language_from_profile)
                    if _is_language_rejection(str(e)) else stream_failure("invalid_request")
                )
                yield _line({"type": "error", **failure})
            except Exception as exc:
                # A streaming request answers 200 and carries its failure as an
                # in-band error frame, so it never reaches the global 500
                # handler — which is where a classic /generate failure gets its
                # scrubbed journal entry (Diagnostics / recent errors) AND its
                # classified, actionable message. Both have to be reproduced
                # here or a streaming generation failure is invisible in the
                # diagnostic bundle and opaque to the user (#1607). The raw
                # exception is NOT logged: it can carry a reference-clip path or
                # a provider secret, and only the journal scrubs before storing.
                from core.public_errors import exception_origin, stream_generation_failure

                _origin = exception_origin(exc)
                logger.error(
                    "Streaming generation failed unexpectedly (class=%s%s)",
                    type(exc).__name__, f"; {_origin}" if _origin else "",
                )
                from core import error_journal

                error_journal.record(
                    exc, route="/generate", trace=traceback.format_exc()
                )
                yield _line({"type": "error", **stream_generation_failure(exc)})
            finally:
                # Ownership of the temp reference clip moves to this generator
                # in stream mode (the route returns before rendering starts).
                if cleanup_ref and ref_lease is not None:
                    ref_lease.finish_request()

        from core.stream_keepalive import NDJSON_KEEPALIVE, NO_BUFFER_HEADERS, with_keepalive

        # Routing notice (#21): known before the stream starts.
        _stream_headers = _apply_routing_headers({
            "X-Seed": str(used_seed) if used_seed is not None else "",
            **NO_BUFFER_HEADERS,
        }, _routing_notice)
        return StreamingResponse(
            # A chunk can render for minutes without a byte; blank lines keep
            # proxies (Cloudflare 524) from cutting the stream meanwhile.
            with_keepalive(_stream_events(), NDJSON_KEEPALIVE),
            media_type="application/x-ndjson",
            headers=_stream_headers,
        )

    # #1330: text whose chunk rendered to nothing. The engine dropping a chunk
    # is silent in the waveform — the take sounds clean and is simply missing a
    # sentence — so the render collects what it lost here and the response says
    # so. A warning in a log the user never opens is a record of the bug, not a
    # fix for it.
    review = None
    if verify_speech is True:
        from services.narration_check import GenerationReview
        review = GenerationReview(prepared)
    _dropped_text: list = []
    try:
        # The gateway owns the dispatch on both branches. Locally it still
        # lands in run_on_gpu_pool_guarded, so the #730 bound + pool reset
        # that keeps a wedged generate from bricking the backend is
        # unchanged.
        if _backend is not None:
            _local_render = functools.partial(
                _run_backend_inference,
                _backend, text, language, ref_audio_path, ref_text, instruct,
                duration, num_step, guidance_scale, speed, denoise,
                postprocess_output, used_seed, effect_preset,
                max_chunk_chars, crossfade_ms, t_shift=t_shift,
                layer_penalty_factor=layer_penalty_factor,
                position_temperature=position_temperature,
                class_temperature=class_temperature,
                dropped_sink=_dropped_text,
                preset_voice=preset_voice,
                emotion_kwargs=emotion_kwargs,
                **({"blend_kwargs": blend_kwargs} if blend_kwargs else {}),
                joins=joins, **({"review": review} if review else {}),
            )
        else:
            _local_render = functools.partial(
                _run_inference,
                _model, text, language, ref_audio_path, ref_text, instruct, duration,
                num_step, guidance_scale, speed, t_shift, denoise,
                postprocess_output, layer_penalty_factor, position_temperature,
                class_temperature, used_seed, effect_preset,
                max_chunk_chars, crossfade_ms, dropped_sink=_dropped_text,
                joins=joins, **({"review": review} if review else {}),
            )
        # Only the render stops when the client leaves. A finished one is saved.
        audio_tensor = await run_while_connected(request, _run_with_reference_lease(
            ref_lease,
                lambda release: gpu_gateway.run(
                local=gpu_gateway.LocalCall(
                    _local_render, what="TTS generate",
                    timeout=_generate_timeout_s(
                        text,
                        engine=_backend,
                        execution_device=_routing["effective_device"],
                        min_vram_gb=_engine_min_vram_gb,
                        hardware_family=_routing_hardware_family,
                        vram_gb=_routing_vram_gb,
                        verify_speech=review is not None,
                    ),
                    min_vram_gb=_engine_min_vram_gb,
                    on_abandon=release,
                    ),
                # MLX waits on its broker, not on a shared GPU worker.
                executor=_broker_executor_for(_backend),
            )
        ))
        # Read after generation: engines with lazy model loading report
        # their real rate only once weights are up.
        sample_rate = (_backend.sample_rate if _backend is not None
                       else _model.sampling_rate)
        # Watermark → save → history → prune → emit, shared with the streaming
        # path (see _finalize_generation) so both flows produce identical takes.
        audio_tensor, _meta = await _finalize_generation(
            audio_tensor, sample_rate, text=history_text, history_mode=history_mode,
            ref_audio_path=ref_audio_path, language=language, instruct=instruct,
            resolved_profile_id=resolved_profile_id, used_seed=used_seed,
            start_time=start_time, already_marked=False, wav_bits=int(wav_bits), include_wav_bytes=True,
            design_recipe=stored_design_recipe, engine_id=engine_id,
        )
        audio_id = _meta["id"]
        audio_filename = _meta["filename"]
        audio_dur = _meta["duration"]
        gen_time = _meta["gen_time"]

        # Playback, history, and downloads share the exact same encoded take.
        wav_bytes = _meta.pop("_wav_bytes")

        async def _stream_wav():
            chunk_size = 16384
            for i in range(0, len(wav_bytes), chunk_size):
                yield wav_bytes[i:i + chunk_size]

        _resp_headers = {
            "X-Audio-Id": audio_id,
            "X-Gen-Time": str(gen_time),
            "X-Audio-Path": audio_filename,
            "X-Seed": str(used_seed) if used_seed is not None else "",
            "X-Audio-Duration": str(audio_dur),
            "Content-Length": str(len(wav_bytes)),
        }
        if review is not None:
            _resp_headers["X-Speech-Review"] = json.dumps(review.summary(), separators=(",", ":"))
        # #1330: the body is a WAV, so the header channel carries the notice
        # that some of the text produced no audio. Count first (always exact),
        # then as much of the lost text as a header can safely hold.
        if _dropped_text:
            from services.engine_routing import header_safe_reason
            _resp_headers["X-OmniVoice-Dropped-Chunks"] = str(len(_dropped_text))
            _lost = header_safe_reason(" | ".join(t for t in _dropped_text if t))
            if _lost:
                _resp_headers["X-OmniVoice-Dropped-Text"] = _lost
        # Routing notice (#21): cpu_fallback, accelerated-with-caveat, or the
        # machine this render ran on. The WAV body is binary so the header
        # channel is the carrier.
        _apply_routing_headers(_resp_headers, _routing_notice)
        return StreamingResponse(
            _stream_wav(),
            media_type="audio/wav",
            headers=_resp_headers,
        )
    except ClientGone:
        logger.info("Generate stopped: the client disconnected before it finished.")
        return NoResponse()
    except (HTTPException, ModelLicenceNotAccepted, BrokerQueueFull):
        # BrokerQueueFull: the app-wide handler answers 429 + Retry-After.
        raise
    except GpuPoolBusyError as e:
        # Saturation, not failure (#1190): the job never started, so the caller
        # can retry the identical request. Retry-After + the retryable marker
        # make that machine-readable for scripted clients.
        logger.warning("Generate refused — GPU pool saturated: %s", e)
        raise HTTPException(
            status_code=503, detail=str(e),
            headers={"Retry-After": str(e.retry_after),
                     "X-OmniVoice-Retryable": "true"},
        ) from e
    except GpuJobTimeoutError as e:
        # A generate that really ran and overran its budget (#730 class). The
        # abandoned worker still holds the device until it drains — the message
        # says so, and Retry-After spaces the retry out accordingly.
        logger.error("Generate timed out: %s", e)
        raise HTTPException(
            status_code=503, detail=str(e),
            headers={"Retry-After": "30", "X-OmniVoice-Retryable": "true"},
        ) from e
    except CompiledInferenceAbandoned as e:
        raise _abandoned_render_refusal() from e
    except InvalidBinaryError as e:
        # #1172 class: a managed engine binary is a placeholder / corrupt /
        # refused by the OS. The message carries the repair hint — surface it
        # as 503 (engine unavailable), not a generic 500.
        logger.error("Engine binary preflight failed: %s", e)
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ReferenceTranscriptRequiredError as e:
        # Structured so the app shows its localized remedy by `code` (#4223).
        logger.error("Validation failed: clone reference has no transcript")
        from core.failure import REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE

        raise HTTPException(
            status_code=400,
            detail={
                "code": "reference_transcript_required",
                "message": REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE,
            },
        ) from e
    except ValueError as e:
        logger.error("Validation failed: %s", e)
        if language_from_profile and _is_language_rejection(str(e)):
            raise _language_rejection_http_error(
                e, language, from_profile=True) from e
        # Most ValueErrors here are VoiceStudio's own validation messages and
        # are exactly what the user should read. A few are raw library text
        # naming parameters and files the user cannot act on — those get the
        # owned remedy for their class instead (#1879). Unclassified ones keep
        # passing through, so this cannot swallow a good message.
        from core.public_errors import classified_request_detail

        _classified = classified_request_detail(str(e))
        if _classified:
            raise HTTPException(status_code=400, detail=_classified) from e
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        from core.failure import is_compiled_inference_abandoned

        # The class check above misses a CompiledInferenceAbandoned raised from
        # model_manager loaded under its other module name; match by name.
        if is_compiled_inference_abandoned(e):
            raise _abandoned_render_refusal() from e
        tb = traceback.format_exc()
        logger.error("Inference failed: %s\n%s", e, tb)
        raise HTTPException(
            status_code=500,
            detail=(
                f"Couldn't synthesize audio. See Settings → Logs → Backend for the full trace. "
                f"Underlying error: {_safe_exc_text(e)}"
            ),
        )
    finally:
        if cleanup_ref and ref_lease is not None:
            ref_lease.finish_request()

def _unrecorded_music_path(track_id):
    """Called under _recovery_lock to skip pending writes during deletion."""
    if track_id in _writing_music or not re.fullmatch(r"music-take-[0-9a-f]{32}", track_id):
        return None
    take = uuid.UUID(hex=track_id.removeprefix("music-take-"))
    return Path(OUTPUTS_DIR) / f"music-take-{take.hex}.wav"


def recovery_path(track_id):
    """Only never-recorded takes have this distinct, durable filename."""

    if not re.fullmatch(r"music-recovery-[0-9a-f]{32}", track_id):
        return None
    # Only the parsed UUID contributes to the filename.
    recovery_id = uuid.UUID(hex=track_id.removeprefix("music-recovery-"))
    path = Path(OUTPUTS_DIR) / f"music-recovery-{recovery_id.hex}.wav"
    return path if path.is_file() and not path.is_symlink() else None


def _safe_output_path(name):
    if not name:
        return None
    base = os.path.basename(name)
    if base != name:
        return None
    outputs_real = os.path.realpath(OUTPUTS_DIR)
    candidate = os.path.realpath(os.path.join(OUTPUTS_DIR, base))
    if not candidate.startswith(outputs_real + os.sep):
        return None
    return candidate


def _remove_deferred_wavs(paths) -> None:
    """Delete WAVs queued by ``_remove_wav_if_unreferenced(..., defer=...)``.

    Call this AFTER the ``db_conn()`` block exits (its commit succeeded): a
    rolled-back delete must never have already unlinked the audio its
    surviving rows still point at."""
    for p in paths:
        with contextlib.suppress(OSError):
            os.remove(p)


def _remove_wav_if_unreferenced(conn, audio_path, exclude_ids=(), defer=None):
    """Delete a history WAV from OUTPUTS_DIR — but only when no *other*
    generation_history row still references the same file.

    With ``defer`` (a list) the path is appended instead of removed, so the
    caller can unlink after its transaction commits (``_remove_deferred_wavs``).

    History WAVs are uniquely owned by their row (lock/save-as-profile COPY
    into VOICES_DIR, exports copy to the user's destination), so this guard is
    normally a no-op — it exists so any future path that duplicates a row can
    never make a delete/prune yank audio out from under a surviving take."""
    if not audio_path:
        return
    p = _safe_output_path(audio_path)
    if not p or not os.path.exists(p):
        return
    placeholders = ",".join("?" for _ in exclude_ids)
    others = conn.execute(
        "SELECT COUNT(*) FROM generation_history WHERE audio_path=?"
        + (f" AND id NOT IN ({placeholders})" if exclude_ids else ""),
        (audio_path, *exclude_ids),
    ).fetchone()[0]
    if others:
        return
    if defer is not None:
        defer.append(p)
        return
    with contextlib.suppress(OSError):
        os.remove(p)


# How many takes to keep before pruning the oldest UNstarred ones (rows + their
# WAVs). User-tunable via Settings → Storage; 0 = unlimited. The pref key is
# shared with api/routers/settings.py (the GET/PUT endpoint) — same pattern as
# perf.torch_compile_disabled, which settings.py and engine_env.py both name.
def pronunciation_enabled() -> bool:
    """The pronunciation dictionary is on unless OMNIVOICE_PRONUNCIATION is
    "0"/"false"/"no"/"off". Env only: a prefs key was once read here too, but
    no Settings surface ever wrote it."""
    from services.pronunciation import dictionary_enabled
    return dictionary_enabled()


HISTORY_CAP_PREF_KEY = "generation_history_cap"
DEFAULT_HISTORY_CAP = 200


def _history_cap() -> int:
    from core import prefs

    try:
        cap = int(prefs.get(HISTORY_CAP_PREF_KEY, DEFAULT_HISTORY_CAP))
    except (TypeError, ValueError):
        return DEFAULT_HISTORY_CAP
    return max(0, cap)


# Music extensions and soundtrack exports temporarily protect their inputs from
# automatic retention. Reference counts support overlapping exports.
_history_retention_lock = threading.Lock()
_history_retention_holds: Counter[str] = Counter()


@contextlib.contextmanager
def reserve_history_takes(takes: Iterable[tuple[str, str]]):
    """Hold existing audio of the requested mode until the caller finishes.

    Validate against the library while serialized with pruning. The caller
    still resolves its inputs and reports any missing or invalid source.
    """
    # A recovery-only music file has no history row to prune. Preserve its
    # existing direct-file recovery path even if history storage is broken.
    requested = {
        (track_id, mode) for track_id, mode in takes
        if not (mode == "music" and recovery_path(track_id) is not None)
    }
    held: set[str] = set()
    with _history_retention_lock:
        if requested:
            with db_conn() as conn:
                for track_id, mode in requested:
                    row = conn.execute(
                        "SELECT audio_path FROM generation_history WHERE id=? AND mode=?",
                        (track_id, mode),
                    ).fetchone()
                    if not row:
                        continue
                    audio_path = row["audio_path"]
                    path = _safe_output_path(audio_path)
                    if path and os.path.isfile(path) and (mode != "music" or audio_path.endswith(".wav")):
                        held.add(track_id)
        _history_retention_holds.update(held)
    try:
        yield
    finally:
        with _history_retention_lock:
            _history_retention_holds.subtract(held)
            for track_id in held:
                if _history_retention_holds[track_id] <= 0:
                    del _history_retention_holds[track_id]


def _prune_history_over_cap(*, keep_id: str | None = None) -> int:
    """Retention: keep the newest ``_history_cap()`` takes; delete the oldest
    UNstarred rows over the cap plus their WAVs (via the unreferenced guard).
    Starred takes are never pruned — even when they alone exceed the cap.
    The currently generated take is retained until a later generation. Held
    victims are deferred until a later prune instead of evicting newer rows.
    Returns the number of rows pruned."""
    cap = _history_cap()
    if cap <= 0:
        return 0  # 0 = unlimited
    doomed: list[str] = []
    with _history_retention_lock:
        with db_conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM generation_history").fetchone()[0]
            excess = total - cap
            if excess <= 0:
                return 0
            # Select the same oldest unstarred victims as ordinary retention,
            # then defer held ones. A hold must not redirect eviction to a
            # newer take that otherwise would have survived.
            candidates = conn.execute(
                "SELECT id, audio_path FROM generation_history "
                "WHERE COALESCE(starred, 0)=0 AND (? IS NULL OR id != ?) "
                "ORDER BY created_at ASC LIMIT ?",
                (keep_id, keep_id, excess),
            ).fetchall()
            victims = [row for row in candidates if row["id"] not in _history_retention_holds]
            if not victims:
                return 0
            victim_ids = [r["id"] for r in victims]
            conn.executemany(
                "DELETE FROM generation_history WHERE id=?", [(i,) for i in victim_ids]
            )
            # These rows have already been deleted in this transaction.
            for r in victims:
                _remove_wav_if_unreferenced(conn, r["audio_path"], defer=doomed)
        # Files go only after the row deletion has committed.
        _remove_deferred_wavs(doomed)
    logger.info("history retention: pruned %d takes over the %d cap", len(victims), cap)
    return len(victims)


def _history_item(row, text_limit: Optional[int] = None) -> dict:
    """One history row as served. A take stores its whole script (#3062), so a
    book-length take would otherwise ride along in every list response and be
    parsed by the UI on each navigation. With ``text_limit`` the text is cut
    and ``text_truncated`` set; ``transcript`` is derived from the full text
    first and blanked (``""`` = transcribe the audio) when it would be cut."""
    item = dict(row)
    if item.get("mode") == "music":
        from services.music_tags import track_recipe
        item["music"] = track_recipe(item, _safe_output_path(item.get("audio_path")))
        item["instruct"] = ""
    # What "save as voice" may use as the take's transcript; ""
    # asks for the take's audio to be transcribed (#3062).
    item["transcript"] = take_reference_transcript(item.get("text"))
    if text_limit is not None and len(item.get("text") or "") > text_limit:
        item["text"] = item["text"][:text_limit]
        item["text_truncated"] = True
        if len(item["transcript"]) > text_limit:
            item["transcript"] = ""
    return item


@router.get(
    "/history",
    dependencies=[Depends(reject_cross_site_get), Depends(require_consumer_credential)],
)
def list_history(
    text_limit: Annotated[Optional[int], Query(ge=1, le=100_000)] = None,
    music_only: bool = False,
):
    """The newest 50 generations plus every starred take, newest first, kept to
    rows whose audio still exists on disk.

    Music Gallery requests every retained song independently of the recent window.
    Starred takes ride along past the 50-row window so a keeper can never age
    off the rail. Rows whose WAV was deleted out-of-band (cleared outputs dir,
    manual cleanup) used to come back anyway and render dead players that 404
    on every fetch; prune them here so the UI never sees them again."""
    query = (
        "SELECT * FROM generation_history WHERE COALESCE(starred, 0)=1 "
        "OR id IN (SELECT id FROM generation_history ORDER BY created_at DESC LIMIT 50) "
        "ORDER BY created_at DESC"
    )
    if music_only:
        query = (
            "SELECT * FROM generation_history WHERE mode='music' "
            "AND audio_path IS NOT NULL AND audio_path != '' ORDER BY created_at DESC"
        )
    with db_conn() as conn:
        try:
            rows = conn.execute(query).fetchall()
        except sqlite3.OperationalError:
            # Same class as #710/#552: a DB that missed init or the additive
            # `starred` column. Heal once and retry inside this connection.
            ensure_schema()
            rows = conn.execute(query).fetchall()
        alive, stale_ids = [], []
        for r in rows:
            p = _safe_output_path(r["audio_path"]) if r["audio_path"] else None
            if r["audio_path"] and (not p or not os.path.exists(p)):
                stale_ids.append(r["id"])
            else:
                alive.append(_history_item(r, text_limit))
        if stale_ids:
            conn.executemany(
                "DELETE FROM generation_history WHERE id=?",
                [(i,) for i in stale_ids],
            )
            logger.info("pruned %d stale history rows (audio file gone)", len(stale_ids))
    return alive


@router.get(
    "/history/{history_id}",
    dependencies=[Depends(reject_cross_site_get), Depends(require_consumer_credential)],
)
def get_history_item(history_id: str):
    """One take with its full text (the list may clip it, see ``text_limit``)."""
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM generation_history WHERE id=?", (history_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="That take no longer exists.")
    return _history_item(row)


class _StarBody(BaseModel):
    starred: bool


@router.put("/history/{history_id}/starred", dependencies=[Depends(require_admin)])
def set_history_starred(history_id: str, body: _StarBody):
    """Star/unstar a take. Starred takes survive the retention cap and always
    appear in GET /history regardless of the recency window."""
    def _update():
        with db_conn() as conn:
            cur = conn.execute(
                "UPDATE generation_history SET starred=? WHERE id=?",
                (1 if body.starred else 0, history_id),
            )
            return cur.rowcount

    try:
        changed = _update()
    except sqlite3.OperationalError as e:
        # `no such column: starred` on a pre-migration DB (or the #710
        # missing-table class) — heal the schema and retry once.
        logger.warning("star update failed (%s); healing schema + retrying", e)
        ensure_schema()
        changed = _update()
    if not changed:
        raise HTTPException(
            status_code=404,
            detail="That take no longer exists — it may have been pruned or deleted.",
        )
    event_bus.emit("generation_history", {"action": "starred", "id": history_id})
    return {"id": history_id, "starred": body.starred}

@router.delete("/history", dependencies=[Depends(require_admin)])
def clear_history():
    # Snapshot candidates before taking the writer lock. Never hold it over
    # the history transaction or bulk file deletion.
    recoveries = [recovery_path(p.stem) for p in Path(OUTPUTS_DIR).glob("music-recovery-*.wav")]
    candidates = list(Path(OUTPUTS_DIR).glob("music-take-*.wav"))
    with _recovery_lock:
        recoveries.extend(_unrecorded_music_path(p.stem) for p in candidates)
    with db_conn() as conn:
        rows = conn.execute("SELECT audio_path FROM generation_history").fetchall()
        conn.execute("DELETE FROM generation_history")
    # Row deletion committed first: a failed commit must not leave rows whose
    # audio is already gone.
    failed = False
    for recovery in recoveries:
        if recovery:
            try:
                recovery.unlink(missing_ok=True)
            except OSError:
                failed = True
    for r in rows:
        p = _safe_output_path(r["audio_path"])
        if p and os.path.exists(p):
            with contextlib.suppress(OSError):
                os.remove(p)
    event_bus.emit("generation_history")
    if failed:
        raise HTTPException(500, "Could not remove all music files. Retry clearing history.")
    return {"cleared": True}

@router.delete("/history/{history_id}", dependencies=[Depends(require_admin)])
def delete_single_history(history_id: str):
    recovery = recovery_path(history_id)
    if recovery:
        recovery.unlink(missing_ok=True)
    doomed: list[str] = []
    with db_conn() as conn:
        row = conn.execute("SELECT audio_path FROM generation_history WHERE id=?", (history_id,)).fetchone()
        conn.execute("DELETE FROM generation_history WHERE id=?", (history_id,))
        if row:
            # Row first, file second — the WAV goes only if no surviving take
            # still references it (see _remove_wav_if_unreferenced).
            _remove_wav_if_unreferenced(
                conn, row["audio_path"], exclude_ids=(history_id,), defer=doomed
            )
    if not row:
        with _recovery_lock:
            fallback = _unrecorded_music_path(history_id)
        if fallback:
            with db_conn() as conn:
                _remove_wav_if_unreferenced(conn, fallback.name, defer=doomed)
    _remove_deferred_wavs(doomed)  # after the commit, never before
    event_bus.emit("generation_history", {"action": "deleted", "id": history_id})
    return {"deleted": True}
