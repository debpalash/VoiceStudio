"""Data-independent error metadata safe for API and streaming responses."""
from __future__ import annotations

import logging
import os
from typing import Any

_PROVIDER_DETAILS = {
    "auth": "Authentication failed. Check the provider API key.",
    "not_found": "Provider or model not found. Check the model and Base URL.",
    "rate_limit": "The provider rate limit was reached. Try again later.",
    "quota": "The provider's quota is used up. Wait for it to reset or raise the plan limit.",
    "network": "The provider could not be reached. Check the connection and Base URL.",
    "config": "Configure the provider before using it.",
    "error": "The provider request failed. Try again.",
}


def exception_origin(error: object) -> str:
    """Where a failure was raised, as ``module:function:line`` plus the cause type.

    The streaming/engine failure log line deliberately withholds the exception
    message (it can carry a path or a secret), which left every auto-filed
    "Generation failed" report (#2895, #2684, #2666, #2626, #2622, #2580)
    without anything to triage: different faults wrote the same line. The
    innermost frame's importable module name, function and line number are
    source-code identifiers, and the exception types along the ``__cause__`` /
    ``__context__`` chain are Python types; neither can contain user text.
    Never raises.
    """
    try:
        if not isinstance(error, BaseException):
            return ""
        tail = error.__traceback__
        while tail is not None and tail.tb_next is not None:
            tail = tail.tb_next
        parts = []
        if tail is not None:
            module = str(tail.tb_frame.f_globals.get("__name__", "?"))
            parts.append(f"at={module}:{tail.tb_frame.f_code.co_name}:{tail.tb_lineno}")
        chain, seen, current = [], 0, error.__cause__ or error.__context__
        while current is not None and seen < 4:
            chain.append(type(current).__name__)
            current = current.__cause__ or current.__context__
            seen += 1
        if chain:
            parts.append("caused_by=" + ">".join(chain))
        return "; ".join(parts)
    except Exception:  # noqa: BLE001 - diagnostics must not replace the failure
        return ""


def provider_failure(kind: str) -> dict[str, str]:
    """Return a stable provider error class and remediation message."""
    safe_kind = kind if kind in _PROVIDER_DETAILS else "error"
    return {"kind": safe_kind, "detail": _PROVIDER_DETAILS[safe_kind]}


#: Exception names of the OpenAI SDK, requests/httpx and deep-translator.
_PROVIDER_KIND_BY_NAME = {
    **dict.fromkeys((
        "APIConnectionError", "APITimeoutError", "ConnectError", "ConnectTimeout",
        "ConnectionError", "ConnectionResetError", "ProxyError", "ReadTimeout",
        "Timeout", "TimeoutError", "URLError",
    ), "network"),
    **dict.fromkeys(("AuthenticationError", "AuthorizationException"), "auth"),
    "NotFoundError": "not_found",
    **dict.fromkeys(("RateLimitError", "TooManyRequests"), "rate_limit"),
    "QuotaExceededException": "quota",
}


def provider_failure_kind(error: BaseException) -> str:
    """Kind of a provider-call failure, as :func:`provider_failure` takes it.

    Status codes win when the client library provides one; exception names catch
    the failures without one (DNS, refused, timeout).
    """
    from urllib.error import HTTPError

    status = error.code if isinstance(error, HTTPError) else getattr(error, "status_code", None)
    if status is None:
        status = getattr(error, "status", None)  # our TranslationProviderError
    # 456 is DeepL's "quota used up".
    by_status = {401: "auth", 403: "auth", 404: "not_found", 429: "rate_limit", 456: "quota"}
    if status in by_status:
        return by_status[status]
    return _PROVIDER_KIND_BY_NAME.get(type(error).__name__, "error")


def translation_failure_cause(error: BaseException) -> str:
    """Why a translator failed, in a word that is safe to log and to share.

    A failure topic (``DISK_FULL``) or a provider kind (``network``). Never the
    message: a translator's error can quote the sentence, even inside a web
    address (``.../m?q=the+sentence``).
    """
    from core.failure import _CONTEXT_FREE_HINT_CLASSES, classify

    try:
        topic = classify(error)
    except Exception:  # noqa: BLE001 - a diagnosis must not replace the failure
        topic = ""
    if topic in _CONTEXT_FREE_HINT_CLASSES or topic == "HF_MIRROR_UNREACHABLE":
        return topic
    return provider_failure_kind(error)


def translation_cause_detail(cause: str) -> str:
    """VoiceStudio's own sentence for a :func:`translation_failure_cause`."""
    from core.failure import public_hint_for_topic

    if cause == "empty":
        return "The translator returned no usable text. Try again or choose another one."
    if cause == "network":
        # Google or DeepL have no Base URL to check.
        return "The translator could not be reached. Check the internet connection, or that its server runs."
    if cause in _PROVIDER_DETAILS:
        return _PROVIDER_DETAILS[cause]
    return public_hint_for_topic(cause) or _PROVIDER_DETAILS["error"]


_CPU_GENERATION_TIMEOUT_DETAIL = (
    "Generation ran out of time on this computer's CPU, which renders much "
    "more slowly than a GPU. The backend is still running. To get it through: "
    "try a shorter passage, pick a CPU-tuned engine (OmniVoice GGUF or "
    "Supertonic-3), or raise \"CPU budget\" in Settings → Performance & Device "
    "and restart the backend."
)


def _reference_transcript_required_detail() -> str:
    """Owned remedy for a transcript-less clone, shared with the 400 detail."""
    from core.failure import REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE

    return REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE


def _compiled_inference_abandoned_detail() -> str:
    from core.failure import COMPILED_INFERENCE_ABANDONED_MESSAGE

    return COMPILED_INFERENCE_ABANDONED_MESSAGE


def stream_failure(code: str, *, device: str | None = None) -> dict[str, object]:
    """Return stable stream metadata selected only from an internal code.

    ``device`` (the dispatch's effective device family) only selects between
    fixed VoiceStudio-owned wordings — it is never echoed. A CPU timeout is
    "this machine is slow", not "your passage is too long", so it names the
    concrete remedies for that case (#2609).
    """
    failures: dict[str, dict[str, object]] = {
        "generation_busy": {
            "code": "generation_busy",
            "detail": "Generation capacity is busy. Try again shortly.",
            "retryable": True,
        },
        "generation_timeout": {
            "code": "generation_timeout",
            "detail": (
                "Generation exceeded the compute-time limit. The backend is "
                "still running; try a shorter passage, or raise the "
                "compute-time budget in Settings → Performance & Device."
            ),
            "retryable": True,
        },
        "invalid_request": {
            "code": "invalid_request",
            "detail": "The generation request could not be processed.",
            "retryable": False,
        },
        "reference_transcript_required": {
            "code": "reference_transcript_required",
            # Same owned wording the 400 detail carries (core.failure's
            # ReferenceTranscriptRequiredError default) — #4223.
            "detail": _reference_transcript_required_detail(),
            "retryable": False,
        },
        "generation_occupied": {
            "code": "generation_occupied",
            # An abandoned render still holds the compile thread (#4705);
            # retrying succeeds once it ends, or after a backend restart.
            "detail": _compiled_inference_abandoned_detail(),
            "retryable": True,
        },
        "generation_failed": {
            "code": "generation_failed",
            "detail": "Generation failed. Check the selected engine and try again.",
            "retryable": True,
        },
        "transcription_failed": {
            "code": "transcription_failed",
            "detail": "Transcription failed. Check the selected ASR engine and try again.",
            "retryable": True,
        },
        "transcription_memory": {
            "code": "transcription_memory",
            "detail": (
                "Transcription ran out of GPU memory. Close other GPU apps or "
                "Flush models, then try again; VoiceStudio will use CPU when "
                "the remaining GPU memory is too low."
            ),
            "retryable": True,
        },
        "transcription_timeout": {
            "code": "transcription_timeout",
            "detail": (
                "Transcription timed out while the backend is running. Increase "
                "OMNIVOICE_TRANSCRIBE_CHUNK_TIMEOUT_S or select the "
                "faster-whisper-isolated engine, then try again."
            ),
            "retryable": True,
        },
        "transcription_media_tool": {
            "code": "transcription_media_tool",
            "detail": (
                "Transcription needs ffmpeg, which VoiceStudio could not find or "
                "run. Open Settings → Audio tools and use Download/Repair, or "
                "install ffmpeg (macOS: brew install ffmpeg; Windows: winget "
                "install Gyan.FFmpeg; Linux: your package manager) and restart "
                "VoiceStudio. You can also point FFMPEG_PATH at an ffmpeg binary."
            ),
            "retryable": True,
        },
        "transcription_disk_full": {
            "code": "transcription_disk_full",
            "detail": (
                "Transcription stopped because the disk is full. Free space on "
                "the drive that holds VoiceStudio's data, model cache or temp "
                "folder (Settings → Storage shows disk usage and clears "
                "temporary files), then try again."
            ),
            "retryable": True,
        },
        "transcription_pipe_lost": {
            "code": "transcription_pipe_lost",
            "detail": (
                "The backend lost its output pipe to the app while transcribing "
                "(broken pipe). Restart VoiceStudio and try again."
            ),
            "retryable": True,
        },
    }
    failure = dict(failures.get(code, failures["generation_failed"]))
    if code == "generation_timeout" and str(device or "").lower() == "cpu":
        failure["detail"] = _CPU_GENERATION_TIMEOUT_DETAIL
    return failure


def _exception_chain(error: object, limit: int = 8):
    """The exception, then its ``__cause__``/``__context__`` links (bounded)."""
    seen: set[int] = set()
    while isinstance(error, BaseException) and id(error) not in seen and len(seen) < limit:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def transcription_failure_code(error: object) -> str:
    """Stable ``stream_failure`` code for a private ASR chunk exception.

    Only the exception's type, errno and filename are inspected locally; the
    caller ships a VoiceStudio-owned message for the returned code, never the
    exception text. A missing/unrunnable ffmpeg (``[Errno 2] ... 'ffmpeg'``,
    ``[WinError 193]``, :class:`MediaToolUnavailableError`) and a closed stdio
    pipe (``[Errno 32] Broken pipe``) each have a different remedy, so they must
    not collapse into the generic "check the selected ASR engine" reply (#2404,
    #2405).
    """
    import errno

    from services.ffmpeg_utils import MediaToolUnavailableError

    try:
        from core.failure import is_disk_full_error

        # Every chunk write (temp WAV, model cache) fails the same way until
        # space is freed; "check the selected ASR engine" sends the user to the
        # wrong place.
        if is_disk_full_error(error if isinstance(error, BaseException) else str(error)):
            return "transcription_disk_full"
    except Exception:  # noqa: BLE001 — classification must never raise
        pass
    pipe = False
    for exc in _exception_chain(error):
        if isinstance(exc, MediaToolUnavailableError):
            return "transcription_media_tool"
        if isinstance(exc, OSError):
            name = os.path.basename(str(exc.filename or "")).lower()
            if name.startswith(("ffmpeg", "ffprobe")) and (
                exc.errno in (errno.ENOENT, errno.ENOEXEC, errno.EACCES)
                or getattr(exc, "winerror", None) in (2, 193)
            ):
                return "transcription_media_tool"
        low = str(exc).lower()
        try:
            from core.failure import _is_missing_media_tool

            if _is_missing_media_tool(low):
                return "transcription_media_tool"
        except Exception:  # noqa: BLE001 — classification must never raise
            pass
        if isinstance(exc, BrokenPipeError) or "broken pipe" in low or "[errno 32]" in low:
            pipe = True
    return "transcription_pipe_lost" if pipe else "transcription_failed"


def stream_generation_failure(error: BaseException | object) -> dict[str, object]:
    """``generation_failed`` stream metadata, enriched with the actual cause.

    The bare "Generation failed. Check the selected engine and try again." is
    the floor for an *unrecognized* failure. When the private exception DOES
    classify to a known failure class — a corrupt model cache, an unreachable
    Hugging Face mirror, a missing ffmpeg/ffprobe, a Windows paging-file limit,
    a SOCKS/TLS proxy problem, … — the stable VoiceStudio-owned remediation for
    that class is appended so the user can self-diagnose instead of guessing
    which engine or which failure. This is the same enrichment the classic
    (non-streaming) ``/generate`` 500 already gets via
    :func:`public_exception_response`; the in-band streaming error frame
    replaces the global 500 handler for a streaming request and used to bypass
    it entirely (#1607).

    Only VoiceStudio-owned constants are copied — never a substring of
    ``error`` (Constitution I). Never raises: a diagnosis failure must not
    replace the failure being diagnosed.
    """
    try:
        from core.failure import is_compiled_inference_abandoned

        occupied = is_compiled_inference_abandoned(error)
    except Exception:  # noqa: BLE001 — classification must never raise
        occupied = False
    if occupied:
        # Not a failure of this request: an earlier, abandoned render still
        # holds the model, so the owned wait/restart remedy replaces the
        # "check the selected engine" floor (#4705).
        payload = stream_failure("generation_occupied")
        payload["error_class"] = type(error).__name__
        payload["retry_after"] = 30
        return payload
    payload = stream_failure("generation_failed")
    if isinstance(error, BaseException):
        # The exception's TYPE NAME, never its message. Two failures that both
        # render the floor message "Generation failed. Check the selected
        # engine and try again." are indistinguishable in an auto-filed report,
        # so every unclassified streaming failure arrives as the same issue and
        # none of them can be triaged (#1800). A class name is VoiceStudio-safe
        # by the same reasoning that already puts it on the wire as
        # `error_class` in the dub routes and on the analytics allowlist: it is
        # a Python type, not user text, and no substring of `error` is copied.
        payload["error_class"] = type(error).__name__
    try:
        enriched = public_exception_response(error, fallback=str(payload["detail"]))
        from core.failure import is_terminal_failure_topic

        is_terminal = is_terminal_failure_topic(enriched.get("docs_topic"))
    except Exception:
        return payload
    hint = enriched.get("hint")
    if hint:
        payload["detail"] = enriched["detail"]
        payload["hint"] = hint
        topic = enriched.get("docs_topic")
        if topic:
            payload["docs_topic"] = topic
            if is_terminal:
                payload["terminal"] = True
                payload["retryable"] = False
            try:
                from core import error_docs_map

                url = error_docs_map.ERROR_DOCS.get(topic, "")
            except Exception:
                url = ""
            if url:
                payload["docs_url"] = url
    return payload


def public_failure(
    logger: logging.Logger,
    log_message: str,
    error: BaseException | object,
    *,
    response: str,
    traceback: bool = False,
) -> str:
    """Log fixed failure metadata and return a fixed public failure message.

    ``response`` must be authored by VoiceStudio, never derived from ``error``.
    The helper intentionally does not attempt to redact exception text: a
    deny-list cannot cover arbitrary secrets, paths, source lines or nested
    tracebacks.
    """
    del traceback
    error_class = type(error).__name__ if isinstance(error, BaseException) else "Failure"
    origin = exception_origin(error)
    logger.error(
        "%s (class=%s%s; details withheld)",
        log_message, error_class, f"; {origin}" if origin else "",
    )
    return response


def public_engine_health(ok: bool, diagnostic: Any) -> str:
    """Map an engine-owned health diagnostic to a stable response message."""
    del diagnostic
    return "Healthy" if ok else "Engine unavailable; check the backend log for details."


def classified_request_detail(message: str) -> dict[str, str] | None:
    """Structured 400 detail for a request failure of a known class, else None.

    ``{"docs_topic", "message", "hint"}`` lets the desktop app show its
    localized copy and the class's in-app fix (#2929/#2678) instead of the
    English sentence, and puts the topic in the bug report. Every classified
    class qualifies, so a class added to the taxonomy needs no route change.
    Values are VoiceStudio-owned constants only — never ``message`` itself.
    """
    from core.failure import classify, public_hint_for_failure

    topic = classify(message)
    hint = public_hint_for_failure(topic, message) if topic else ""
    if not hint:
        return None
    return {"docs_topic": topic, "message": hint, "hint": hint}


def public_exception_response(error: BaseException, *, fallback: str) -> dict[str, str]:
    """Return fixed remediation selected by a stable failure taxonomy.

    Classification may inspect the private diagnostic locally, but response
    values come exclusively from VoiceStudio-owned constants. No substring of
    ``error`` is copied into the payload.

    Every caller is a CONTEXT-FREE surface — the global 500 handler, the
    streaming generate error frame, the dub GPU-OOM 503 — so the topic is
    filtered through ``failure._CONTEXT_FREE_HINT_CLASSES`` before its hint is
    attached. Without that filter a topic whose trigger is a generic phrase
    stamps a confidently wrong remediation on an unrelated failure: #1943 is a
    macOS mlx-audio TTS 500 that came back advising the user that "the
    connection to the video server dropped mid-download", because
    VIDEO_DOWNLOAD_NETWORK triggers on a bare "timed out" / "connection
    reset". The allowlist already existed and already named that class as the
    example of what must not appear here; only :func:`failure.append_hint`
    honoured it, and this helper replaced ``append_hint`` on the 500 path
    without carrying the rule across.

    HF_MIRROR_UNREACHABLE is allowed alongside it: its hint is dynamic (it
    names the configured mirror) and its trigger requires that a mirror is
    configured at all, so it cannot fire on an unrelated failure (#874).

    The EXCEPTION is classified, not ``str(error)`` (#2462). The two memory
    classes are the ones a message cannot carry — a bare ``MemoryError()`` has
    an empty message, and the generate router re-raises OOMs as its own "ran
    out of memory" prose — so stringifying first lost exactly the evidence that
    identifies them. ``classify`` still accepts a plain string, so this is the
    only behavior that changes.
    """
    from core.failure import _CONTEXT_FREE_HINT_CLASSES, classify, public_hint_for_failure

    try:
        topic = classify(error)
        if topic and topic not in _CONTEXT_FREE_HINT_CLASSES and topic != "HF_MIRROR_UNREACHABLE":
            topic = ""
        hint = public_hint_for_failure(topic, error) if topic else ""
    except Exception:
        topic = ""
        hint = ""
    payload = {"detail": f"{fallback} {hint}".strip()}
    if topic and hint:
        payload.update({"docs_topic": topic, "hint": hint})
    return payload


# ── Engine model load / download failure (#2298) ─────────────────────────────
# An adapter engine fetches its weights lazily on first use, so /generate and
# /v1/audio/speech warm it under the model-LOAD budget before the generate
# clock starts (#1033). That warm-up translated only a TIMEOUT into an
# actionable reply. A download that FAILED — the mirror unreachable, DNS gone,
# the connection refused, the body truncated, the cache corrupt — escaped the
# route and reached the global 500 handler, which could only say "VoiceStudio
# hit an internal error": it named neither the engine nor the fact that a model
# download was the thing that broke. #2298 is that report (KittenTTS, first
# generate, an unreachable mirror). A download that stalls and a download that
# fails are the same event to the user, so they now get the same treatment.


def model_load_failure(engine_id: str, error: BaseException) -> dict[str, object]:
    """Fixed, actionable metadata for an engine whose model would not load.

    Opens with the same sentence shape as the load-TIMEOUT sibling on both
    routes, then appends whatever the shared taxonomy can say about THIS
    failure — an unreachable mirror points at the mirror setting, a corrupt
    cache names the repair — reusing ``public_exception_response`` so the
    context-free hint allowlist (#1943) applies here too.

    Only VoiceStudio-owned constants reach the payload; no substring of
    ``error`` is copied (Constitution I). The exception's TYPE NAME rides along
    as ``error_class`` so two load failures that render the same sentence are
    still distinguishable in an auto-filed report (the #1800 reasoning).

    Never raises: a diagnosis failure must not replace the failure being
    diagnosed.
    """
    engine = (str(engine_id) if engine_id else "").strip() or "the selected engine"
    base = (
        f"TTS engine '{engine}' could not load its model. On a first run this is "
        f"the weight download failing rather than generation — check the engine's "
        f"Weights list in Model Catalogue, then retry."
    )
    try:
        payload: dict[str, object] = dict(
            public_exception_response(error, fallback=base)
        )
    except Exception:  # pragma: no cover — diagnosis must never mask the fault
        payload = {"detail": base}
    try:
        if isinstance(error, BaseException):
            payload["error_class"] = type(error).__name__
    except Exception:  # pragma: no cover
        pass
    return payload
