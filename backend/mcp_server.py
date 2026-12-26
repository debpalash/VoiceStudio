"""
VoiceStudio MCP Server — expose voice synthesis as AI-agent tools.

Run standalone:
    python -m backend.mcp_server          # stdio transport (Claude Desktop)
    python -m backend.mcp_server --sse    # SSE transport (remote agents)

Tools exposed:
    generate_speech   — text → WAV or Ogg/Opus audio (voice clone or design)
    clone_voice       — reference audio (base64, or a file path) → new voice profile
    transcribe        — audio (base64, or a file path) → text
    list_voices       — enumerate saved voice profiles
    list_languages    — available TTS languages
    list_personalities — voice personality presets
    check_health      — backend status + active GPU device
    describe_voice / design_voice — free-text voice design
    list_engines      — installed TTS / ASR / LLM engines
    search_gallery_voices — search the voice gallery
    list_projects / get_project — saved studio projects
    list_history / get_generation — past generations (no audio bytes)
    list_dub_history  — saved dubbing jobs
    start_dub_prep    — ingest a confined media file as a dub job (async)
    list_jobs / get_job_status — poll background jobs (dub prep, ...)

Resources exposed:
    voice://{profile_id}  — voice profile metadata
    history://recent      — last 20 generated audio items
    voices://all, languages://popular, engines://installed, projects://recent

Prompts exposed:
    narrate_script, dub_video, clone_voice_from_sample

Output mode (OMNIVOICE_MCP_OUTPUT_MODE):
    resources — generate_speech returns the WAV as base64 inline (the original
                contract; default)
    files     — it returns a URL to the requested format (and, with a base
                path, a file written there); no audio enters agent context
    both      — both of the above

File inputs (OMNIVOICE_MCP_BASE_PATH):
    One directory that agents may read audio from (transcribe / clone_voice
    `*_path` arguments) and receive files in (files mode). It is the security
    boundary: with no base path configured, path-shaped inputs are refused.
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import math
import os
import re
import stat
import sys

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx  # imported where used, so the server starts without it

logger = logging.getLogger("omnivoice.mcp")


_POPULAR_LANGUAGES = (
    "en", "es", "fr", "de", "it", "pt", "ru", "ja", "ko", "zh",
    "ar", "hi", "tr", "nl", "pl", "sv", "da", "fi", "no", "el",
)
_LANGUAGES_NOTE = (
    "Pass any ISO 639 code or set language=Auto for detection. "
    "pt-BR and pt-PT select Brazilian or European Portuguese; pt means pt-BR."
)


def _languages_json() -> str:
    return json.dumps(
        {"total": 646, "popular": list(_POPULAR_LANGUAGES), "note": _LANGUAGES_NOTE},
        separators=(",", ":"),
    )


def _decode_ref_audio(ref_audio_base64: str) -> "bytes | None":
    """Decoded reference audio, or None when the input isn't valid base64.

    LLM agents frequently prepend a data URI (``data:audio/wav;base64,…``)
    when handing audio to file-upload tools — strip it before decoding so
    that common shape round-trips instead of failing validation."""
    import binascii

    if ref_audio_base64.startswith("data:"):
        ref_audio_base64 = ref_audio_base64.split(",", 1)[-1]
    try:
        return base64.b64decode(ref_audio_base64, validate=True)
    except (binascii.Error, ValueError):
        return None


def _sniff_audio_ext(raw: bytes) -> str:
    """Filename extension matching the audio container's magic bytes.

    The /profiles route stores the reference clip under the uploaded
    filename's extension, and downstream consumers (HTML5 playback of the
    stored ref, ffmpeg pipelines) treat that extension as a format hint — an
    MP3 stored as ``.wav`` can silently fail there. WAV is the documented
    default; MP3/FLAC/OGG/M4A are the other containers the tool invites."""
    if raw.startswith(b"fLaC"):
        return ".flac"
    if raw.startswith(b"ID3") or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return ".mp3"
    if raw.startswith(b"OggS"):
        return ".ogg"
    if raw[4:8] == b"ftyp":
        # ISO-BMFF requires the first box's size at bytes 0-3 and type at 4-7;
        # a leading non-ftyp box (rare, spec-legal) falls through to the .wav
        # default, which downstream decoders sniff by content anyway — the
        # extension is a storage nicety, not a correctness gate (CR, #1198).
        return ".m4a"
    return ".wav"


# ── Backend errors ───────────────────────────────────────────────────────
# A failed backend call usually explains itself in the response body (a
# licence to accept, a model to download, a duplicate name). httpx's own
# raise_for_status() message keeps only the status line and URL — and the
# in-process transport's URL has no port — so agents were told "403 Forbidden
# for url http://127.0.0.1/transcribe" instead of what to do about it.


# Error text goes to an LLM agent, which may be a hosted model: strip secrets
# and home paths the backend echoed, and cap a proxy's HTML error page.
_ERROR_DETAIL_MAX_CHARS = 1000


def _scrubbed(value):
    """``value`` with every string in it, keys included, passed through ``scrub_text``.

    Structured values must be scrubbed *before* JSON encoding: ``json.dumps``
    doubles each backslash, and a Windows home path written as
    ``C:\\\\Users\\\\alice`` no longer matches the scrubber's patterns."""
    from core.scrub import scrub_text

    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, list):
        return [_scrubbed(item) for item in value]
    if isinstance(value, dict):
        return {_scrubbed(key): _scrubbed(item) for key, item in value.items()}
    return value


def _public_error_text(text: object) -> str:
    """``text`` with credentials and home paths redacted, length-capped.

    A JSON body (a plain-text fallback that is really JSON) is scrubbed value
    by value and re-encoded, for the same backslash reason as ``_scrubbed``."""
    from core.scrub import scrub_text

    text = str(text)
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, (dict, list)):
        text = json.dumps(_scrubbed(parsed))
    cleaned = scrub_text(text).strip()
    if len(cleaned) > _ERROR_DETAIL_MAX_CHARS:
        cleaned = cleaned[:_ERROR_DETAIL_MAX_CHARS].rstrip() + "…"
    return cleaned


def _backend_error_detail(response) -> "str | None":
    """The backend's own explanation of a failed response, or None.

    FastAPI errors carry ``detail`` as a string, a structured object (typed
    errors such as ``model_licence_required`` put the readable text in
    ``message``) or a list of validation errors (each with a ``msg``). Only a
    non-empty string counts as readable text; any other shape is rendered as
    JSON rather than a Python repr. The value came from ``response.json()``,
    so ``json.dumps`` always accepts it."""
    try:
        body = response.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    if not detail:
        return None
    if isinstance(detail, str):
        text = detail
    elif isinstance(detail, list):
        text = "; ".join(_readable(item, "msg") for item in detail)
    else:
        text = _readable(detail, "message")
    return _public_error_text(text) or None


def _readable(value, text_key: str) -> str:
    """``value[text_key]`` when it is a non-empty string, else ``value`` as JSON."""
    text = value.get(text_key) if isinstance(value, dict) else value
    if isinstance(text, str) and text:
        return text
    return json.dumps(_scrubbed(value))


def _raise_for_backend_status(response) -> None:
    """``response.raise_for_status()``, keeping the backend's explanation.

    Raises the same ``httpx.HTTPStatusError`` (with ``.response`` intact) so
    callers that already catch it keep working; only the message changes.
    Anything but a 2xx is still refused: the clients do not follow redirects,
    so a 3xx (a proxy bouncing to HTTPS or a login page) is a failed request,
    not an empty success."""
    if response.is_success:
        return
    import httpx
    detail = _backend_error_detail(response) if response.is_error else None
    if not detail:
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            # Legacy query authentication remains a URL channel. Never let a
            # proxy/redirect error copy that credential into an agent result.
            # Build the status text without request queries or Location, so
            # even short or encoded keys never depend on scrubber heuristics.
            from http import HTTPStatus
            try:
                phrase = HTTPStatus(response.status_code).phrase
            except ValueError:
                phrase = ""
            raise httpx.HTTPStatusError(
                _public_error_text(
                    f"VoiceStudio returned HTTP {response.status_code} {phrase} for "
                    f"{response.request.method} {response.request.url.path}"
                ), request=error.request, response=error.response,
            ) from None

    raise httpx.HTTPStatusError(
        f"VoiceStudio returned HTTP {response.status_code} for "
        f"{response.request.method} {response.request.url.path}: {detail}",
        request=response.request,
        response=response,
    )


# A JSON error detail is a few hundred bytes; anything past this is a proxy
# or HTML error page, not worth holding in the agent process.
_MAX_ERROR_BODY_BYTES = 64 * 1024


async def _buffered_error_response(response):
    """A buffered copy of a failed *streamed* response, safe to read ``detail`` from.

    Reads at most ``_MAX_ERROR_BODY_BYTES`` of the body. A larger body is
    dropped (the copy is empty), so ``_raise_for_backend_status`` falls back to
    the plain status message instead of buffering an unbounded error page.
    Only the content type is carried over: the chunks are already decoded, so
    the original Content-Encoding/Length would no longer describe them."""
    import httpx

    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > _MAX_ERROR_BODY_BYTES:
            body.clear()
            break
    headers = {}
    if content_type := response.headers.get("content-type"):
        headers["content-type"] = content_type
    return httpx.Response(
        response.status_code,
        headers=headers,
        content=bytes(body),
        request=response.request,
    )


async def _raise_for_streamed_status(response) -> None:
    """``_raise_for_backend_status`` for a *streamed* response.

    Only a 4xx/5xx body can hold a ``detail``, so only those are buffered
    (bounded). Anything else that is not a 2xx, such as a redirect, is raised
    on the original response without touching its body, so a slow body
    cannot stall the call and the ``Location`` header stays available."""
    if response.is_error:
        _raise_for_backend_status(await _buffered_error_response(response))
    _raise_for_backend_status(response)


# ── Output mode + the base path boundary ─────────────────────────────────
# An LLM agent that receives a WAV as base64 pays for every byte in context:
# a 1.4 s clip already brushes per-result token caps, and a paragraph of
# narration blows them outright. The ElevenLabs MCP settled this with an
# OUTPUT_MODE (files / resources / both) and a BASE_PATH that doubles as the
# security boundary for file-shaped inputs; the same two knobs here, named in
# the OMNIVOICE_* family the rest of the server reads.

_OUTPUT_MODES = ("resources", "files", "both")
_MAX_INPUT_BYTES = 200 * 1024 * 1024
_SAFE_AUDIO_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SPEECH_FORMATS = ("wav", "ogg", "opus")


def _output_mode() -> str:
    """How generate_speech hands audio back (OMNIVOICE_MCP_OUTPUT_MODE).

    'resources' is the original base64-inline contract and stays the default
    so existing integrations see no change; 'files' returns a URL to the
    render (plus a file under the base path when configured); 'both'
    returns everything. Anything unrecognized falls back to 'resources' with
    a warning rather than failing the tool."""
    mode = os.environ.get("OMNIVOICE_MCP_OUTPUT_MODE", "resources").strip().lower()
    if mode not in _OUTPUT_MODES:
        logger.warning(
            "OMNIVOICE_MCP_OUTPUT_MODE=%r is not one of %s; using 'resources'",
            mode, _OUTPUT_MODES,
        )
        return "resources"
    return mode


def _base_path() -> "str | None":
    """The one directory agents may read audio from and receive files in
    (OMNIVOICE_MCP_BASE_PATH), realpath'd; None when unset."""
    raw = os.environ.get("OMNIVOICE_MCP_BASE_PATH", "").strip()
    if not raw:
        return None
    return os.path.realpath(os.path.expanduser(raw))


def _resolve_under_base(path: str) -> str:
    """Absolute realpath of ``path`` when it lies inside the base path.

    Relative paths resolve against the base; absolute paths must already be
    inside it. Both sides are realpath'd, so a symlink pointing outward cannot
    smuggle a read in. Raises ValueError with an agent-legible reason when no
    base path is configured or the path escapes it."""
    base = _base_path()
    if base is None:
        raise ValueError(
            "OMNIVOICE_MCP_BASE_PATH is not set; file paths are refused until it "
            "names a directory"
        )
    candidate = os.path.realpath(os.path.join(base, os.path.expanduser(path)))
    if not _path_is_under_base(base, candidate):
        raise ValueError(f"{path!r} resolves outside OMNIVOICE_MCP_BASE_PATH")
    return candidate


def _opened_file_is_confined(fd: int, resolved: str, base: str) -> bool:
    """Verify that an opened descriptor still names a file under ``base``."""
    proc_fd = f"/proc/self/fd/{fd}"
    if os.path.exists(proc_fd):
        return _path_is_under_base(base, os.path.realpath(proc_fd))
    try:
        current = os.path.realpath(resolved)
        return _path_is_under_base(base, current) and os.path.samestat(
            os.fstat(fd), os.stat(current, follow_symlinks=False)
        )
    except OSError:
        return False


def _path_is_under_base(base: str, candidate: str) -> bool:
    try:
        common = os.path.commonpath([base, candidate])
    except ValueError:  # different drives on Windows
        return False
    return os.path.normcase(common) == os.path.normcase(base)


def _open_under_base(path: str, flags: int, *, mode: int = 0o600) -> tuple[int, str]:
    """Open the regular file ``path`` without following a component replaced
    after validation.

    Every caller reads or writes file content, so anything that is not a
    regular file (a directory, FIFO, socket or device) is refused with
    ValueError and its descriptor closed. The open is nonblocking so a FIFO
    with no writer cannot stall the event loop before that check runs."""
    base = _base_path()
    if base is None:
        raise ValueError(
            "OMNIVOICE_MCP_BASE_PATH is not set; file paths are refused until it "
            "names a directory"
        )
    resolved = _resolve_under_base(path)
    relative = os.path.relpath(resolved, base)
    parts = [part for part in relative.split(os.sep) if part not in ("", ".")]
    if not parts or parts[0] == os.pardir:
        raise ValueError(f"{path!r} resolves outside OMNIVOICE_MCP_BASE_PATH")

    no_follow = getattr(os, "O_NOFOLLOW", 0)
    close_on_exec = getattr(os, "O_CLOEXEC", 0)
    binary = getattr(os, "O_BINARY", 0)
    non_blocking = getattr(os, "O_NONBLOCK", 0)
    file_flags = flags | no_follow | close_on_exec | binary | non_blocking
    supports_dir_fd = os.open in getattr(os, "supports_dir_fd", ())
    directory_flag = getattr(os, "O_DIRECTORY", 0)

    if supports_dir_fd and directory_flag:
        directory_flags = os.O_RDONLY | directory_flag | no_follow | close_on_exec
        directory_fd = os.open(base, directory_flags)
        try:
            for component in parts[:-1]:
                next_fd = os.open(component, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            fd = os.open(parts[-1], file_flags, mode, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
    else:
        fd = os.open(resolved, file_flags, mode)

    try:
        if not _opened_file_is_confined(fd, resolved, base):
            raise ValueError(f"{path!r} resolves outside OMNIVOICE_MCP_BASE_PATH")
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"{path!r} is not a regular file")
        if non_blocking:
            os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd, resolved


def _read_input_audio(
    audio_base64: "str | None",
    audio_path: "str | None",
    *,
    label: str = "audio_base64",
    too_big: str = "audio exceeds 200 MB limit",
) -> "tuple[bytes | None, str | None]":
    """Audio bytes from exactly one of the two input lanes, or (None, error).

    The base64 lane keeps its data-URI tolerance and 200 MB cap; the path lane
    is honored only inside the base path (the security boundary) and applies
    the same cap to the file's size before reading it."""
    if bool(audio_base64) == bool(audio_path):
        return None, f"pass exactly one of {label} or the matching *_path argument"
    if audio_path:
        try:
            fd, _resolved = _open_under_base(audio_path, os.O_RDONLY)
        except ValueError as e:
            return None, str(e)
        except FileNotFoundError:
            return None, f"no such file under OMNIVOICE_MCP_BASE_PATH: {audio_path!r}"
        except OSError as e:
            return None, f"could not safely read {audio_path!r}: {e}"
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if info.st_size > _MAX_INPUT_BYTES:
                return None, too_big
            raw = handle.read(_MAX_INPUT_BYTES + 1)
        if len(raw) > _MAX_INPUT_BYTES:
            return None, too_big
        if not raw:
            return None, f"{label} is empty"
        return raw, None
    encoded = (
        audio_base64.split(",", 1)[-1]
        if audio_base64.startswith("data:")
        else audio_base64
    )
    max_encoded_bytes = 4 * ((_MAX_INPUT_BYTES + 2) // 3)
    if len(encoded) > max_encoded_bytes:
        return None, too_big
    raw = _decode_ref_audio(audio_base64)
    if raw is None:
        return None, f"{label} is not valid base64"
    if not raw:
        return None, f"{label} is empty"
    if len(raw) > _MAX_INPUT_BYTES:
        return None, too_big
    return raw, None


async def _write_output(audio_id: str, raw: bytes, format: str = "wav") -> str:
    """Write the actual requested container inside the confined base path."""
    if not _SAFE_AUDIO_ID.fullmatch(audio_id):
        raise ValueError("backend returned an invalid X-Audio-Id header")
    if format not in _SPEECH_FORMATS:
        raise ValueError(f"unsupported speech format {format!r}; choose wav, ogg or opus")
    if format != "wav":
        from services.audio_io import encode_ogg_opus
        raw = await encode_ogg_opus(raw)
    base = _base_path()
    os.makedirs(base, exist_ok=True)
    filename = f"{audio_id}.{format}"
    fd, path = _open_under_base(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
    return path


# Extra seconds a tool waits past the backend's own budget, so the backend's
# error (which says what ran out) reaches the agent instead of an empty
# client-side timeout (#2040).
_BACKEND_GRACE_S = 30.0

# Torch-free mirrors of the desktop backstop and model_manager's guard.
# tests/test_generate_abort_budget.py keeps these in sync with their sources.
_GENERATE_SIDECAR_FLOOR_S = 900.0
_GENERATE_SIDECAR_GRACE_S = 5.0
_GENERATE_PROGRESS_BUDGETS = 3.0


def _env_seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r is not a number; using %g", name, raw, default)
        return default
    return value if math.isfinite(value) and value > 0 else default


def _backend_budget_s(kind: str, text: str = "", *, duration_s: float | None = None) -> float | None:
    """The backend's own execution budget for this kind of request, read from
    the environment variables and defaults the backend itself uses.

    The MCP server cannot see which device the backend runs on, so generation
    assumes the larger CPU base. The backend still stops a job at its own
    budget; this only keeps the tool from giving up first.
    """
    if kind == "transcribe":
        # run_transcribe_guarded starts this clock when the job is submitted,
        # so time spent queued in the pool already counts against it.
        from core.asr_budget import transcribe_budget_s
        return transcribe_budget_s(duration_s)
    if kind == "music":
        # The music route waits up to GPU_QUEUE_TIMEOUT_S for a worker, then
        # gives the render 900 s + 15 s per requested second (music.py).
        seconds = max(1.0, min(600.0, float(duration_s if duration_s is not None else 30)))
        queue = _env_seconds("OMNIVOICE_GPU_QUEUE_TIMEOUT_S", 1800.0)
        return queue + 900.0 + 15.0 * seconds
    if kind == "generate":
        base = max(
            _env_seconds("OMNIVOICE_GENERATE_TIMEOUT_S", 300.0),
            _env_seconds("OMNIVOICE_CPU_GENERATE_TIMEOUT_S", 600.0),
        )
        # Shared with the backend's rule (core.generate_budget): covers the
        # legacy length bonus AND the automatic CPU ceiling (the backend budgets
        # the NORMALIZED text, whose length this tool cannot see) — the tool
        # must never give up before the backend does (#2609).
        from core.generate_budget import client_execution_budget_s

        execution = client_execution_budget_s(
            max(base, _GENERATE_SIDECAR_FLOOR_S), len(text or ""),
            cpu_auto_possible=not os.environ.get("OMNIVOICE_CPU_GENERATE_TIMEOUT_S", "").strip(),
        ) + _GENERATE_SIDECAR_GRACE_S
        # Classic /generate sends no response until the whole render finishes.
        # Cold loading and queueing have separate clocks; fresh chunk-progress
        # heartbeats can then extend execution by up to three more budgets.
        # Waiting only for queue + execution cuts off healthy CPU renders.
        model_load = max(30.0, _env_seconds("OMNIVOICE_MODEL_LOAD_TIMEOUT", 1200.0))
        extension_cap = _env_seconds(
            "OMNIVOICE_PROGRESS_EXTENSION_CAP_S",
            _env_seconds("OMNIVOICE_MODEL_LOAD_TIMEOUT_S", 1800.0),
        )
        extension = max(extension_cap, _GENERATE_PROGRESS_BUDGETS * execution)
        queue = _env_seconds("OMNIVOICE_GPU_QUEUE_TIMEOUT_S", 1800.0)
        # A clone without a cached reference transcript first runs a separate
        # guarded ASR job. That job uses generate_timeout_s("") without an
        # engine: no length bonus or sidecar grace, but its own queue and
        # progress extension. MCP cannot see whether the profile needs it.
        reference = queue + base + max(extension_cap, _GENERATE_PROGRESS_BUDGETS * base)
        return (
            model_load
            + reference
            + queue
            + execution
            + extension
        )
    return None


def _post_timeout_s(kind: str = "", text: str = "", *, duration_s: float | None = None) -> float:
    """Seconds a tool waits on a backend POST.

    An explicit OMNIVOICE_MCP_TIMEOUT_S wins. Otherwise the tool waits for the
    backend's own budget for that request plus a grace period, and never less
    than 120 s. A fixed 120 s used to cut off transcriptions the backend would
    have finished (its ASR budget is 300 s) with an empty error (#2040).
    """
    if os.environ.get("OMNIVOICE_MCP_TIMEOUT_S", "").strip():
        return _env_seconds("OMNIVOICE_MCP_TIMEOUT_S", 120.0)
    budget = _backend_budget_s(kind, text, duration_s=duration_s)
    return 120.0 if budget is None else max(120.0, budget + _BACKEND_GRACE_S)


def _uploaded_audio_duration(raw: bytes) -> float | None:
    """Probe the exact upload, including the base64 lane, outside the event loop."""
    import tempfile
    from services.ffmpeg_utils import probe_audio_duration

    from pathlib import Path
    try:
        with tempfile.TemporaryDirectory(prefix="voice-mcp-asr-") as scratch:
            path = Path(scratch) / ("audio" + _sniff_audio_ext(raw))
            path.write_bytes(raw)
            return probe_audio_duration(str(path))
    except OSError:
        return None


def _maybe_number(value):
    """A response-header number as a number, or the raw text (e.g. '?')."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


async def _speech_result(
    audio_id: str, gen_time, duration, raw: bytes, api_base: str, format: str = "wav"
) -> dict:
    """Shape the reply; resource bytes stay WAV, file and URL match format."""
    if format not in _SPEECH_FORMATS:
        raise ValueError(f"unsupported speech format {format!r}; choose wav, ogg or opus")
    if not _SAFE_AUDIO_ID.fullmatch(audio_id):
        raise ValueError("backend returned an invalid X-Audio-Id header")
    mode = _output_mode()
    if format != "wav" and mode == "resources":
        raise ValueError("Ogg/Opus output requires MCP files or both output mode")
    out = {
        "audio_id": audio_id,
        "generation_time_s": gen_time,
        "audio_duration_s": duration,
        "format": format,
        "output_mode": mode,
    }
    if mode in ("files", "both"):
        out["audio_url"] = f"{api_base.rstrip('/')}/audio/{audio_id}.{format}"
        if _base_path() is not None:
            out["output_path"] = await _write_output(audio_id, raw, format)
        else:
            out["note"] = "set OMNIVOICE_MCP_BASE_PATH to also receive the audio as a file"
    if mode in ("resources", "both"):
        out["wav_base64"] = base64.b64encode(raw).decode("ascii")
    return out


# ── Lazy imports — keeps startup fast when not using MCP ────────────────


def _ensure_mcp():
    """Import `mcp` SDK lazily so the rest of the backend doesn't pay
    for the import unless the MCP server is actually started.

    Raises ImportError (never SystemExit — #1156: a sys.exit here escaped
    main.py's best-effort `except Exception` and killed the whole backend
    on startup). The message carries the underlying error because the
    import can fail with the package present — e.g. a broken pywin32
    transitive import on Windows — and "not installed" was a misdiagnosis.
    """
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: F811
        return FastMCP
    except ImportError as e:
        msg = (
            f"MCP SDK import failed ({e}). The `mcp` package ships with the "
            "app environment — the launcher's Clean & Retry (or `uv sync`) "
            "reinstalls it. For a standalone run: pip install \"mcp[cli]\"."
        )
        logger.error(msg)
        raise ImportError(msg) from e


_DELEGATED_CALLER_HEADER = "X-OmniVoice-Delegated"
_UNAVAILABLE_CALLER = object()


def _current_http_request(server):
    """The live MCP HTTP request for ``server``, or None on the stdio transport.

    ``server`` is the FastMCP instance the caller was built from, passed in
    rather than read from a module global: this accessor runs outside
    ``create_mcp_server``, where the instance only exists as a local name, so a
    global lookup would raise, get swallowed below, and silently report "no HTTP
    request" for every HTTP caller. That would drop the delegated marker and
    hand the caller the loopback tier, which is the bug this whole check exists
    to prevent, so the binding is pinned by a test.

    Only a successfully read context whose request is None proves the local
    stdio transport. Missing/broken SDK context is an unresolved caller, never
    evidence of local privilege.
    """
    try:
        return server.get_context().request_context.request
    except Exception:
        logger.debug("MCP request context unavailable", exc_info=True)
        return _UNAVAILABLE_CALLER


def mcp_caller_is_privileged(request) -> bool:
    """Whether the caller behind ``request`` proved an admin credential.

    ``request is None`` means there is no HTTP request at all — the stdio
    transport, i.e. a local MCP client — and keeps its existing privileged
    position. Anything else must prove the master API key or an admin session
    through a channel the backend itself honours (``Authorization: Bearer``,
    ``?api_key=``, the ``ov_session`` cookie, or the legacy ``ov_key`` cookie),
    which is what :func:`core.auth.credential_principal` decides. Cookie-based
    tool calls also require the inbound Origin and CSRF proof. The share
    PIN does not count: it is a 6-digit consumption credential (#4128), so a
    PIN-holding LAN guest lands in the delegated tier below instead of
    inheriting the loopback tier.

    Never invent a credential channel here. A caller this function wrongly
    calls privileged is not marked, so an HTTP loopback caller could gain
    local administrator access. A wrong "yes" escalates privilege; a wrong
    "no" only refuses.
    """
    if request is None:
        return True
    if request is _UNAVAILABLE_CALLER:
        return False
    try:
        from core.auth import CredentialTransport, credential_principal
        from core.csrf import cookie_csrf_allowed

        principal = credential_principal(request)
        if principal is None:
            return False
        if principal.transport in {CredentialTransport.COOKIE, CredentialTransport.LEGACY_COOKIE}:
            # tools/call is an HTTP POST that can mutate the backend. Never
            # turn an ambient cookie into the bridge's local operator tier.
            return cookie_csrf_allowed(request)
        return True
    except Exception:
        # Never let the privilege probe raise inside a tool call — and never
        # fail open: an unresolved caller is delegated, not privileged.
        logger.debug("MCP caller privilege probe failed", exc_info=True)
        return False


def _delegated_request_headers(request) -> dict[str, str]:
    """Extra headers for the in-process backend request behind one tool call.

    Only a caller that could NOT prove an admin credential is marked: the
    backend then stops treating an HTTP loopback caller as the local operator
    and asks for a credential like any other remote client. A caller that did
    prove one retains its actual peer and forwarded credential; the backend's
    desktop/server-mode rules still apply. The stdio
    transport has no HTTP request at all and is a local client, so it is never
    marked.
    """
    if mcp_caller_is_privileged(request):
        return {}
    try:
        from api.dependencies import DELEGATED_CALLER_HEADER

        header_name = DELEGATED_CALLER_HEADER
    except Exception:  # pragma: no cover — the constant is part of the module
        header_name = _DELEGATED_CALLER_HEADER
    return {header_name: "1"}


def _http_backend_params(request) -> dict[str, str]:
    """Keep the legacy query channel master-only; do not promote it to Bearer.

    The caller already selected URL authentication. Native clients should use
    Authorization instead, avoiding keys in request/access-log URLs.
    """
    if request is None or request is _UNAVAILABLE_CALLER:
        return {}
    key = request.query_params.get("api_key", "").strip()
    return {"api_key": key} if key else {}


def _http_backend_headers(request, base_url: str) -> dict[str, str]:
    """Forward an HTTP caller's own auth, never the MCP process's operator key.

    A confirmed stdio session is the only caller allowed to use the configured
    backend key. The marker follows every HTTP caller to a loopback
    backend, where losing it would turn the bridge back into an administrator.
    Only recognized credential channels are forwarded; unrelated cookies and
    headers belong to the inbound request and must not leak to another backend.
    """
    from http.cookies import SimpleCookie
    import ipaddress
    from urllib.parse import urlsplit
    from core.auth import (
        DELEGATED_CONSUMER_HEADER, authorization_credential_present,
        authorization_header, is_loopback,
    )

    if request is None:
        from services.network_share import backend_auth_headers
        return backend_auth_headers(base_url)
    # An explicit HTTP backend can be a different installation, even when it
    # is reached through loopback. Its own credential check is authoritative;
    # proving this MCP host's key must never borrow that backend's local tier.
    result = {_DELEGATED_CALLER_HEADER: "1"}
    if (request is _UNAVAILABLE_CALLER or request.client is None
            or not is_loopback(request.client.host)):
        result[DELEGATED_CONSUMER_HEADER] = "1"
    if request is _UNAVAILABLE_CALLER:
        return result
    query = request.query_params
    cookies = SimpleCookie()
    for name in ("ov_session", "ov_key", "ov_pin"):
        value = request.cookies.get(name)
        if value:
            cookies[name] = value
    if authorization_credential_present(request):
        result["Authorization"] = authorization_header(request)
    if cookies:
        result["Cookie"] = cookies.output(header="", sep=";").strip()
    pin = request.headers.get("x-omnivoice-pin", "").strip() or query.get("pin", "").strip()
    if pin:
        result["X-OmniVoice-Pin"] = pin
    csrf = request.headers.get("x-voicestudio-csrf")
    if csrf:
        result["X-VoiceStudio-CSRF"] = csrf
    origin = request.headers.get("origin")
    if origin:
        # Preserve browser proof, without inventing an approved origin or a
        # CSRF marker for a native caller. The destination validates both.
        result["Origin"] = origin
    if any(name in result for name in ("Authorization", "Cookie", "X-OmniVoice-Pin")) or _http_backend_params(request):
        target = urlsplit(base_url)
        host = (target.hostname or "").strip("[]")
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if target.scheme != "https" and not (target.scheme == "http" and loopback):
            raise ValueError("Remote MCP backend credentials require HTTPS")
    return result


# What an agent needs to choose an engine or explain a failed call. The full
# inventory (disk use, runtime evidence, every language name) is about 86 KB,
# all of it paid for in the agent's context.
_ENGINE_FIELDS = (
    "id", "display_name", "reason", "hint", "last_error",
    "license_required", "license_accepted", "effective_device", "routing_reason",
    "supports_cloning", "supports_voice_design", "supports_emotion",
    "supports_voice_conversion", "max_ref_seconds", "preset_voices", "default_voice",
)


def _engine_inventory(data):
    """The backend's ``/engines`` answer, reduced to ``_ENGINE_FIELDS``."""
    def _row(engine: dict) -> dict:
        row = {key: engine[key] for key in _ENGINE_FIELDS
               if engine.get(key) not in (None, "", [], False)}
        row["available"] = bool(engine.get("available"))
        if engine.get("license_required") and not engine.get("license_accepted"):
            row["license_accepted"] = False
        tags = (engine.get("expression_caps") or {}).get("tags")
        if tags:
            row["expression_tags"] = tags
        capabilities = engine.get("capabilities") or {}
        if capabilities.get("modes"):
            row["modes"] = capabilities["modes"]
        codes = capabilities.get("language_codes") or []
        if codes:
            row["languages"] = codes if len(codes) <= 40 else f"{len(codes)} languages"
        return row

    if not isinstance(data, dict):
        return data
    return {
        kind: {**group, "backends": [_row(engine) for engine in group["backends"]]}
        if isinstance(group, dict) and isinstance(group.get("backends"), list) else group
        for kind, group in data.items()
    }


def create_mcp_server(app=None):
    """Build and return the FastMCP server instance.

    ``app`` is the backend ASGI app this server is mounted on. When given,
    tool calls reach the API in-process, preserving the caller's tier rather
    than borrowing the transport's loopback privilege. Standalone runs (no
    app), and explicit API URL overrides, reach the backend over HTTP with the
    caller's own credentials. Confirmed stdio sessions remain local operators.
    """
    FastMCP = _ensure_mcp()
    mcp = FastMCP(
        "VoiceStudio",
        instructions=(
            "AI-agent interface for VoiceStudio, a fully local voice studio: "
            "voice cloning, voice design, speech synthesis, transcription, "
            "video dubbing and local music generation in 646 languages. "
            "Typical flows: list_voices (or clone_voice / design_voice) -> "
            "generate_speech with a profile_id; generate_music makes a stereo "
            "song or instrumental from a description and optional lyrics. "
            "Long work (dubbing) returns a job id: poll get_job_status, never "
            "block. File arguments (*_path) are read only from the directory "
            "named by OMNIVOICE_MCP_BASE_PATH. Everything runs on the user's "
            "machine; nothing is sent to a cloud service."
        ),
    )
    from mcp.types import ToolAnnotations

    from core.version import APP_VERSION

    # Without this, clients are told the MCP library's version.
    lowlevel = getattr(mcp, "_mcp_server", None)  # private: a label must never stop the server
    if lowlevel is not None:
        lowlevel.version = APP_VERSION

    # Every tool talks only to the local VoiceStudio backend (openWorld false).
    read_only = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    )
    creates = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False,
    )
    # Serve the Streamable-HTTP transport at the app root so mounting the whole
    # app at "/mcp" on the main FastAPI yields the endpoint at "/mcp". FastMCP's
    # default path is "/mcp", which would double-prefix to "/mcp/mcp" when
    # sub-mounted. Harmless for the standalone CLI run() path.
    try:
        mcp.settings.streamable_http_path = "/"
    except Exception as exc:
        logger.error("MCP transport path configuration failed")
        raise RuntimeError("MCP transport could not be configured.") from exc

    # Extend the MCP SDK's DNS-rebinding allowlist so agents on non-localhost
    # hosts (Docker's host.containers.internal, a LAN IP, a reverse proxy) can
    # reach the /mcp endpoint. The SDK default is localhost-only.
    _mcp_hosts = os.environ.get("OMNIVOICE_MCP_ALLOWED_HOSTS", "")
    if _mcp_hosts.strip():
        hosts = [h.strip() for h in _mcp_hosts.split(",") if h.strip()]
        try:
            mcp.settings.transport_security.allowed_hosts.extend(hosts)
            # Also extend origins for both http and https (browser-based MCP
            # clients behind a proxy send an Origin header — agent clients
            # typically don't, but a reverse proxy may use either scheme).
            origins = [
                f"{scheme}://{h}" for h in hosts for scheme in ("http", "https")
            ]
            mcp.settings.transport_security.allowed_origins.extend(origins)
        except Exception as e:
            logger.warning("OMNIVOICE_MCP_ALLOWED_HOSTS not applied (%s)", e)

    # ── Helpers ─────────────────────────────────────────────────────────

    def _api_base() -> str:
        # Follows the backend's real bind host/port (OMNIVOICE_PORT), not a
        # hard-coded 3900 — Electron moves the port via OMNIVOICE_PORT only.
        from services.network_share import backend_self_url
        return backend_self_url()

    def _public_base() -> str:
        """The address ``audio_url`` is built on: the one the caller used.

        An agent on another computer cannot open this machine's loopback
        address. An explicit OMNIVOICE_API_URL still wins, and a server that is
        not mounted on the backend does not serve ``/audio`` itself.
        """
        if app is not None and not os.environ.get("OMNIVOICE_API_URL", "").strip():
            request = _current_http_request(mcp)
            if request is not None and request is not _UNAVAILABLE_CALLER:
                from core.csrf import effective_scheme

                # The mount adds its own /mcp to the path the app is served under.
                prefix = str(request.scope.get("root_path") or "").rstrip("/").removesuffix("/mcp")
                return f"{effective_scheme(request)}://{request.url.netloc}{prefix}"
        return _api_base()

    def _client(timeout: float) -> "httpx.AsyncClient":
        import httpx
        request = _current_http_request(mcp)
        # OMNIVOICE_API_URL is an explicit "send tool calls there" override.
        if app is not None and not os.environ.get("OMNIVOICE_API_URL", "").strip():
            # HTTP re-entry must preserve the real peer and credentials for
            # consumer gates too; an admin-only marker cannot stop a forged
            # loopback peer from bypassing require_consumer. Only confirmed
            # stdio is a local process. Missing SDK context has no trusted peer.
            peer = None
            base = "http://127.0.0.1"
            if request is None:
                peer = ("127.0.0.1", 0)
            elif request is not _UNAVAILABLE_CALLER and request.client is not None:
                peer = (request.client.host, request.client.port)
            if request is not None and request is not _UNAVAILABLE_CALLER:
                # Origin/CSRF checks must see the original destination too,
                # including a nondefault port. No network uses this URL.
                from core.csrf import effective_scheme
                base = str(request.url.replace(
                    scheme=effective_scheme(request), path="/", query="", fragment="",
                ))
            from core.auth import DELEGATED_CONSUMER_HEADER

            headers = (
                _http_backend_headers(request, "http://127.0.0.1")
                if request is not None else {}
            )
            # Here the socket peer already represents the original caller.
            headers.pop(DELEGATED_CONSUMER_HEADER, None)
            headers.pop(_DELEGATED_CALLER_HEADER, None)
            headers.update(_delegated_request_headers(request))
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=peer),
                base_url=base,
                timeout=timeout,
                headers=headers,
                params=_http_backend_params(request),
            )
        base = _api_base()
        return httpx.AsyncClient(
            base_url=base, timeout=timeout, headers=_http_backend_headers(request, base),
            params=_http_backend_params(request),
        )

    async def _api_get(path: str, params: dict | None = None):
        async with _client(30) as c:
            r = await c.get(path, params=params)
            _raise_for_backend_status(r)
            return r.json()

    async def _api_post_form(
        path: str, data: dict, files: dict | None = None, *, timeout: float | None = None
    ):
        wait = _post_timeout_s() if timeout is None else timeout
        async with _client(wait) as c:
            r = await c.post(path, data=data, files=files or {})
            _raise_for_backend_status(r)
            return r

    async def _submit_json(path: str, body: dict, *, timeout: float | None = None):
        wait = _post_timeout_s() if timeout is None else timeout
        async with _client(wait) as client:
            response = await client.post(path, json=body)
            _raise_for_backend_status(response)
            decoded = response.json()
        return decoded

    def _request_failure(exc: Exception) -> str:
        return json.dumps({"error": f"VoiceStudio backend request failed: {exc}"})

    # ── Tools ───────────────────────────────────────────────────────────

    def _current_client_id() -> str | None:
        """The X-OmniVoice-Client-Id of the calling MCP client, if any.

        FastMCP exposes the HTTP request via its request context on the
        Streamable-HTTP transport; stdio clients (and any version where the
        accessor differs) simply resolve to None and use the backend's
        default voice."""
        request = _current_http_request(mcp)
        if request is not None:
            try:
                return request.headers.get("x-omnivoice-client-id")
            except Exception:
                pass
        return None

    @mcp.tool(title="Generate speech", annotations=creates)
    async def generate_speech(
        text: str,
        language: str | None = None,
        profile_id: str | None = None,
        instruct: str | None = None,
        speed: float = 1.0,
        steps: int = 16,
        format: str = "wav",
        paragraph_gap_ms: int = 0,
        trim_engine_silence: bool = False,
    ) -> str:
        """Generate speech audio from text.

        Inline markup: ``[pause 800ms]`` inserts silence; ``[slow]…[/slow]``,
        ``[fast]…[/fast]``, ``[emphasis]…[/emphasis]`` change the pace of a run
        and ``[spell]…[/spell]`` spells it out. Tags are never spoken.

        Args:
            text: The text to synthesize into speech.
            language: Target ISO language code or "Auto"; 646 languages are
                supported. Omit it to use the saved voice language. Passing
                "Auto" explicitly overrides that saved choice.
            profile_id: ID of a saved voice profile to clone. Omit to use this
                agent's bound voice (Settings → MCP), else the default voice.
            instruct: Style instruction (e.g. 'whisper', 'excited', 'narrator').
            speed: Speech speed multiplier (0.5–2.0, default 1.0).
            steps: Diffusion steps (8=fast/draft, 16=balanced, 32=quality).
            format: File and URL format: wav (default), ogg or opus. Both
                ogg and opus carry Opus in Ogg; requires files/both mode and ffmpeg.
            paragraph_gap_ms: Silence at each blank line (0–5000 ms, default 0
                = off). Narration usually wants 600–1000.
            trim_engine_silence: Strip the engine's own lead-in/tail silence from
                every chunk so the gaps are exactly as long as asked.

        Returns:
            JSON with audio_id, generation_time_s, audio_duration_s and the
            audio shaped by OMNIVOICE_MCP_OUTPUT_MODE: base64 WAV data
            ('resources', the default), a URL plus an optional file ('files'),
            or both ('both'). Prefer 'files' for LLM agents.
        """
        if format not in _SPEECH_FORMATS:
            raise ValueError(f"unsupported speech format {format!r}; choose wav, ogg or opus")
        if format != "wav" and _output_mode() == "resources":
            raise ValueError("Ogg/Opus output requires MCP files or both output mode")
        if format != "wav" and _base_path() is not None:
            from services.ffmpeg_utils import find_ffmpeg
            import asyncio
            if not await asyncio.to_thread(find_ffmpeg):
                raise RuntimeError("Ogg/Opus file output requires local ffmpeg; install it or set FFMPEG_PATH")
        # Per-agent voice binding (Wave 2.2): explicit arg wins; otherwise
        # resolve this client's bound profile.
        client_id = _current_client_id()
        try:
            from services import mcp_bindings
            resolved = mcp_bindings.resolve_voice(client_id, profile_id)
            profile_id = resolved.get("profile_id")
            mcp_bindings.touch_last_seen(client_id) if client_id else None
        except Exception:
            pass  # binding layer unavailable — use whatever was passed

        form = {
            "text": text,
            "speed": str(speed),
            "num_step": str(steps),
        }
        if language:
            form["language"] = language
        if profile_id:
            form["profile_id"] = profile_id
        if instruct:
            form["instruct"] = instruct
        # Sent only when set, so the request stays identical for old backends.
        if paragraph_gap_ms:
            form["paragraph_gap_ms"] = str(int(paragraph_gap_ms))
        if trim_engine_silence:
            form["trim_engine_silence"] = "true"

        r = await _api_post_form(
            "/generate", data=form, timeout=_post_timeout_s("generate", text)
        )

        audio_id = r.headers.get("X-Audio-Id", "unknown")
        gen_time = _maybe_number(r.headers.get("X-Gen-Time", "?"))
        duration = _maybe_number(r.headers.get("X-Audio-Duration", "?"))
        if format != "wav":
            if not _SAFE_AUDIO_ID.fullmatch(audio_id):
                raise ValueError("backend returned an invalid X-Audio-Id header")
            # The MCP process may run on a different host: only the backend can
            # prove the returned URL is actually encodable. Stream to avoid
            # buffering another full audio copy in the agent process.
            async with _client(300) as c:
                async with c.stream("GET", f"/audio/{audio_id}.{format}") as encoded:
                    await _raise_for_streamed_status(encoded)

        return json.dumps(await _speech_result(
            audio_id, gen_time, duration, r.content, _public_base(), format
        ))

    @mcp.tool(title="Generate music", annotations=creates)
    async def generate_music(
        prompt: str,
        lyrics: str = "",
        duration: int = 30,
        seed: int | None = None,
        score: bool = False,
        direction: dict[str, str | int] | None = None,
    ) -> str:
        """Generate a complete stereo song locally with ACE Music v1 Flash.

        Requires ACE Music v1 Flash installed and its model terms accepted in
        the app's Music workspace. The call waits for the render; a song can
        take minutes on a small GPU.

        Args:
            prompt: Description of the music (genre, mood, instruments, tempo).
            lyrics: Optional sung words; leave blank for an instrumental.
                Section tags such as ``[Verse]`` and ``[Chorus]`` are allowed.
            duration: Requested length in seconds, 1–600 (default 30).
            seed: Optional non-negative seed for a repeatable take; omit for a
                new variation. The used seed is returned.
            score: Ask the model to plan an ABC musical score before rendering.
            direction: Optional extra direction. Supported keys: genre, mood,
                instruments, bpm, key, language, gender, age, vocal range,
                personality, voice style, accent.

        Returns:
            JSON with id, audio_id, seed, audio_duration_s, format and the WAV
            shaped by OMNIVOICE_MCP_OUTPUT_MODE: wav_base64 inline
            ('resources', the default), audio_url plus an optional file under
            OMNIVOICE_MCP_BASE_PATH ('files'), or both ('both'). Prefer
            'files' for LLM agents.
        """
        from urllib.parse import urlsplit

        prompt = (prompt or "").strip()
        if not prompt:
            raise ValueError("prompt cannot be blank")
        try:
            duration = int(duration)
        except (TypeError, ValueError) as exc:
            raise ValueError("duration must be a whole number of seconds") from exc
        if not 1 <= duration <= 600:
            raise ValueError("duration must be between 1 and 600 seconds")
        if seed is not None:
            try:
                seed = int(seed)
            except (TypeError, ValueError) as exc:
                raise ValueError("seed must be a non-negative integer") from exc
            if not 0 <= seed <= 2**32 - 1:
                raise ValueError("seed must be between 0 and 4294967295")

        body: dict = {
            "prompt": prompt,
            "lyrics": lyrics or "",
            "duration": duration,
            "score": bool(score),
        }
        if seed is not None:
            body["seed"] = seed
        if direction:
            notes = {
                str(key): str(value).strip()
                for key, value in direction.items()
                if str(value).strip()
            }
            if notes:
                body["direction"] = notes

        result = await _submit_json(
            "/api/music/generate", body,
            timeout=_post_timeout_s("music", duration_s=duration),
        )
        audio_url = str(result.get("audio_url") or "")
        route = urlsplit(audio_url).path
        filename = route.rsplit("/", 1)[-1]
        audio_id = filename[:-4] if filename.endswith(".wav") else ""
        if not route.startswith("/audio/") or route.count("/") != 2 or not _SAFE_AUDIO_ID.fullmatch(audio_id):
            raise RuntimeError("VoiceStudio backend returned an invalid music audio URL")
        async with _client(300) as client:
            audio_response = await client.get(route)
            _raise_for_backend_status(audio_response)
            raw = audio_response.content
        if not raw:
            raise RuntimeError("VoiceStudio backend returned empty music audio")

        mode = _output_mode()
        out = {
            "id": result.get("id", audio_id),
            "audio_id": audio_id,
            "seed": result.get("seed"),
            "audio_duration_s": result.get("duration_s"),
            "format": "wav",
            "output_mode": mode,
        }
        if mode in ("files", "both"):
            out["audio_url"] = f"{_public_base().rstrip('/')}{route}"
            if _base_path() is not None:
                out["output_path"] = await _write_output(audio_id, raw, "wav")
            else:
                out["note"] = "set OMNIVOICE_MCP_BASE_PATH to also receive the audio as a file"
        if mode in ("resources", "both"):
            out["wav_base64"] = base64.b64encode(raw).decode("ascii")
        return json.dumps(out)

    @mcp.tool(title="List voices", annotations=read_only)
    async def list_voices() -> str:
        """List all saved voice profiles. Call this first to pick a voice.

        Returns a JSON array of profiles (id, name, kind clone/design, language,
        personality...). Pass a profile's id as ``profile_id`` to generate_speech.
        Read-only. To search the downloadable voice gallery use
        search_gallery_voices instead.
        """
        profiles = await _api_get("/profiles")
        return json.dumps(profiles)

    @mcp.tool(title="List personalities", annotations=read_only)
    async def list_personalities() -> str:
        """List voice personality presets (Narrator, Casual, News Anchor...).

        Returns JSON presets with their ``instruct`` text; pass that text as the
        ``instruct`` argument of generate_speech to change delivery style.
        Read-only.
        """
        presets = await _api_get("/personalities")
        return json.dumps(presets)

    @mcp.tool(title="List languages", annotations=read_only)
    async def list_languages() -> str:
        """List the most popular language codes (a sample of the 646 supported).

        Not exhaustive: any ISO 639 code, or "Auto", is accepted by the
        ``language`` arguments of generate_speech, transcribe and clone_voice.
        Static data, no backend call.
        """
        return _languages_json()

    @mcp.tool(title="Transcribe audio", annotations=read_only)
    async def transcribe(
        audio_base64: str | None = None,
        audio_path: str | None = None,
        language: str | None = None,
    ) -> str:
        """Transcribe spoken audio to text (local speech recognition).

        Pass exactly one of audio_base64 or audio_path. Input is capped at
        200 MB; the wait follows the backend's own ASR budget (it scales with
        the audio length), so long recordings can take minutes. Nothing is
        saved: the audio is not added to any library.

        Args:
            audio_base64: Base64-encoded audio bytes (wav/mp3/webm/m4a).
            audio_path: Path to an audio file under OMNIVOICE_MCP_BASE_PATH
                (relative to it, or absolute inside it). The base path is the
                security boundary: with none configured, paths are refused.
                Prefer this lane for LLM agents - the audio never enters the
                agent's context.
            language: Optional language hint; omit for auto-detect.

        Returns:
            JSON with the recognized text, language, and duration.
        """
        # 200 MB cap on both lanes — same spirit as voicebox's transcribe
        # gate. Keeps a buggy/hostile agent from posting an unbounded blob.
        raw, err = _read_input_audio(audio_base64, audio_path)
        if err:
            return json.dumps({"error": err})
        data = {}
        if language:
            data["language"] = language
        import asyncio
        duration_s = None
        if not os.environ.get("OMNIVOICE_MCP_TIMEOUT_S", "").strip():
            duration_s = await asyncio.to_thread(_uploaded_audio_duration, raw)
        r = await _api_post_form(
            "/transcribe", data=data,
            files={"audio": (f"audio{_sniff_audio_ext(raw)}", raw,
                             "application/octet-stream")},
            timeout=_post_timeout_s("transcribe", duration_s=duration_s),
        )
        return json.dumps(r.json())

    @mcp.tool(title="Check health", annotations=read_only)
    async def check_health() -> str:
        """Check that the VoiceStudio backend is up and which device (GPU/CPU) it uses.

        Call it first when another tool fails. Read-only.
        """
        info = await _api_get("/health")
        return json.dumps(info)

    # ── Resources ───────────────────────────────────────────────────────

    @mcp.resource("voice://{profile_id}")
    async def get_voice(profile_id: str) -> str:
        """Get details of a specific voice profile."""
        profiles = await _api_get("/profiles")
        for p in profiles:
            if p.get("id") == profile_id:
                return json.dumps(p)
        return json.dumps({"error": f"Voice profile {profile_id} not found"})

    @mcp.resource("history://recent")
    async def get_recent_history() -> str:
        """Get the 20 most recent generation history items."""
        history = await _api_get("/history")
        return json.dumps(history[:20])

    @mcp.tool(title="Clone a voice", annotations=creates)
    async def clone_voice(
        name: str,
        ref_audio_base64: str | None = None,
        ref_text: str = "",
        instruct: str = "",
        language: str = "Auto",
        ref_audio_path: str | None = None,
    ) -> str:
        """Clone a new voice profile from a reference audio sample.

        Creates a persistent profile (not idempotent: a duplicate name is
        rejected by the backend). Only clone a voice you have the right to use.

        The new voice is immediately available for use with generate_speech
        (pass the returned profile_id as the profile_id argument). Pass
        exactly one of ref_audio_base64 or ref_audio_path.

        Args:
            name: A human-friendly name for the cloned voice.
            ref_audio_base64: Base64-encoded audio (WAV, MP3, FLAC, etc.) of
                the reference voice — 5-30 seconds of clean single-speaker
                speech.
            ref_text: Optional transcript of the reference audio (improves
                quality for some engines).
            instruct: Optional style instruction (e.g. 'whisper', 'excited').
            language: Language of the reference audio (ISO code or 'Auto').
            ref_audio_path: Path to the reference audio under
                OMNIVOICE_MCP_BASE_PATH (relative to it, or absolute inside
                it); refused when no base path is configured. Prefer this
                lane for LLM agents - the clip never enters the context.

        Returns:
            JSON with the new profile's id, name, and kind.
        """
        raw, err = _read_input_audio(
            ref_audio_base64, ref_audio_path,
            label="ref_audio_base64", too_big="reference audio exceeds 200 MB limit",
        )
        if err:
            return json.dumps({"error": err})
        import httpx
        try:
            r = await _api_post_form(
                "/profiles",
                data={
                    "name": name,
                    "kind": "clone",
                    "ref_text": ref_text,
                    "instruct": instruct,
                    "language": language,
                },
                files={"ref_audio": (f"ref_audio{_sniff_audio_ext(raw)}", raw,
                                     "application/octet-stream")},
            )
            p = r.json()
        except httpx.HTTPStatusError as exc:
            # Cloning commonly fails validation (duplicate name, audio too
            # short, quality gate) — surface the backend's own detail as the
            # structured error the agent expects, not a framework traceback.
            detail = _backend_error_detail(exc.response)
            return json.dumps({"error": detail
                                        or _public_error_text(exc.response.text)
                                        or f"HTTP {exc.response.status_code}"})
        except (httpx.HTTPError, ValueError) as exc:
            # Transport failures + non-JSON success bodies (proxy error page).
            return json.dumps({"error": f"backend request failed: {exc}"})
        return json.dumps({"profile_id": p["id"], "name": p["name"], "kind": p["kind"]})

    @mcp.tool(title="Preview voice design", annotations=read_only)
    async def describe_voice(description: str) -> str:
        """Preview how a voice description maps onto the design vocabulary.

        Supported choices are gender (male, female); age (child, teenager,
        young adult, middle-aged, elderly); pitch (very low, low, moderate,
        high, very high pitch); style (whisper); and English accents
        (american, british, australian, canadian, indian, japanese, korean,
        chinese, russian, portuguese accent). For Chinese speech, a dialect
        overrides the English accent: sichuan, dongbei/northeastern chinese,
        henan, shaanxi, gansu, guilin, guizhou, jinan, ningxia, qingdao,
        shijiazhuang, or yunnan. Timbre terms such as "gravelly" and "raspy"
        and unsupported accents are ignored and returned in ``unmatched``.
        Use this before ``design_voice`` to inspect the mapping. For voices
        beyond this vocabulary, use ``clone_voice`` with reference audio.
        """
        import httpx
        try:
            mapping = await _submit_json("/design/describe", {"description": description})
        except (httpx.HTTPError, ValueError) as request_error:
            return _request_failure(request_error)
        return json.dumps(mapping)

    @mcp.tool(title="Design a voice", annotations=creates)
    async def design_voice(name: str, description: str, language: str = "Auto") -> str:
        """Create a stable design voice from a free-text description.

        The description maps to the attributes shown by ``describe_voice``.
        A description with no matching attribute is refused. The backend
        attempts to render a fixed-seed identity sample while saving; when the
        engine is unavailable, the profile remains saved and renders that
        sample on first use, preserving its identity. Pass the returned
        ``profile_id`` to ``generate_speech``.

        Args:
            name: Display name for the saved profile.
            description: Words to map onto supported design attributes, also
                saved as the profile's description.
            language: Saved ISO language code or "Auto".

        Returns:
            JSON containing the profile id, mapped attributes, and unmatched words.
        """
        import httpx
        try:
            design_map = await _submit_json("/design/describe", {"description": description})
        except (httpx.HTTPError, ValueError) as request_error:
            return _request_failure(request_error)

        ignored_words = design_map.get("unmatched", [])
        if not design_map.get("matched"):
            return json.dumps({
                "error": "No supported design trait was found. Check the text with describe_voice first.",
                "unmatched": ignored_words,
            })
        chosen_attrs = design_map.get("attrs", {})
        profile_fields = {
            "name": name,
            "kind": "design",
            "vd_states": json.dumps(chosen_attrs),
            "instruct": design_map.get("instruct", ""),
            "language": language,
            "description": description,
        }
        try:
            save_response = await _api_post_form(
                "/profiles",
                data=profile_fields,
                timeout=_post_timeout_s("generate"),
            )
        except httpx.HTTPStatusError as status_error:
            explanation = (
                _backend_error_detail(status_error.response)
                or _public_error_text(status_error.response.text)
                or f"HTTP {status_error.response.status_code}"
            )
            return json.dumps({"error": explanation})
        except httpx.HTTPError as request_error:
            return _request_failure(request_error)

        try:
            saved_profile = save_response.json()
        except ValueError as decode_error:
            return _request_failure(decode_error)
        return json.dumps({
            "profile_id": saved_profile["id"],
            "name": saved_profile["name"],
            "kind": saved_profile["kind"],
            "attrs": chosen_attrs,
            "unmatched": ignored_words,
        })

    # ── Read-only catalogue tools (wrap existing REST endpoints) ────────

    async def _read_json(path: str, params: dict | None = None):
        """GET ``path`` and return ``(data, None)`` or ``(None, error_json)``.

        Failures come back as a structured, scrubbed ``{"error": ...}`` the
        agent can act on instead of a framework traceback."""
        import httpx
        try:
            return await _api_get(path, params), None
        except httpx.HTTPStatusError as exc:
            detail = _backend_error_detail(exc.response) or f"HTTP {exc.response.status_code}"
            return None, json.dumps({"error": detail})
        except (httpx.HTTPError, ValueError) as exc:
            return None, _request_failure(exc)

    def _clamp_limit(limit: int, default: int, maximum: int) -> int:
        try:
            value = int(limit)
        except (TypeError, ValueError):
            return default
        return max(1, min(maximum, value))

    # Rows from the library tables carry local file paths; the agent may be a
    # hosted model, so every new read tool answers through ``_scrubbed``.
    _JOB_FIELDS = ("id", "type", "project_id", "status", "created_at",
                   "updated_at", "finished_at", "error")
    _MAX_INLINE_JSON_CHARS = 20_000

    def _job_summary(row: dict) -> dict:
        return {name: row.get(name) for name in _JOB_FIELDS}

    @mcp.tool(title="List engines", annotations=read_only)
    async def list_engines() -> str:
        """List the TTS, ASR and LLM engines with install/availability state.

        Use it to see which engines are installed and which one is active
        before blaming a failed generation on the model. A capability that is
        not listed for an engine is not supported. Read-only; installing or
        switching engines is done in the VoiceStudio app.
        """
        data, err = await _read_json("/engines")
        return err or json.dumps(_scrubbed(_engine_inventory(data)))

    @mcp.tool(title="Search voice gallery", annotations=read_only)
    async def search_gallery_voices(
        query: str | None = None, category: str | None = None, limit: int = 20,
    ) -> str:
        """Search the local voice gallery (reference voices already on this machine).

        Args:
            query: Case-insensitive match on name, character or description.
            category: Exact gallery category; omit for all.
            limit: Max results, 1-100 (default 20).

        Returns a JSON array of gallery entries. Gallery entries are not voice
        profiles: to speak with one, save it as a profile in the app first,
        then use list_voices. Read-only.
        """
        params = {"limit": _clamp_limit(limit, 20, 100)}
        if query:
            params["search"] = query
        if category:
            params["category"] = category
        data, err = await _read_json("/gallery/voices", params)
        return err or json.dumps(_scrubbed(data))

    @mcp.tool(title="List projects", annotations=read_only)
    async def list_projects(limit: int = 30) -> str:
        """List saved studio projects, most recently updated first.

        Args:
            limit: Max projects returned, 1-200 (default 30).

        Returns JSON rows with id, name, video_path, duration and timestamps.
        Use get_project for one project's state. Read-only.
        """
        data, err = await _read_json("/projects")
        if err:
            return err
        return json.dumps(_scrubbed(data[:_clamp_limit(limit, 30, 200)]))

    @mcp.tool(title="Get project", annotations=read_only)
    async def get_project(project_id: str) -> str:
        """Get one saved studio project by id (from list_projects).

        The project's editor ``state`` is included when it is under about 20 KB;
        a larger state is replaced by ``state_omitted`` with its size so it
        cannot flood the agent's context. Read-only.
        """
        if not _SAFE_AUDIO_ID.fullmatch(project_id or ""):
            return json.dumps({"error": "project_id must be 1-64 letters, digits, '-' or '_'"})
        data, err = await _read_json(f"/projects/{project_id}")
        if err:
            return err
        data.pop("state_json", None)
        state_text = json.dumps(data.get("state", {}))
        if len(state_text) > _MAX_INLINE_JSON_CHARS:
            data.pop("state", None)
            data["state_omitted"] = f"{len(state_text)} characters"
        return json.dumps(_scrubbed(data))

    @mcp.tool(title="List generation history", annotations=read_only)
    async def list_history(limit: int = 20) -> str:
        """List recent speech generations (newest first), without audio bytes.

        Args:
            limit: Max items, 1-50 (default 20). Text is clipped to 500
                characters per item (``text_truncated`` marks it); use
                get_generation for the full text.

        Each item has an id; the audio is served at ``/audio/<audio_id>.wav``
        on the backend. Read-only.
        """
        data, err = await _read_json("/history", {"text_limit": 500})
        if err:
            return err
        return json.dumps(_scrubbed(data[:_clamp_limit(limit, 20, 50)]))

    @mcp.tool(title="Get generation", annotations=read_only)
    async def get_generation(history_id: str) -> str:
        """Get one past generation with its full text (id from list_history). Read-only."""
        if not _SAFE_AUDIO_ID.fullmatch(history_id or ""):
            return json.dumps({"error": "history_id must be 1-64 letters, digits, '-' or '_'"})
        data, err = await _read_json(f"/history/{history_id}")
        return err or json.dumps(_scrubbed(data))

    @mcp.tool(title="List dubbing history", annotations=read_only)
    async def list_dub_history() -> str:
        """List the most recent saved dubbing jobs (up to 30), without segment data.

        Each row has the job id, source filename, duration, language and the
        dubbed tracks available. Read-only.
        """
        data, err = await _read_json("/dub/history")
        return err or json.dumps(_scrubbed(data))

    # ── Dubbing: async, job-id based ────────────────────────────────────

    @mcp.tool(title="Start dub (ingest media)", annotations=creates)
    async def start_dub_prep(
        media_path: str,
        input_type: str = "video",
        source_lang: str | None = None,
        separate_background: bool = True,
    ) -> str:
        """Start dubbing: ingest a local video/audio file and return immediately.

        This is the first, asynchronous stage of a dub. VoiceStudio copies the
        file into a new dub job, extracts the audio and (optionally) separates
        speech from background sound. It does NOT transcribe, translate or
        render the dub: those stages continue in the VoiceStudio app on the
        returned ``job_id``. Poll ``get_job_status(task_id)`` until the status is
        ``done``; it never blocks.

        Args:
            media_path: Video or audio file under OMNIVOICE_MCP_BASE_PATH
                (relative to it, or absolute inside it). Refused when no base
                path is configured or the path escapes it.
            input_type: "video" (default) or "audio" (audio-only dub).
            source_lang: Optional spoken-language hint (ISO code); omit to detect.
            separate_background: Split speech from background music/effects
                (default true; slower, better dub).

        Returns:
            JSON with job_id, task_id and filename, or an ``error``.
        """
        import httpx

        if input_type not in ("video", "audio"):
            return json.dumps({"error": "input_type must be 'video' or 'audio'"})
        try:
            fd, resolved = _open_under_base(media_path, os.O_RDONLY)
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        except FileNotFoundError:
            return json.dumps({"error": f"no such file under OMNIVOICE_MCP_BASE_PATH: {media_path!r}"})
        except OSError as exc:
            return json.dumps({"error": _public_error_text(
                f"could not safely read {media_path!r}: {exc}")})
        # The confined descriptor is streamed to the backend; the file is
        # never buffered whole in this process (videos are far past 200 MB).
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if info.st_size == 0:
                return json.dumps({"error": f"{media_path!r} is empty"})
            form = {
                "input_type": input_type,
                "separate_background": "true" if separate_background else "false",
            }
            if source_lang:
                form["source_lang"] = source_lang
            try:
                response = await _api_post_form(
                    "/dub/upload", data=form,
                    files={"video": (os.path.basename(resolved), handle,
                                     "application/octet-stream")},
                    timeout=max(_post_timeout_s(), 600.0),
                )
                accepted = response.json()
            except httpx.HTTPStatusError as exc:
                detail = _backend_error_detail(exc.response) or f"HTTP {exc.response.status_code}"
                return json.dumps({"error": detail})
            except (httpx.HTTPError, ValueError) as exc:
                return _request_failure(exc)
        return json.dumps(_scrubbed({
            "job_id": accepted.get("job_id"),
            "task_id": accepted.get("task_id"),
            "filename": accepted.get("filename"),
            "next": "poll get_job_status(task_id); continue the dub in the VoiceStudio app",
        }))

    @mcp.tool(title="List background jobs", annotations=read_only)
    async def list_jobs(status: str | None = None, limit: int = 20) -> str:
        """List background jobs (dub prep, renders...), newest first.

        Args:
            status: "active" (pending + running), or one of pending, running,
                done, failed, cancelled; omit for all.
            limit: Max jobs, 1-100 (default 20).

        Returns a JSON array of {id, type, project_id, status, created_at,
        updated_at, finished_at, error}. Read-only.
        """
        allowed = {"active", "pending", "running", "done", "failed", "cancelled"}
        if status and status not in allowed:
            return json.dumps({"error": f"status must be one of {sorted(allowed)}"})
        params = {"limit": _clamp_limit(limit, 20, 100)}
        if status:
            params["status"] = status
        data, err = await _read_json("/jobs", params)
        if err:
            return err
        return json.dumps(_scrubbed([_job_summary(row) for row in data]))

    @mcp.tool(title="Get job status", annotations=read_only)
    async def get_job_status(job_id: str) -> str:
        """Check one background job, e.g. the ``task_id`` from start_dub_prep.

        Returns {id, type, status, created_at, updated_at, finished_at, error}
        plus ``meta`` when small. ``status`` is pending, running, done, failed
        or cancelled; a failed job explains itself in ``error``. Cheap, never
        waits: call it again later. Read-only.
        """
        if not _SAFE_AUDIO_ID.fullmatch(job_id or ""):
            return json.dumps({"error": "job_id must be 1-64 letters, digits, '-' or '_'"})
        data, err = await _read_json(f"/jobs/{job_id}")
        if err:
            return err
        result = _job_summary(data)
        try:
            meta = json.loads(data.get("meta_json") or "{}")
        except ValueError:
            meta = {}
        if meta and len(json.dumps(meta)) <= 4000:
            result["meta"] = meta
        return json.dumps(_scrubbed(result))

    # ── More resources ──────────────────────────────────────────────────

    @mcp.resource("voices://all", mime_type="application/json")
    async def voices_resource() -> str:
        """All saved voice profiles (same data as list_voices)."""
        return json.dumps(_scrubbed(await _api_get("/profiles")))

    @mcp.resource("languages://popular", mime_type="application/json")
    async def languages_resource() -> str:
        """Popular language codes and how to address the other 600+."""
        return _languages_json()

    @mcp.resource("engines://installed", mime_type="application/json")
    async def engines_resource() -> str:
        """TTS / ASR / LLM engine inventory (same data as list_engines)."""
        return json.dumps(_scrubbed(_engine_inventory(await _api_get("/engines"))))

    @mcp.resource("projects://recent", mime_type="application/json")
    async def projects_resource() -> str:
        """The 30 most recently updated studio projects."""
        return json.dumps(_scrubbed((await _api_get("/projects"))[:30]))

    # ── Prompts ─────────────────────────────────────────────────────────

    @mcp.prompt(title="Narrate a script")
    def narrate_script(script: str, voice: str = "", style: str = "") -> str:
        """Turn a script into narration audio with a chosen voice."""
        voice_step = (
            f"Find the voice named {voice!r} with list_voices and use its id as profile_id."
            if voice else
            "Call list_voices; pick the best-fitting voice, or omit profile_id for the default."
        )
        style_step = f" Use instruct={style!r}." if style else ""
        return (
            "Narrate the script below with VoiceStudio.\n"
            f"1. {voice_step}\n"
            "2. Call generate_speech with the script as text, paragraph_gap_ms=800 "
            f"and trim_engine_silence=true.{style_step} Split scripts longer than "
            "a few thousand characters into sections and call it once per section.\n"
            "3. Report each audio_id and its output_path or audio_url; do not paste audio data.\n\n"
            f"Script:\n{script}"
        )

    @mcp.prompt(title="Dub a video")
    def dub_video(media_path: str, target_language: str = "", source_language: str = "") -> str:
        """Start dubbing a local video and track its progress."""
        target = f" The dub target is {target_language}." if target_language else ""
        source = f", source_lang={source_language!r}" if source_language else ""
        return (
            f"Dub the media file {media_path!r} with VoiceStudio.{target}\n"
            "1. Call check_health to confirm the backend is up.\n"
            f"2. Call start_dub_prep(media_path={media_path!r}{source}). It only ingests the "
            "file and returns job_id and task_id at once; the path must be under "
            "OMNIVOICE_MCP_BASE_PATH.\n"
            "3. Poll get_job_status(task_id) every 10-30 seconds until status is done or "
            "failed. On failure, show the error.\n"
            "4. Tell the user the job_id: transcription, translation and rendering "
            "continue in the VoiceStudio app (Dub), where the job is already open in "
            "history (list_dub_history)."
        )

    @mcp.prompt(title="Clone a voice from a sample")
    def clone_voice_from_sample(sample_path: str, name: str) -> str:
        """Create a voice profile from a local reference recording."""
        return (
            f"Create a voice called {name!r} from the recording {sample_path!r}.\n"
            "Confirm the user has the right to clone this voice. Then:\n"
            f"1. Call transcribe(audio_path={sample_path!r}) to get the reference text.\n"
            f"2. Call clone_voice(name={name!r}, ref_audio_path={sample_path!r}, "
            "ref_text=<that text>).\n"
            "3. Verify with generate_speech using the returned profile_id and a short sentence."
        )

    return mcp


class _BareMcpPath:
    """ASGI endpoint for exactly ``/mcp``: re-dispatch as ``/mcp/``.

    A class instance (not a function) so Starlette's ``Route`` treats it as a
    raw ASGI app with no method restriction — GET (SSE), POST and DELETE all
    reach the Streamable-HTTP transport. Re-entering the router keeps the
    mount's own path/root_path handling instead of re-implementing it.
    """

    def __init__(self, router) -> None:
        self._router = router

    async def __call__(self, scope, receive, send) -> None:
        scope = dict(scope)
        scope["path"] = scope["path"] + "/"
        raw = scope.get("raw_path")
        if isinstance(raw, (bytes, bytearray)):
            path, sep, query = bytes(raw).partition(b"?")
            scope["raw_path"] = path + b"/" + sep + query
        await self._router(scope, receive, send)


def mount_mcp(app) -> bool:
    """Best-effort sub-mount of the MCP Streamable-HTTP app at /mcp.

    Returns True on success, False on any failure. Contains SystemExit as
    well as Exception (#1156): an integration dependency written as a CLI
    can call sys.exit, and that must degrade to "/mcp disabled" — never
    take down backend startup (same exit-containment class as the engine
    boundary, #1143).
    """
    try:
        mcp = create_mcp_server(app)
        mcp_app = mcp.streamable_http_app()
        app.state.mcp_session_manager = mcp.session_manager
        # Network Sharing can safely admit this machine's LAN Host headers
        # while its PIN gate is active, then remove them again on disable.
        app.state.mcp_transport_security = mcp.settings.transport_security
        from core.mcp_remote_auth import McpRemoteBearerGate

        app.mount("/mcp", McpRemoteBearerGate(mcp_app))
        # The mount only matches "/mcp/..."; a bare "/mcp" would fall through
        # to the SPA StaticFiles mount at "/" (405 on POST) or, without a
        # built SPA, to a 307 that many MCP clients won't re-POST. Serve the
        # published "/mcp" URL directly, for every method, ahead of "/".
        from starlette.routing import Route
        app.router.routes.append(
            Route("/mcp", endpoint=_BareMcpPath(app.router), include_in_schema=False)
        )
        app.state.mcp_bearer_gate_mounted = True
        logger.info("MCP app mounted at /mcp")
        return True
    except (Exception, SystemExit) as err:  # noqa: BLE001
        logger.info("MCP server not mounted (%s); /mcp disabled.", err)
        return False


# ── CLI entrypoint ──────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="VoiceStudio MCP Server")
    parser.add_argument(
        "--sse", action="store_true",
        help="Use SSE transport instead of stdio (for remote agents)",
    )
    parser.add_argument(
        "--port", type=int, default=8765,
        help="Port for SSE transport (default: 8765)",
    )
    args = parser.parse_args()

    # `python -m backend.mcp_server` runs from the repo root, where the
    # backend's own packages (services.*, core.*) are not importable; the
    # embedded mount runs with backend/ on sys.path already.
    _backend_dir = os.path.dirname(os.path.abspath(__file__))
    if _backend_dir not in sys.path:
        sys.path.insert(0, _backend_dir)

    try:
        mcp = create_mcp_server()
    except ImportError as e:
        # Standalone run: a missing SDK is fatal, and a nonzero exit is the
        # right contract for a CLI (the embedded path uses mount_mcp above).
        logger.exception("%s", e)
        sys.exit(1)

    if args.sse:
        logger.info("Starting MCP server on SSE transport, port %d", args.port)
        # FastMCP.run() takes no port: the SSE server listens on settings.port.
        mcp.settings.port = args.port
        mcp.run(transport="sse")
    else:
        logger.info("Starting MCP server on stdio transport")
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
