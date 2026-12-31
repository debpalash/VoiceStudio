"""
ASR adapter interface — Phase 3.3 (ROADMAP.md).

One protocol, multiple engines. Today we ship:

    • FasterWhisperBackend — CTranslate2-based (the engine WhisperX uses).
                            Default on Linux, Windows, mac-Intel. Also fast
                            on mac-ARM so we use it as the cross-platform
                            baseline and only prefer MLX on mac-ARM when
                            explicitly installed.
    • MLXWhisperBackend   — mlx-whisper on Apple Silicon. Optional speedup,
                            only available when mlx wheels install (mac-ARM).
    • PyTorchWhisperBackend — last-resort fallback using the existing
                            `_asr_pipe` on the TTS model.

Both return the raw Whisper output dict so `services.segmentation.
segment_transcript(...)` can keep working unchanged — new backends normalise
their output to the `{"chunks": [{"text", "timestamp": (start, end)}]}`
shape the segmenter expects.

Selection via `OMNIVOICE_ASR_BACKEND` (default: auto-detect, prefers
faster-whisper because it's available on every platform we ship to).
"""
from __future__ import annotations

import asyncio
import inspect
import ipaddress
import logging
import math
import os
import re
import sys
import contextlib
import contextvars
import functools
import threading
import time
import weakref
from urllib.parse import urlsplit
from services.asr_switch import ASR_ENABLED_PREF, asr_enabled, tts_asr_preload_requested
from core import import_probe
from services.dictation_common import _sherpa_result
from utils.containment import contain_system_exit
from core.asr_budget import transcribe_budget_s

from abc import ABC, abstractmethod
from collections import OrderedDict
from typing import TYPE_CHECKING, Iterator, Optional

if TYPE_CHECKING:
    from collections.abc import Callable

    from services.asr_vocabulary import Vocabulary

from services.inference_cancellation import InferenceCancelled, raise_if_cancelled

logger = logging.getLogger("omnivoice.asr")

# A single ASR transcribe must never block a request indefinitely. The chunked
# dub pipeline already bounds each chunk (OMNIVOICE_TRANSCRIBE_CHUNK_TIMEOUT_S);
# the *whole-file* paths (dub QC re-transcribe, dictation, OpenAI-compat) ran
# unbounded, so a slow/stuck transcribe — e.g. large-v3 on a VRAM-starved GPU
# where the resident TTS model contends for memory — hung the request *and* tied
# up a GPU-pool worker, surfacing in the UI as the misleading "can't reach the
# local backend" (TamKieu / Vietnam report). Bound them so a hang becomes a fast,
# actionable error instead. Whole-file callers supply local duration or a path;
# the shared budget grows with recording length while this remains its floor.
ASR_TRANSCRIBE_TIMEOUT_S = transcribe_budget_s()


class ASRTimeoutError(TimeoutError):
    """Raised when a transcription exhausts its finite execution deadline.

    Carries a user-actionable message: the backend is alive (this is not a
    connection failure) — the ASR model is too heavy for the available compute.
    """


def reset_pool_after_wedge(executor, *, what: str = "ASR") -> bool:
    """Abandon a GPU pool whose worker is wedged on a timed-out transcribe (#730).

    This is opt-in recovery for a caller whose backing process can be safely
    terminated. In-process inference keeps its worker accounted for until the
    native call exits; whole-file and chunk guards retain that default (#1669).

    Best-effort: an executor without ``reset()`` (a plain ThreadPoolExecutor in
    tests) is a no-op, and a failing reset never raises — this runs on the very
    failure path it's trying to recover from. Returns True when a reset ran.
    """
    _reset = getattr(executor, "reset", None)
    if not callable(_reset):
        return False
    try:
        _reset()
        logger.warning(
            "%s transcribe wedged — abandoned the GPU-pool worker to restore "
            "capacity (#730).", what,
        )
        return True
    except Exception:
        logger.exception("GPU pool reset after %s timeout failed", what)
        return False


# ── Consecutive-timeout streak → recommend the crash-isolated engine ────────
# A timed-out CTranslate2/whisperx thread keeps its worker and VRAM until the
# native call exits. When guarded transcribes keep timing out back-to-back in
# one session, the durable fix is the crash-isolated sidecar engine
# (services.subprocess_asr, #393), whose child process CAN be hard-killed to
# reclaim the hung call and its VRAM. We only *recommend* it (log + error
# message); we never switch engines automatically (owner rule: no silent
# behavior divergence).
_TIMEOUT_STREAK_FOR_ISOLATED_HINT = 2
_timeout_streak = 0
_timeout_streak_lock = threading.Lock()


def _note_transcribe_timeout() -> int:
    global _timeout_streak
    with _timeout_streak_lock:
        _timeout_streak += 1
        return _timeout_streak


def _note_transcribe_success() -> None:
    global _timeout_streak
    with _timeout_streak_lock:
        _timeout_streak = 0


def _isolated_engine_hint(streak: int) -> str:
    """User-facing recommendation once resets stop recovering (streak ≥ 2).

    Empty when the streak is below the threshold, or when the user is already
    on the isolated engine (recommending it to itself would be noise — the
    base message's smaller-model/CPU guidance is all that's left)."""
    if streak < _TIMEOUT_STREAK_FOR_ISOLATED_HINT:
        return ""
    try:
        if active_backend_id() == "faster-whisper-isolated":
            return ""
    except Exception:  # noqa: BLE001 — the hint must never break the error path
        pass
    logger.warning(
        "%d consecutive ASR transcribe timeouts this session — pool resets are "
        "not recovering the hang. Recommend switching the ASR engine to "
        "'Faster-Whisper (crash-isolated subprocess)' [faster-whisper-isolated] "
        "in Model Catalogue. Not switching automatically (#730).", streak,
    )
    return (
        f"This is {streak} transcribe timeouts in a row this session, so pool "
        "resets aren't recovering the underlying hang. Recommended: switch the "
        "ASR engine to 'Faster-Whisper (crash-isolated subprocess)' "
        "(faster-whisper-isolated) in Model Catalogue — it runs "
        "transcription in a separate process that can be force-killed to "
        "reclaim a hung transcribe and its VRAM. VoiceStudio never switches "
        "engines automatically."
    )


def file_transcribe_deadline(path: str, *, floor_s: float | None = None,
                             started_at: float | None = None) -> float:
    from services.asr_timing import transcribe_deadline
    from services.ffmpeg_utils import probe_audio_duration

    return transcribe_deadline(
        lambda: transcribe_budget_s(probe_audio_duration(path), floor_s=floor_s),
        started_at=started_at,
    )


async def probe_transcribe_deadline(path: str, *, on_abandon=None) -> float:
    """Keep the input owned until the physical metadata reader has stopped."""
    from services.model_manager import _cpu_pool

    concurrent_probe = _cpu_pool.submit(file_transcribe_deadline, path, started_at=time.monotonic())
    probe = asyncio.wrap_future(concurrent_probe)
    probe_budget = transcribe_budget_s()
    try:
        return await asyncio.wait_for(asyncio.shield(probe), timeout=probe_budget)
    except (asyncio.CancelledError, asyncio.TimeoutError) as exc:
        # cancel() succeeds only before the reader starts. A running reader's
        # concurrent Future completes only after it has closed the input.
        cancelled_before_start = concurrent_probe.cancel()

        def consume_result(done):
            if not done.cancelled():
                done.exception()

        probe.add_done_callback(consume_result)
        if on_abandon is not None:
            def release_input(_done):
                try:
                    on_abandon()
                except Exception:
                    logger.exception("ASR probe abandon cleanup failed")

            concurrent_probe.add_done_callback(release_input)
        elif not cancelled_before_start:
            # A caller retaining cleanup needs us to drain before it deletes
            # the file. Repeated cancellation must not cut that drain short.
            while not concurrent_probe.done():
                try:
                    await asyncio.shield(probe)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise ASRTimeoutError(f"ASR duration probe exceeded {probe_budget:g}s") from None


def _collect_segments(segments_iter) -> list:
    """Drain faster-whisper's lazy segment generator, stopping between segments
    once the request was cancelled (each segment is a separate native decode)."""
    segments = []
    for segment in segments_iter:
        raise_if_cancelled()
        segments.append(segment)
    return segments


async def run_transcribe_guarded(executor, fn, *, what: str = "ASR",
                                 timeout: float | None = None,
                                 audio_path: str | None = None,
                                 duration_s: float | None = None,
                                 deadline: float | None = None,
                                 timeout_env: str = "OMNIVOICE_ASR_TRANSCRIBE_TIMEOUT_S",
                                 reset_on_timeout: bool = False,
                                 on_abandon=None):
    """Run a blocking transcribe ``fn`` in ``executor`` with a hard wall-clock
    bound. On timeout, raise :class:`ASRTimeoutError` with guidance instead of
    letting the request hang forever.

    Whole-file paths/durations scale the default floor with recording length.
    Explicit chunk timeouts stay fixed. The deadline starts before submission,
    so queueing and the engine's own child-process wait cannot renew it.

    A future cannot cancel the underlying thread, so a timed-out
    in-process CTranslate2/whisperx call still owns its model and device. The
    default deliberately leaves that worker accounted for: swapping in a fresh
    pool and immediately retrying the same backend overlaps two native calls,
    which produced the Windows access violation in #1669. A caller backed by a
    genuinely killable process may opt into ``reset_on_timeout``.

    ``on_abandon`` is called once after a timed-out or cancelled worker can no
    longer access its inputs. Queued work cancelled before it starts calls it
    immediately; running work calls it from the worker finalizer. Normal
    completion leaves cleanup with the caller.
    """
    from core import diagnostic_reports
    diagnostic_epoch = diagnostic_reports.inherited_grant()
    from services.inference_cancellation import InferenceCancellation
    from services.asr_timing import remaining_s

    abandon_lock = threading.Lock()
    abandon_state = {
        "requested": False,
        "finished": False,
        "callback_called": False,
    }

    def _fire_abandon_callback() -> None:
        if on_abandon is None:
            return
        with abandon_lock:
            if abandon_state["callback_called"]:
                return
            abandon_state["callback_called"] = True
        try:
            on_abandon()
        except Exception:  # noqa: BLE001 — cleanup cannot hide the ASR result
            logger.exception("%s abandon cleanup failed", what)

    if deadline is not None and timeout is not None:
        deadline = min(deadline, time.monotonic() + timeout)
    if deadline is None:
        if timeout is None and audio_path:
            deadline = await probe_transcribe_deadline(
                audio_path, on_abandon=_fire_abandon_callback if on_abandon is not None else None,
            )
        else:
            if timeout is None:
                timeout = transcribe_budget_s(duration_s)
            deadline = time.monotonic() + timeout
    timeout = remaining_s(deadline)
    cancellation = InferenceCancellation(deadline=deadline)
    loop = asyncio.get_running_loop()
    # Same SystemExit containment as the TTS pool (#1133 class): an ASR
    # dependency written as a CLI must not be able to shut the backend down.
    inner = contain_system_exit(fn, what)

    def _job():
        try:
            with cancellation.activate():
                if remaining_s(deadline) <= 0:
                    raise ASRTimeoutError("ASR deadline expired before execution")
                return inner()
        finally:
            with abandon_lock:
                abandon_state["finished"] = True
                abandoned = abandon_state["requested"]
            if abandoned:
                _fire_abandon_callback()

    concurrent_fut = executor.submit(diagnostic_reports.bind_callable(_job, diagnostic_epoch))
    fut = asyncio.wrap_future(concurrent_fut, loop=loop)

    def _abandon() -> None:
        cancellation.cancel()
        cancelled_before_start = concurrent_fut.cancel()
        with abandon_lock:
            abandon_state["requested"] = True
            finished = abandon_state["finished"]
        fut.cancel()
        if cancelled_before_start or finished:
            _fire_abandon_callback()

    try:
        # Shield the wrapper so timeout does not discard our ability to tell a
        # queued cancellation from a native thread that is still running.
        result = await asyncio.wait_for(asyncio.shield(fut), timeout=remaining_s(deadline))
    except asyncio.CancelledError:
        _abandon()
        raise
    except asyncio.TimeoutError:
        _abandon()
        if reset_on_timeout:
            reset_pool_after_wedge(executor, what=what)
        streak = _note_transcribe_timeout()
        msg = (
            f"{what} transcription exceeded {timeout:.0f}s and was abandoned — "
            "the backend is running, but the ASR model is too heavy for the "
            "available compute. Most often the GPU is VRAM-starved: the resident "
            "TTS model and a large ASR model (large-v3) contend for memory. "
            "The native call cannot be killed safely, so its capacity remains "
            "reserved until it exits. For a durable fix Flush the "
            "TTS model to free VRAM, pick a smaller ASR model in "
            f"the engine's Weights list in Model Catalogue, or set ASR to CPU. (Raise {timeout_env} "
            "for very long transcribes.)"
        )
        hint = _isolated_engine_hint(streak)
        if hint:
            msg += " " + hint
        failure = ASRTimeoutError(msg)
        # This is a local compute deadline, not a transport timeout.
        if diagnostic_epoch is not None:
            diagnostic_reports.capture_failure("transcription", error=failure, error_code="UNKNOWN", expected_epoch=diagnostic_epoch)
        raise failure
    except Exception as exc:
        if diagnostic_epoch is not None:
            diagnostic_reports.capture_failure("transcription", error=exc, expected_epoch=diagnostic_epoch)
        raise
    # A completed transcribe (even a failed-but-returned one) proves the pool
    # isn't hung — only genuine timeouts count toward the consecutive streak.
    _note_transcribe_success()
    return result


def _compute_type_candidates(device: str) -> list[str]:
    """Per-device compute_type fallback chain. int8 is supported by every
    CTranslate2 CUDA+CPU build; float16/int8_float16 only on GPUs with efficient
    fp16 — so degrade rather than crash (#551). Honors an ASR_COMPUTE_TYPE env
    override (power users on exotic hardware can pin int8/float32)."""
    import os
    override = os.environ.get("ASR_COMPUTE_TYPE")
    if override:
        return [override]
    return ["float16", "int8_float16", "int8"] if device == "cuda" else ["int8", "float32"]


def _is_compute_type_error(msg: str) -> bool:
    low = msg.lower()
    return "compute type" in low or "efficient float16" in low


def _ctranslate2_cudnn_ok() -> tuple[bool, str]:
    """Availability gate for the two CTranslate2 engines (WhisperX, faster-whisper).

    Importing them proves nothing about cuDNN 8: CTranslate2 only reaches for it
    when it builds a CUDA model, and if it is missing the library prints
    ``Could not locate cudnn_ops_infer64_8.dll`` and ``__fastfail``s — taking the
    whole backend down with 0xC0000409, no exception, no traceback, nothing to
    fall back from (#1371). The shell restarts the backend, the user retries,
    and it dies again.

    So ask *before* selecting the engine, and let ``_auto_detect`` fall through
    to pytorch-whisper — which runs on torch's own cuDNN 9 stack and exists for
    exactly this case. Same shape as the #692 exec-stack handling: a native
    library we cannot load makes the engine unavailable, not fatal.
    """
    try:
        from core.cudnn8 import ctranslate2_cudnn_status

        return ctranslate2_cudnn_status()
    except Exception as e:  # noqa: BLE001 — a broken probe must not block ASR
        logger.debug("cuDNN 8 probe unavailable (%s) — assuming usable", e)
        return True, "ready"


def _ctranslate2_execstack_ok() -> tuple[bool, str]:
    """Call before importing a CTranslate2 engine (#692).

    Rechecks the installed libraries' executable-stack request (cheap) and
    clears it in place only when needed. A failing repair routine never blocks
    ASR: it is treated as "probe unavailable".
    """
    try:
        from core.execstack import ensure_ctranslate2_loadable

        return ensure_ctranslate2_loadable()
    except Exception as e:  # noqa: BLE001
        logger.debug("CTranslate2 exec-stack probe unavailable: %s", e)
        return True, "probe unavailable"


def _decode_audio_16k_mono(audio_path: str):
    """Decode `audio_path` to a 16 kHz mono float32 waveform using VoiceStudio's
    *validated* ffmpeg, instead of whisperx.load_audio's bare ``"ffmpeg"`` PATH
    lookup.

    whisperx (and openai-whisper) shell out to a literal ``"ffmpeg"`` resolved
    against the OS PATH. On Windows that resolves to whatever the system finds
    first — a WindowsApps alias stub or a corrupt/wrong-arch download — which
    passes `which` but explodes at spawn with ``[WinError 193] %1 is not a valid
    Win32 application``. whisperx only catches `CalledProcessError`, so the
    spawn-time `OSError` escapes and the dub/batch path reports the opaque
    "Transcription produced no segments" (#479). ``find_ffmpeg()`` probes each
    candidate with ``-version`` and returns a runnable binary (the bundled
    imageio-ffmpeg / Tauri sidecar) — or None, so we can raise an actionable
    error. This also fixes the imageio case a PATH-prepend can't: its binary is
    named ``ffmpeg-<plat>-vN.exe``, not ``ffmpeg``, so bare lookup never finds
    it. Mirrors whisperx.audio.load_audio's command exactly (16 kHz, mono, s16le).
    """
    import subprocess

    import numpy as np

    from services.ffmpeg_utils import MediaToolUnavailableError, find_ffmpeg, local_inputs_only

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise MediaToolUnavailableError(
            "Cannot transcribe: ffmpeg is missing or not runnable. Install "
            "ffmpeg (or let VoiceStudio's bundled binary download), then retry. "
            "On Windows a '[WinError 193]' here means the ffmpeg binary is "
            "corrupt or the wrong architecture — reinstall it or clear the "
            "imageio-ffmpeg cache."
        )
    cmd = local_inputs_only([
        ffmpeg, "-nostdin", "-threads", "0", "-i", audio_path,
        "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", "16000", "-",
    ], tool="ffmpeg")
    try:
        out = subprocess.run(cmd, capture_output=True, check=True).stdout
    except OSError as e:
        # Belt-and-suspenders: find_ffmpeg() already -version-validated this
        # binary, so a WinError 193 here is unexpected — surface it clearly
        # rather than letting it become "no segments".
        raise MediaToolUnavailableError(
            f"ffmpeg at {ffmpeg!r} could not be executed ({e}). Reinstall "
            "ffmpeg or clear the imageio-ffmpeg cache."
        ) from e
    except subprocess.CalledProcessError as e:
        from services.ffmpeg_utils import raise_for_audio_extract_failure

        # A file with no audio stream gets the shared actionable error, not
        # ffmpeg's stream dump (NoAudioTrackError; raw stderr goes to the log).
        raise_for_audio_extract_failure(e.stderr or b"", audio_path)
        stderr = (e.stderr or b"").decode(errors="replace")[:500]
        raise RuntimeError(f"Failed to decode audio for transcription: {stderr}") from e
    return np.frombuffer(out, np.int16).flatten().astype(np.float32) / 32768.0


# ── Protocol ────────────────────────────────────────────────────────────────


#: Optional decode settings that ``transcribe()`` may take as keyword arguments.
#: The OpenAI transcription routes and the dictation vocabulary prompt both
#: filter their settings through ``transcribe_request_kwargs`` below, so an
#: engine only ever receives the options its own signature names.
TRANSCRIBE_REQUEST_OPTIONS = ("language", "initial_prompt", "temperature", "task")


def transcribe_request_kwargs(backend, options: dict) -> dict:
    """Pick the entries of ``options`` that ``backend.transcribe`` can take.

    An entry survives when its name is a known request option, appears as a
    named parameter in the transcribe signature, and carries a value other
    than None. If the signature cannot be read, nothing is passed.
    """
    try:
        declared = inspect.signature(backend.transcribe).parameters
    except (TypeError, ValueError):
        return {}
    return {
        name: value
        for name, value in options.items()
        if name in TRANSCRIBE_REQUEST_OPTIONS
        and name in declared
        and value is not None
    }


#: Sequential Whisper decoders (faster-whisper, MLX Whisper) feed each 30 s
#: window the previous window's text by default. On long audio one
#: hallucinated window is then repeated through the rest of the file, so we
#: decode every window on its own. Clips under 30 s are a single window, so
#: short dictation and reference clips decode exactly as before. WhisperX and
#: the batched/transformers pipelines already decode windows independently.
#: The ASR sidecar (engines/_asr_sidecar/main.py) applies the same option.
WHISPER_LONG_FORM_OPTIONS = {"condition_on_previous_text": False}

#: Whisper writes at most 224 tokens per decoded window (CTranslate2 halves the
#: model's 448). Batched decoders read each window once, so whatever is said after
#: that is lost. Scripts the tokenizer splits into bytes (Bengali, Burmese, Khmer
#: and others) reach the limit within seconds of speech (#4873). The sequential
#: decoder continues from where the text stopped, so it takes over then.
_WHISPER_WINDOW_TOKENS = 224
#: A few tokens below the limit: end markers and re-encoding shift the count.
_WHISPER_WINDOW_FULL = _WHISPER_WINDOW_TOKENS - 8
#: Languages the sequential decoder had to rescue: they skip the batched pass next
#: time, which would only be thrown away again.
_dense_languages: set[str] = set()


def _is_repetition_loop(text: str) -> bool:
    """Does ``text`` end in one phrase written at least three times in a row?

    Compares characters, not words: Burmese, Khmer and Chinese have no spaces.
    """
    written = "".join((text or "").split()).rstrip("\ufffd")  # a character cut in half
    for size in range(1, len(written) // 3 + 1):
        # Short phrases must repeat for 30 characters: "ha ha ha" is speech.
        tail = written[-max(3 * size, 30):]
        if tail[size:] == tail[:-size]:
            return True
    return False


def _window_ran_out(token_count: int, text: str) -> bool:
    """Did a batched window stop at the token limit while still writing speech?

    A decoder stuck repeating itself fills it too, but that is one bad window,
    not lost speech worth decoding a long file again for.
    """
    return token_count >= _WHISPER_WINDOW_FULL and not _is_repetition_loop(text)


def _token_limit_watcher(base: type) -> type:
    """``base`` (faster-whisper's batched pipeline) that notes a cut-off window.

    The check reads the raw decoder output: the segments built from it no longer
    show the cut, because everything after the last timestamp is dropped.
    """

    class TokenLimitWatcher(base):
        ran_out_of_tokens = False

        def generate_segment_batched(self, features, tokenizer, options):
            encoded, outputs = super().generate_segment_batched(features, tokenizer, options)
            if any(
                _window_ran_out(len(out["tokens"]), tokenizer.decode(out["tokens"]))
                for out in outputs
            ):
                self.ran_out_of_tokens = True
            return encoded, outputs

    return TokenLimitWatcher


def _whisper_thread_kwargs(device: str) -> dict:
    """CPU decode threads: all cores up to 8 (CTranslate2 defaults to 4)."""
    if device != "cpu":
        return {}
    return {"cpu_threads": min(os.cpu_count() or 4, 8)}


def whisper_batching_enabled() -> bool:
    """CUDA batched decode is OPT-IN (``OMNIVOICE_ASR_BATCHED=1``).

    faster-whisper's batched decoder has no temperature-fallback retries and
    other sequential-path quality checks, so it is faster but can transcribe
    worse; dub quality wins by default.
    """
    return os.environ.get("OMNIVOICE_ASR_BATCHED", "0").strip().lower() in (
        "1", "true", "yes", "on")


# The batched pipeline keeps per-call pause-correction state on the shared
# instance; serialize batched decodes so concurrent requests cannot mix it.
_BATCHED_DECODE_LOCK = threading.Lock()


def whisper_batch_size() -> int:
    try:
        return max(1, min(32, int(os.environ.get("OMNIVOICE_ASR_BATCH_SIZE", "12"))))
    except ValueError:
        return 12


def whisper_request_options(language, initial_prompt, temperature, task) -> dict:
    """Whisper-family decode kwargs for the options that were actually set."""
    opts: dict = {}
    if language:
        opts["language"] = language
    if initial_prompt:
        opts["initial_prompt"] = initial_prompt
    if temperature is not None:
        opts["temperature"] = float(temperature)
    if task and task != "transcribe":
        opts["task"] = task
    return opts


def whisper_checkpoint_translates(model_name: str | None) -> bool:
    """Whether a Whisper checkpoint was trained for speech→English translation.

    Turbo (large-v3-turbo) was fine-tuned on transcription data only and
    returns the source language even with ``task="translate"``; English-only
    ``*.en`` models and Distil-Whisper checkpoints are English-only too. Those
    must be refused, not answered with untranslated text labelled English.
    """
    name = (model_name or "").lower()
    return not ("turbo" in name or name.endswith(".en") or "distil" in name)


def has_recognition_timestamps(result: dict, *, segments=None) -> bool:
    """Whether every spoken cue has ASR timing, rather than a guessed clip span.

    Text-only adapters must opt out even when they retain rough numeric bounds
    for dubbing compatibility. Validate both raw and rendered segments so a
    missing bound or rounding cannot manufacture a usable subtitle interval.
    """
    if "timestamps_available" in result and result["timestamps_available"] is not True:
        return False

    def valid(items):
        if not isinstance(items, (list, tuple)):
            return False
        spoken = False
        for segment in items:
            if not isinstance(segment, dict) or not isinstance(segment.get("text"), str):
                return False
            if not segment["text"].strip():
                continue
            start, end = segment.get("start"), segment.get("end")
            if not all(type(value) in (int, float) and math.isfinite(value) for value in (start, end)):
                return False
            if start < 0 or end <= start:
                return False
            spoken = True
        return spoken

    return valid(result.get("segments")) and (segments is None or valid(segments))


def _sever_ct2_pipeline(obj) -> None:
    """Detach the CTranslate2 model/VAD/tokenizer a whisper pipeline holds.

    The pipeline objects can sit in reference cycles (or be pinned by a late
    caller), so clearing their attributes lets the CT2 model free even then (#4672).
    """
    if obj is None:
        return
    for attr in ("model", "vad_model", "tokenizer", "feature_extractor"):
        try:
            if getattr(obj, attr, None) is not None:
                setattr(obj, attr, None)
        except Exception:  # noqa: BLE001 — slots/read-only: best effort
            pass


def _leased(fn):
    """Run a transcribe method under the instance's lease, keeping its signature.

    Applied to every ``ASRBackend`` subclass's ``transcribe`` automatically, so
    an engine cannot opt out by forgetting a decorator (#4672).
    """
    if getattr(fn, "_asr_leased", False):
        return fn

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lease_guard():
            self._lease_active += 1
        try:
            return fn(self, *args, **kwargs)
        finally:
            with self._lease_guard():
                self._lease_active -= 1
                if self._lease_active == 0 and self._lease_unload_pending:
                    self._lease_unload_pending = False
                    # Under the guard, so a request cannot start on the model
                    # while it is being cleared; it waits, then reloads.
                    try:
                        self.unload()
                    except Exception:  # noqa: BLE001 — cleanup must not fail the request
                        logger.warning("deferred ASR unload failed", exc_info=True)

    wrapper._asr_leased = True
    return wrapper


class ASRBackend(ABC):
    id: str = "base"
    display_name: str = "Base ASR"
    # True when speaker labels are only consistent within a single
    # transcribe() call; callers must then submit the whole recording at once.
    requires_full_audio_for_speaker_consistency: bool = False
    # Accelerator families this backend can use, in preference order; always
    # includes a fallback. Subset of {cuda, rocm, mps, xpu, cpu}. Mirrors the
    # TTSBackend.gpu_compat contract so engine_routing.resolve_routing() can
    # surface the effective device per host (no silent CPU fallback). The
    # conservative default is CPU-only; installed native runtimes may narrow
    # or extend their metadata through runtime_gpu_compat().
    gpu_compat: tuple[str, ...] = ("cpu",)
    # Explicit loader policy, not inferred from imports or accelerator support.
    gpu_self_test_policy = "independent"

    @classmethod
    def runtime_gpu_compat(cls):
        return cls.gpu_compat

    def execution_evidence_loaded(self) -> bool:
        """Whether this instance has live model state worth reporting."""
        if getattr(self, "runs_out_of_process", False):
            proc = getattr(self, "_proc", None)
            return proc is not None and proc.poll() is None
        return any(
            getattr(self, attr, None) is not None
            for attr in ("_model", "_asr", "_pipeline", "_pipe", "_transcriber", "_rec")
        )

    @classmethod
    @abstractmethod
    def is_available(cls) -> tuple[bool, str]:
        ...

    def supports_translation(self) -> bool:
        """Whether ``transcribe(task="translate")`` really yields English.
        Default False; Whisper backends answer from their loaded checkpoint."""
        return False

    @abstractmethod
    def transcribe(self, audio_path: str, *, word_timestamps: bool = True) -> dict:
        """Return the raw Whisper output dict. Callers (`segment_transcript`)
        know how to read it — this stays deliberately untyped so new engines
        that already speak the shape plug in with zero adapter work.
        """

    def ensure_loaded(self) -> None:
        """Eagerly load the model weights, raising the real cause on failure.

        Backends load lazily inside ``transcribe()`` by default, so a load
        failure (missing weights, CUDA/cuDNN mismatch, torch-2.6 weights-only
        VAD regression, import error) first surfaces buried in per-chunk
        errors — and is retried on *every* chunk. The transcribe preflight
        calls this so the genuine cause is surfaced once, up front, as a clean
        terminal error event instead of N cryptic per-chunk failures (#578).

        Default is a no-op; backends that hold a heavy model override it to
        trigger their lazy loader. It MUST raise the underlying exception (not
        swallow it) so the caller can classify and surface it.
        """
        pass

    def unload(self) -> None:
        """Release the model from memory."""
        pass

    # Defer a destructive unload until the last running request is done
    # (#4672). A shared instance (warm transcription, dictation) can be
    # released by the idle worker or a make-room pass while another thread is
    # mid-decode; clearing the model then would fail that request.
    _lease_lock = threading.Lock()
    _lease_active = 0
    _lease_unload_pending = False

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        fn = cls.__dict__.get("transcribe")
        if fn is not None and not getattr(fn, "__isabstractmethod__", False):
            cls.transcribe = _leased(fn)

    def _lease_guard(self) -> threading.RLock:
        """This instance's lock over lease admission and unloading."""
        lock = self.__dict__.get("_asr_lease_guard")
        if lock is None:
            with ASRBackend._lease_lock:
                lock = self.__dict__.setdefault("_asr_lease_guard", threading.RLock())
        return lock

    def unload_when_idle(self) -> None:
        """Unload now, or once the requests running on this instance finish.

        The unload runs under the lease guard, so no request can be admitted
        between the idle check and the model being cleared.
        """
        with self._lease_guard():
            if self._lease_active:
                self._lease_unload_pending = True
                return
            self.unload()


# ── WhisperX (cross-platform default — forced-alignment word timing) ────────


def _harden_speechbrain_lazy_imports() -> None:
    """Make speechbrain's lazy-import guard fire on Windows (core.speechbrain_compat)."""
    from core.speechbrain_compat import install

    install()


#: wav2vec2 aligners, keyed by (language, device). Shared across backends: the
#: aligner is independent of whatever produced the segments, so MLX (which
#: transcribes on the GPU) reuses exactly the aligner WhisperX would have used.
_ALIGN_CACHE: dict[tuple[str, str], object] = {}
_NOT_CACHED = object()
#: Bumped by every release, so a load that a release overtook does not put the
#: released aligner back into the cache after the unload reported success.
_align_generation = 0
_align_lock = threading.Lock()

#: Forced alignment is torch/wav2vec2 (not CTranslate2), so unlike Whisper itself
#: it *can* run on MPS — measured on an M2: 20.3 s vs 28.4 s for a 30 s chunk, with
#: byte-identical word timings. So MPS is preferred, but torchaudio's MPS coverage
#: is uneven across aligner models, and a failure here would silently cost us the
#: ±10-30 ms timing that lip-sync depends on. Hence: try MPS, fall back to **CPU**,
#: and only then give up and keep Whisper's own looser timestamps.
_ALIGN_DEVICE_ENV = "OMNIVOICE_ALIGN_DEVICE"


def load_align_model(language_code: str, device: str):
    """Lazy-load (and cache) the wav2vec2 aligner for a language.

    Returns ``(model, metadata)``, or ``None`` when no aligner exists for the
    language — WhisperX bundles them for ~20 major languages only — or it
    cannot be loaded on ``device``. The caller then keeps Whisper's own
    (looser) word timestamps, after trying any fallback device."""
    from core.windows_rocm.pipelines import pipeline_error, prepare_audio_imports

    if reason := pipeline_error(device):
        logger.info("%s Keeping native word timestamps.", reason)
        return None
    key = (language_code, device)
    # One read and a local result: release_align_models() may clear the cache
    # from another thread at any point, so a second lookup could miss (#4585).
    with _align_lock:
        cached = _ALIGN_CACHE.get(key, _NOT_CACHED)
        generation = _align_generation
    if cached is not _NOT_CACHED:
        return cached
    result: object
    try:
        prepare_audio_imports()
        import whisperx

        model, metadata = whisperx.load_align_model(
            language_code=language_code, device=device,
        )
        result = (model, metadata)
    except Exception as e:  # noqa: BLE001 — missing aligner is normal, not fatal
        logger.info(
            "no wav2vec2 aligner for language=%r on %s (%s); "
            "falling back to Whisper's native word timestamps",
            language_code, device, e,
        )
        result = None
    with _align_lock:
        if generation == _align_generation:
            _ALIGN_CACHE[key] = result
    return result


def loaded_align_models() -> list[tuple[str, str]]:
    """The (language, device) aligners currently resident, for the loaded-model list."""
    return [key for key, value in list(_ALIGN_CACHE.items()) if value is not None]


def release_align_models() -> bool:
    """Drop every cached wav2vec2 aligner and return its device memory (#4573).

    The cache is module-level and shared by every engine that aligns, so no
    engine's own ``unload()`` used to reach it: after an unload, the aligner
    stayed resident and pinned the torch allocator's blocks around it (measured
    on MPS: 1.25 GB still reserved for 0.38 GB of weights). A call that is
    aligning keeps its own reference and finishes normally; the next one
    reloads lazily. Returns True when an aligner was released. Never raises.
    """
    global _align_generation
    with _align_lock:
        released = bool(loaded_align_models())
        _ALIGN_CACHE.clear()
        _align_generation += 1
    if released:
        import gc

        gc.collect()
        try:
            from services.model_manager import release_device_cache

            release_device_cache()
        except Exception:  # noqa: BLE001 — freeing memory must never raise
            logger.debug("releasing the aligner's device cache failed", exc_info=True)
    return released


def _whisperx_align(*args, **kwargs) -> dict:
    """The only way to WhisperX's aligner: it prints the words of each line it
    cannot align, and the desktop app saves what we print."""
    import whisperx

    from core.spoken_text import silence_prints

    # ``whisperx.align`` is only a wrapper; the printing module is behind it.
    with contextlib.suppress(ImportError):
        from whisperx.alignment import align

        silence_prints(align)
    return whisperx.align(*args, **kwargs)


def forced_align(segments: list, audio, language_code: str, device: str | None = None) -> list:
    """Snap word boundaries to the audio with wav2vec2 forced alignment.

    This is what buys the dub pipeline its ±10-30 ms word timing (vs Whisper's
    own ±100-300 ms), and lip-sync quality depends on it. It takes *plain
    segments*, so it is deliberately independent of which engine transcribed
    them — which is what lets the MLX backend transcribe on the GPU and still
    get WhisperX-grade timing.

    Returns the aligned segments, or the originals unchanged if alignment isn't
    available (no aligner for the language, whisperx not installed, or the
    alignment itself failed). Never raises: worse timing beats no transcript.
    """
    if not segments:
        return segments

    pinned = device or os.environ.get(_ALIGN_DEVICE_ENV)
    if pinned:
        devices = [pinned]
    elif _mps_available():
        devices = ["mps", "cpu"]  # fast path, then the always-works path
    else:
        devices = ["cpu"]

    for i, dev in enumerate(devices):
        last = i == len(devices) - 1
        align = load_align_model(language_code, dev)
        if align is None:
            # ``None`` means the aligner could not be loaded on THIS device: an
            # unsupported language, but just as well an MPS load failure. Only
            # the always-works device can tell the two apart, so a failed load
            # on the fast device falls through to it like a failed align does
            # (#2570). An unsupported language fails fast on every device.
            if last:
                return segments
            logger.info("aligner load failed on %s — retrying on %s", dev, devices[i + 1])
            continue
        model_a, metadata = align
        try:
            from core.windows_rocm.pipelines import pipeline_error, prepare_audio_imports

            if pipeline_error(dev):
                return segments
            prepare_audio_imports()
            result = _whisperx_align(
                segments, model_a, metadata, audio, dev, return_char_alignments=False,
            )
            return result.get("segments", segments)
        except Exception as e:  # noqa: BLE001
            if last:
                logger.warning(
                    "forced alignment failed on %s: %s — using native word timestamps", dev, e,
                )
                return segments
            logger.info("forced alignment failed on %s (%s) — retrying on %s", dev, e, devices[i + 1])
    return segments




class WhisperXBackend(ASRBackend):
    id = "whisperx"
    display_name = "WhisperX (faster-whisper + wav2vec2 forced alignment)"
    # Windows HIP heavy pipelines remain gated pending MIOpen validation.
    # CPU execution remains available independently of basic HIP CT2 support.
    gpu_compat = ("cuda", "cpu")
    gpu_self_test_policy = "fallback"  # _pick_device always honors failure_warning()

    def __init__(self, model_name: str | None = None):
        self._model_name = model_name or _load_model_id("whisperx")
        self._asr = None
        self._device, self._compute_type = self._pick_device()

    @staticmethod
    def _pick_device() -> tuple[str, str]:
        # CUDA fp16 when available; otherwise CPU int8 (fastest CPU path,
        # negligible WER regression vs fp32 for whisper-large-v3).
        # The shared selector admits only CUDA or verified Windows HIP CT2.
        # WhisperX's additional MIOpen gate runs before loading/cached use.
        from core.gpu_self_test import failure_warning

        if _ctranslate2_cuda_ok() and not failure_warning():
            return "cuda", "float16"
        return "cpu", "int8"

    # Peak VRAM (GB) to load *and transcribe* whisper large-v3 per CTranslate2
    # compute type (weights + encoder/decoder workspace, with headroom). #723:
    # on an 8 GB card with the TTS model resident, loading fp16 large-v3 dies
    # as a *native* CUDA OOM abort — the process is killed, no Python
    # exception ever fires, and the UI reports "Can't reach the local
    # backend". The only defense is to never start that load, so the device
    # pick is re-checked against actually-free VRAM right before loading.
    _CUDA_VRAM_BUDGET_GB = {"float16": 5.0, "int8_float16": 3.5, "int8": 3.0}

    #: Budget multiplier by model size (budgets above are for large-v3).
    _MODEL_VRAM_SCALE = (
        ("large", 1.0), ("turbo", 0.55), ("medium", 0.5),
        ("small", 0.25), ("base", 0.15), ("tiny", 0.1),
    )

    @staticmethod
    def _free_vram_gb():
        """Device-wide free VRAM in GB (counts other processes), or None."""
        try:
            import torch
            if torch.cuda.is_available():
                free, _total = torch.cuda.mem_get_info()
                return free / 1024**3
        except Exception:  # noqa: BLE001 — preflight must never block ASR
            pass
        return None

    @classmethod
    def _model_scale(cls, model_name: str) -> float:
        name = (model_name or "").lower()
        for key, scale in cls._MODEL_VRAM_SCALE:
            if key in name:
                return scale
        return 1.0  # unknown → assume large

    def _degrade_for_vram(self, device: str, compute_type: str) -> tuple[str, str]:
        """Downgrade the CUDA compute type (or fall to CPU) if free VRAM can't
        hold the model — preventing the un-catchable native OOM abort (#723).
        Opt-out: OMNIVOICE_ASR_VRAM_PREFLIGHT=0."""
        if device != "cuda" or os.environ.get(
            "OMNIVOICE_ASR_VRAM_PREFLIGHT", "1"
        ).strip().lower() in ("0", "false", "no"):
            return device, compute_type
        free = self._free_vram_gb()
        if free is None:
            return device, compute_type
        scale = self._model_scale(self._model_name)
        candidates = list(self._CUDA_VRAM_BUDGET_GB)
        start = candidates.index(compute_type) if compute_type in candidates else 0
        for ct in candidates[start:]:
            if free >= self._CUDA_VRAM_BUDGET_GB[ct] * scale:
                if ct != compute_type:
                    logger.warning(
                        "whisperx VRAM preflight: %.1f GB free < %.1f GB needed "
                        "for %s %s — degrading to %s (#723)",
                        free, self._CUDA_VRAM_BUDGET_GB[compute_type] * scale,
                        self._model_name, compute_type, ct,
                    )
                return device, ct
        logger.warning(
            "whisperx VRAM preflight: %.1f GB free is too little for %s on CUDA "
            "(needs ≥%.1f GB even at int8) — using CPU int8 instead. Free VRAM "
            "(flush the TTS model, or close other GPU apps) for GPU-speed ASR, or "
            "set OMNIVOICE_ASR_VRAM_PREFLIGHT=0 to skip this check. (#723)",
            free, self._model_name,
            self._CUDA_VRAM_BUDGET_GB["int8"] * scale,
        )
        return "cpu", "int8"

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        """Report WhisperX import and native-library readiness without raising."""
        from core.windows_rocm.pipelines import whisperx_error as pipeline_error, prepare_audio_imports

        if reason := pipeline_error():
            return False, reason
        ok, detail = _ctranslate2_execstack_ok()
        if not ok:
            return False, f"whisperx cannot load CTranslate2: {detail}"
        try:
            prepare_audio_imports()
            import_probe.ensure_importable(
                "whisperx", prepare="core.windows_rocm.pipelines:prepare_audio_imports"
            )
        except ImportError as e:
            return False, f"whisperx not installed: {e}"
        except Exception as e:  # noqa: BLE001
            # The import can fail while loading a native dep — CTranslate2's .so
            # is rejected by hardened kernels / newer glibc with "cannot enable
            # executable stack" (#692), an OSError, not an ImportError. An
            # availability probe must REPORT 'unusable here', never raise, so
            # engine selection falls back instead of crashing the ASR preflight.
            return False, f"whisperx failed to load ({type(e).__name__}): {e}"
        return _ctranslate2_cudnn_ok()

    def ensure_loaded(self) -> None:
        # Surface a whisperx/CTranslate2/torch load failure at preflight (once,
        # with the real cause) instead of buried per-chunk and retried N times
        # (#578). Re-raises whatever `_ensure_asr` raises after its fp16→int8
        # and OOM→CPU fallbacks are exhausted.
        self._ensure_asr()

    def _ensure_asr(self):
        """Lazily load WhisperX after compatibility checks and available-VRAM selection."""
        from core.windows_rocm.pipelines import PipelineCompatibilityError, whisperx_error as pipeline_error, prepare_audio_imports

        if reason := pipeline_error(self._device):
            raise PipelineCompatibilityError(reason)
        if self._asr is not None:
            return
        # Construction can precede completion of the background GPU test.
        # Recheck at the actual load boundary; alignment uses this same device.
        from core.gpu_self_test import failure_warning

        if self._device == "cuda" and failure_warning():
            self._device, self._compute_type = "cpu", "int8"
        # Patch speechbrain's lazy-import guard BEFORE whisperx pulls in pyannote
        # → speechbrain, or a stray k2_fsa redirect import aborts ASR on Windows
        # (#630/#611/#647). No-op on macOS/Linux and when speechbrain is absent.
        _harden_speechbrain_lazy_imports()
        # #692: repair a CTranslate2 exec-stack request before whisperx loads it.
        ok, detail = _ctranslate2_execstack_ok()
        if not ok:
            # ImportError lets engine selection fall through to the next engine (#1185).
            raise ImportError(f"whisperx cannot load CTranslate2: {detail}")
        prepare_audio_imports()
        import whisperx
        # #723: re-check the CUDA pick against *currently free* VRAM — the TTS
        # model may have claimed the card since __init__. A too-big load dies
        # as a native abort (whole process, no exception), so it must be
        # avoided up front rather than caught below.
        self._device, self._compute_type = self._degrade_for_vram(
            self._device, self._compute_type
        )
        logger.info(
            "whisperx loading ASR %s on %s (%s)",
            self._model_name, self._device, self._compute_type,
        )
        # PyTorch 2.6 flipped `torch.load(weights_only=True)` to default,
        # which breaks pyannote 3.x's VAD checkpoint (that whisperx ships):
        # each load surfaces a different missing global — `omegaconf.*`,
        # `typing.Any`, etc. The fix is to allowlist the pickle globals the
        # VAD file contains via `torch.serialization.add_safe_globals` so
        # the secure `weights_only=True` load path succeeds *without* us
        # disabling it.
        #
        # An earlier defensive layer (monkey-patching `torch.load` to force
        # `weights_only=False` for the duration of `whisperx.load_model`)
        # was removed in P0 Wave 1: it defeated PyTorch's secure unpickler
        # globally for any code that ran during that window, which is the
        # opposite of what the surrounding comment claimed. If a downstream
        # callee deserialised an attacker-controlled pickle in that window
        # it would have executed arbitrary code with no warning. The
        # allowlist below is the only correct mitigation; if pyannote ever
        # ships a checkpoint with a new pickle class, the load fails loudly
        # and we extend `_allow_vad_pickle_globals()`.
        self._allow_vad_pickle_globals()
        try:
            self._asr = whisperx.load_model(
                _whisper_source(self._model_name),
                device=self._device,
                compute_type=self._compute_type,
                # vad_method="silero" is the default; keep it so short gaps
                # get cleaned up before transcription.
            )
        except (ValueError, RuntimeError) as e:
            # #551: GPUs without efficient fp16 (older Maxwell/Pascal, GTX 16xx)
            # or a CTranslate2/cuDNN binary mismatch raise a *ValueError*
            # ("Requested float16 compute type, but the target device or backend
            # do not support efficient float16 computation") at load — not an
            # OOM, not a RuntimeError. Retry on the SAME device with the next
            # compute_type candidate (cuda: int8_float16 → int8) before touching
            # the OOM→CPU path, so we degrade rather than crash every chunk.
            if _is_compute_type_error(str(e)):
                candidates = _compute_type_candidates(self._device)
                try:
                    nxt = candidates[candidates.index(self._compute_type) + 1:]
                except ValueError:
                    nxt = [c for c in candidates if c != self._compute_type]
                for ct in nxt:
                    logger.warning(
                        "whisperx %s unsupported on %s — retrying with %s. Detail: %s",
                        self._compute_type, self._device, ct, e,
                    )
                    self._compute_type = ct
                    try:
                        self._asr = whisperx.load_model(
                            _whisper_source(self._model_name),
                            device=self._device,
                            compute_type=self._compute_type,
                        )
                        return
                    except (ValueError, RuntimeError) as e2:
                        if _is_compute_type_error(str(e2)):
                            e = e2
                            continue
                        raise
                # Exhausted compute-type candidates on this device — re-raise.
                raise
            # CUDA OOM: a resident TTS model + the GPU worker pool can starve
            # VRAM on small (e.g. 8 GB laptop) GPUs, so loading large-v3 on
            # CUDA dies here — which previously surfaced as a bare 500 from
            # /dub/transcribe with no guidance. Fall back to CPU (slower, but
            # dubbing still works and keeps the same model/accuracy) instead.
            # Only triggers on a CUDA OOM, so the MPS/CPU paths are untouched.
            if self._device == "cuda" and "out of memory" in str(e).lower():
                logger.warning(
                    "whisperx CUDA OOM loading %s — retrying on CPU (slower). "
                    "Free VRAM (Flush the TTS model) for GPU-speed ASR. Detail: %s",
                    self._model_name, e,
                )
                try:
                    import torch
                    torch.cuda.empty_cache()
                except Exception:  # noqa: BLE001 — cache clear is best-effort
                    pass
                self._device, self._compute_type = "cpu", "int8"
                self._asr = whisperx.load_model(
                    _whisper_source(self._model_name),
                    device=self._device,
                    compute_type=self._compute_type,
                )
            else:
                raise

    @staticmethod
    def _allow_vad_pickle_globals():
        """Register the pickle classes that pyannote's VAD checkpoint contains.

        Without this, PyTorch 2.6's secure unpickler refuses to load the file
        even if the call explicitly passes `weights_only=False` later — the
        allowlist is per-process and harmless to re-apply. Each class we add
        is one that has surfaced in the wild from pyannote/omegaconf/pytorch-
        lightning pickles; extending the list is safe.
        """
        try:
            import torch.serialization as _ts
        except Exception:
            return
        add = getattr(_ts, "add_safe_globals", None)
        if add is None:
            return  # older torch — secure unpickler didn't exist

        allow = []
        # omegaconf config containers + every node wrapper type the library
        # exposes. pyannote's VAD checkpoint pickles `ListConfig` /
        # `DictConfig` trees whose leaves are `AnyNode`/`ValueNode`/etc., so
        # allowlist the whole family in one pass rather than waiting for
        # users to hit each one in turn. All of these are pure metadata
        # containers — no executable side effects.
        try:
            import omegaconf.nodes as _ocn
            import omegaconf.base as _ocb
            from omegaconf.listconfig import ListConfig
            from omegaconf.dictconfig import DictConfig
            allow += [ListConfig, DictConfig]
            for _modname in ("nodes", "base"):
                _mod = _ocn if _modname == "nodes" else _ocb
                for _name in dir(_mod):
                    _obj = getattr(_mod, _name, None)
                    if isinstance(_obj, type) and _obj.__module__ == f"omegaconf.{_modname}":
                        allow.append(_obj)
        except Exception:
            pass
        # `EnumNode` references real enum classes at unpickle time; allow
        # the base Enum/IntEnum/Flag types so configs using enums load.
        try:
            import enum
            allow += [enum.Enum, enum.IntEnum, enum.Flag, enum.IntFlag]
        except Exception:
            pass
        # torch utility types that aren't in the secure unpickler's
        # default allowlist. `TorchVersion` is a `str` subclass that
        # pyannote/lightning serialise as metadata; `Size` is the shape
        # tuple type used in tensor metadata. Both are inert data.
        try:
            from torch.torch_version import TorchVersion
            import torch as _torch
            allow += [TorchVersion, _torch.Size]
        except Exception:
            pass
        # PyTorch Lightning serialises `hyper_parameters` as
        # `argparse.Namespace` (or an AttributeDict subclass thereof) so
        # configs roundtrip. Allowlist the Namespace constructor — it is
        # just an attribute bag with no executable side effects.
        try:
            import argparse
            allow += [argparse.Namespace]
        except Exception:
            pass
        # pyannote-specific metadata classes that travel with the VAD
        # checkpoint. Only the inert data-only types are allowlisted —
        # the `Model` / `Task` / `Dataset` classes from the same modules
        # do real work in `__init__` and stay off the allowlist.
        try:
            from core.windows_rocm.pipelines import prepare_audio_imports

            prepare_audio_imports()
            from pyannote.audio.core.model import Introspection, Output
            from pyannote.audio.core.task import Problem, Resolution, Specifications
            allow += [Introspection, Output, Problem, Resolution, Specifications]
        except Exception:
            pass
        # Python typing primitives that show up in config annotations.
        try:
            import typing
            allow += [typing.Any]
        except Exception:
            pass
        # pytorch-lightning's OrderedDict-backed state dict helpers.
        try:
            from collections import OrderedDict, defaultdict
            allow += [OrderedDict, defaultdict]
        except Exception:
            pass
        # Plain-data builtins. pyannote's VAD checkpoint pickles config
        # entries that resolve to bare builtin constructors (`GLOBAL list`,
        # `GLOBAL int`, …) and the secure unpickler refuses each one
        # without an explicit allowlist. These constructors only build
        # inert data primitives — no side effects, no code paths — so the
        # full set is safe to allowlist together, which avoids users
        # hitting them one-at-a-time as the checkpoint deserialises.
        allow += [
            list, dict, tuple, set, frozenset,
            int, float, bool, str, bytes, bytearray, complex,
            type(None), slice, range,
        ]
        # numpy scalar/array constructors that show up in pyannote configs
        # (sample rates, hop sizes saved as numpy ints/floats). Each is a
        # pure data type — safe to allowlist.
        try:
            import numpy as _np
            allow += [
                _np.ndarray, _np.dtype,
                _np.int8, _np.int16, _np.int32, _np.int64,
                _np.uint8, _np.uint16, _np.uint32, _np.uint64,
                _np.float16, _np.float32, _np.float64,
                _np.bool_, _np.complex64, _np.complex128,
            ]
            # numpy.core was renamed to numpy._core in 1.25+. Both modules
            # expose the same reconstruct helpers; allowlist whichever ships.
            for _modname in ("numpy._core.multiarray", "numpy.core.multiarray"):
                try:
                    _mod = __import__(_modname, fromlist=["_reconstruct", "scalar"])
                    for _attr in ("_reconstruct", "scalar"):
                        _fn = getattr(_mod, _attr, None)
                        if _fn is not None:
                            allow.append(_fn)
                except Exception:
                    pass
        except Exception:
            pass
        # pathlib types — config files sometimes save cache directories as
        # Path objects so the checkpoint can be relocated.
        try:
            import pathlib
            allow += [
                pathlib.PurePath, pathlib.PurePosixPath, pathlib.PureWindowsPath,
                pathlib.Path, pathlib.PosixPath, pathlib.WindowsPath,
            ]
        except Exception:
            pass
        if allow:
            try:
                add(allow)
            except Exception as e:
                logger.debug("add_safe_globals failed (harmless): %s", e)

    def _get_align(self, language_code: str):
        """Lazy-load the wav2vec2 alignment model for this language. WhisperX
        bundles aligners for ~20 major languages; for the others we fall back
        to faster-whisper's native word timestamps (already in result)."""
        return load_align_model(language_code, self._device)

    def supports_translation(self) -> bool:
        return whisper_checkpoint_translates(self._model_name)

    def _decode_sequentially(self, audio, request: dict) -> dict | None:
        """The same loaded model through faster-whisper's own windowed decoder."""
        from core.scrub import scrub_text

        logger.info("whisperx reached Whisper's text limit; decoding sequentially")
        raise_if_cancelled()
        try:
            segments, info = self._asr.model.transcribe(
                audio, vad_filter=True, **WHISPER_LONG_FORM_OPTIONS, **request)
            heard = [
                {"text": seg.text, "start": seg.start, "end": seg.end}
                for seg in _collect_segments(segments)
            ]
            if not any(seg["text"].strip() for seg in heard):
                logger.info("sequential decode heard no speech; using the batched text")
                return None
            _dense_languages.add(info.language)
            return {"segments": heard, "language": info.language}
        except InferenceCancelled:
            raise
        except Exception as e:  # noqa: BLE001 - the batched text is still usable
            logger.warning(
                "sequential decode failed (%s: %s); keeping the batched text",
                type(e).__name__, scrub_text(str(e)))
            return None

    def _token_count(self, text: str) -> int:
        """Whisper tokens in ``text``; 0 when the pipeline exposes no tokenizer."""
        tokenizer = getattr(getattr(self._asr, "model", None), "hf_tokenizer", None)
        if tokenizer is None or not text:
            return 0
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, task: str = "transcribe") -> dict:
        self._ensure_asr()
        logger.info("whisperx transcribing %s (word_timestamps=%s)", audio_path, word_timestamps)
        # Decode via VoiceStudio's validated ffmpeg, NOT whisperx.load_audio's bare
        # "ffmpeg" PATH lookup which yields [WinError 193] -> "no segments" on
        # Windows (#479). Same 16 kHz mono s16le array whisperx expects.
        audio = _decode_audio_16k_mono(audio_path)
        request = whisper_request_options(language, None, None, task)
        try:
            result = None
            if language not in _dense_languages:
                result = self._asr.transcribe(audio, **request)
            # Each segment is one whole window until alignment splits it.
            if result is None or any(
                _window_ran_out(self._token_count(text), text)
                for text in (seg.get("text") or "" for seg in result.get("segments") or [])
            ):
                result = (
                    self._decode_sequentially(audio, request)
                    or result
                    or self._asr.transcribe(audio, **request)
                )
        except IndexError:
            logger.info("whisperx found no speech segments")
            result = {"segments": [], "language": language or "en"}
        lang = result.get("language", "en")
        raise_if_cancelled()

        # Forced alignment when available — drastically improves word boundary
        # accuracy (±10-30 ms vs Whisper's ±100-300 ms). Skip for rare-language
        # audio where no wav2vec2 aligner exists.
        if word_timestamps:
            align = self._get_align(lang)
            if align is not None:
                model_a, metadata = align
                try:
                    result = _whisperx_align(
                        result["segments"], model_a, metadata, audio,
                        self._device, return_char_alignments=False,
                    )
                except Exception as e:
                    logger.warning("whisperx alignment failed: %s — using raw timestamps", e)

        # Normalise to the shape segment_transcript(...) expects: chunks +
        # segments + language metadata. whisperx's post-align result has
        # `segments` with `words: [{word, start, end, score}]`.
        segments = result.get("segments", [])
        chunks = [
            {"text": seg.get("text", ""),
             "timestamp": (seg.get("start"), seg.get("end"))}
            for seg in segments
        ]
        return {
            "chunks": chunks,
            "segments": [
                {
                    "text": seg.get("text", ""),
                    "start": seg.get("start"),
                    "end": seg.get("end"),
                    "words": seg.get("words", []) if word_timestamps else [],
                }
                for seg in segments
            ],
            "language": lang,
        }

    def unload(self) -> None:
        asr, self._asr = self._asr, None
        _sever_ct2_pipeline(asr)
        del asr
        release_align_models()
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

# ── Faster-Whisper (cross-platform fallback) ────────────────────────────────


class FasterWhisperBackend(ASRBackend):
    id = "faster-whisper"
    display_name = "Faster-Whisper (CTranslate2 — Linux/Windows/macOS)"
    # ROCm is admitted dynamically only for the checked Windows HIP binary.
    gpu_compat = ("cuda", "cpu")

    @classmethod
    def runtime_runs_out_of_process(cls):
        """Report automatic Windows ROCm inference containment."""
        from core.windows_rocm.asr_isolation import isolation_required

        return isolation_required()

    @classmethod
    def runtime_gpu_compat(cls):
        from core.windows_rocm.ct2 import gpu_compatible

        return gpu_compatible()

    def __init__(self, model_name: str | None = None):
        # Defaulting to the CTranslate2-converted large-v3 repo. Matches
        # KNOWN_MODELS in api/routers/setup.py so the first-run wizard
        # downloads what the backend will actually load.
        self._model_name = model_name or _load_model_id("faster-whisper")
        self._model = None  # lazy — first transcribe() loads weights
        # Set by _ensure_model() to the device/compute_type that actually loaded
        # (after the #551 compute_type / #255 OOM→CPU fallback chain).
        self._device: str | None = None
        self._compute_type: str | None = None
        self._fallback_reason: str | None = None
        self._fallback_stage: str | None = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        """Report isolated or in-process faster-whisper readiness without raising."""
        from core.windows_rocm.asr_isolation import availability_status as isolated_status

        if (status := isolated_status()) is not None:
            return status
        from core.windows_rocm.ct2 import availability_status

        if (status := availability_status()) is not None:
            return status
        ok, detail = _ctranslate2_execstack_ok()
        if not ok:
            return False, f"faster-whisper cannot load CTranslate2: {detail}"
        try:
            from core.windows_rocm.ct2 import prepare_import

            prepare_import()
            import_probe.ensure_importable(
                "faster_whisper", prepare="core.windows_rocm.ct2:prepare_import"
            )
        except ImportError as e:
            return False, f"faster-whisper not installed: {e}"
        except Exception as e:  # noqa: BLE001
            # faster-whisper pulls in CTranslate2, whose .so is rejected by
            # hardened kernels / newer glibc ("cannot enable executable stack",
            # #692) — an OSError. Report unavailable so we fall back, not crash.
            return False, f"faster-whisper failed to load ({type(e).__name__}): {e}"
        return _ctranslate2_cudnn_ok()

    def _ensure_model(self):
        """Lazily initialize isolated or local faster-whisper with device fallback."""
        from core.windows_rocm.asr_isolation import ensure_isolated

        if ensure_isolated(self):
            return
        if self._model is not None:
            return
        ok, detail = _ctranslate2_execstack_ok()
        if not ok:
            raise ImportError(f"faster-whisper cannot load CTranslate2: {detail}")
        from core.windows_rocm.ct2 import prepare_import

        prepare_import()
        from faster_whisper import WhisperModel
        # Device / compute-type auto-pick:
        #   - CUDA present → GPU fp16
        #   - Apple Silicon / CPU → CPU int8 (fastest on CPU, negligible
        #     WER regression vs fp32 for whisper-large-v3)
        device, compute_type = "cpu", "int8"
        # Torch's cuda namespace also represents HIP; the shared gate verifies
        # the exact Windows CT2 binary before admitting that family (#1529).
        if _ctranslate2_cuda_ok():
            device, compute_type = "cuda", "float16"
        logger.info(
            "faster-whisper loading %s on %s (%s)",
            self._model_name, device, compute_type,
        )
        # Try the per-device compute_type chain (cuda: float16 → int8_float16 →
        # int8; cpu: int8 → float32). A GPU without efficient fp16 (older
        # Maxwell/Pascal, GTX 16xx, or a CTranslate2/cuDNN mismatch) raises a
        # *ValueError* at construction (#551) — degrade to the next candidate
        # instead of failing every chunk. A genuine CUDA OOM falls back to CPU
        # (slower, same model/accuracy), preserving the existing #255 behaviour.
        candidates = _compute_type_candidates(device)
        if compute_type in candidates:
            candidates = candidates[candidates.index(compute_type):]
        last_err: Exception | None = None
        while True:
            for ct in candidates:
                try:
                    self._model = WhisperModel(
                        _whisper_source(self._model_name), device=device, compute_type=ct,
                        **_whisper_thread_kwargs(device),
                    )
                    self._device, self._compute_type = device, ct
                    return
                except (ValueError, RuntimeError) as e:
                    last_err = e
                    if _is_compute_type_error(str(e)):
                        logger.warning(
                            "faster-whisper %s unsupported on %s — trying next "
                            "compute_type. Detail: %s", ct, device, e,
                        )
                        continue
                    if device == "cuda" and "out of memory" in str(e).lower():
                        # Stop scanning GPU candidates; fall back to CPU below.
                        break
                    raise
            # Exhausted candidates for this device. If we were on CUDA and the
            # last failure was an OOM, retry on CPU with its candidates (#255).
            if device == "cuda" and last_err is not None and (
                "out of memory" in str(last_err).lower()
            ):
                logger.warning(
                    "faster-whisper CUDA OOM loading %s — retrying on CPU "
                    "(slower). Free VRAM (Flush the TTS model) for GPU-speed "
                    "ASR. Detail: %s", self._model_name, last_err,
                )
                try:
                    import torch
                    torch.cuda.empty_cache()
                except Exception:  # noqa: BLE001 — cache clear is best-effort
                    pass
                device = "cpu"
                self._fallback_reason = "CUDA memory was exhausted while loading the engine"
                self._fallback_stage = "model_load"
                candidates = _compute_type_candidates(device)
                compute_type = candidates[0]
                continue
            # All candidates exhausted (and no OOM→CPU retry available) — surface
            # the last error.
            raise last_err

    def _batched_pipeline(self):
        """Lazily wrap the model in BatchedInferencePipeline (CUDA only), else None."""
        if getattr(self, "_batched", None) is False or getattr(self, "_device", None) != "cuda":
            return None
        if not whisper_batching_enabled():
            return None
        cached = getattr(self, "_batched_pipe", None)
        if cached is not None and getattr(self, "_batched_for", None) is self._model:
            return cached
        try:
            from faster_whisper import BatchedInferencePipeline

            self._batched_pipe = _token_limit_watcher(BatchedInferencePipeline)(self._model)
            self._batched_for = self._model
            return self._batched_pipe
        except Exception as e:  # noqa: BLE001 — older faster-whisper: stay sequential
            logger.info("faster-whisper batched pipeline unavailable (%s) — sequential decode", e)
            self._batched = False
            return None

    def supports_translation(self) -> bool:
        return whisper_checkpoint_translates(self._model_name)

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, initial_prompt: str | None = None,
                   temperature: float | None = None,
                   task: str = "transcribe") -> dict:
        """Transcribe through the active worker or local model and normalize segments."""
        self._ensure_model()
        if getattr(self, "_rocm_asr_proxy", None) is not None:
            from core.windows_rocm.asr_isolation import transcribe_isolated

            return transcribe_isolated(
                self, audio_path, word_timestamps=word_timestamps, language=language,
                initial_prompt=initial_prompt, temperature=temperature, task=task)
        logger.info(
            "faster-whisper transcribing %s (word_timestamps=%s)",
            audio_path, word_timestamps,
        )
        # faster-whisper returns a generator of Segment objects + an Info
        # struct. Materialise the generator so downstream consumers can
        # index / re-iterate.
        from services.performance_profiles import asr_decode_defaults

        decode_kwargs = dict(
            word_timestamps=word_timestamps,
            vad_filter=True,  # built-in Silero VAD — cleaner segment starts
            **asr_decode_defaults(),
            **WHISPER_LONG_FORM_OPTIONS,
            **whisper_request_options(language, initial_prompt, temperature, task),
        )
        segments = info = cut_off = None
        pipeline = None if language in _dense_languages else self._batched_pipeline()
        if pipeline is not None:
            try:
                with _BATCHED_DECODE_LOCK:
                    pipeline.ran_out_of_tokens = False
                    segments_iter, info = pipeline.transcribe(
                        audio_path, batch_size=whisper_batch_size(),
                        without_timestamps=False, **decode_kwargs)
                    segments_iter = _collect_segments(segments_iter)
                    ran_out = pipeline.ran_out_of_tokens
                # The batched decoder (faster-whisper 1.2.x) skips the sequential
                # path's no-speech rejection; apply the same rule (defaults:
                # no_speech_threshold 0.6, log_prob_threshold -1.0).
                segments = [
                    seg for seg in segments_iter
                    if not (
                        (getattr(seg, "no_speech_prob", None) or 0.0) > 0.6
                        and (getattr(seg, "avg_logprob", None) if getattr(seg, "avg_logprob", None) is not None else 0.0) < -1.0
                    )
                ]
                if ran_out:
                    logger.info("faster-whisper reached Whisper's text limit; decoding sequentially")
                    if any((seg.text or "").strip() for seg in segments):
                        cut_off = segments, info
                    segments = info = None
            except InferenceCancelled:
                raise
            except Exception as e:  # noqa: BLE001 — any batched failure → sequential path
                from core.scrub import scrub_text
                logger.warning(
                    "faster-whisper batched decode failed (%s: %s) — falling back "
                    "to sequential decode", type(e).__name__, scrub_text(str(e)))
                self._batched = False
                segments = info = None
        if segments is None:
            try:
                segments_iter, info = self._model.transcribe(audio_path, **decode_kwargs)
                segments = _collect_segments(segments_iter)
            except InferenceCancelled:
                raise
            except Exception as e:  # noqa: BLE001 - re-raised unless batched text exists
                if cut_off is None:
                    raise
                from core.scrub import scrub_text
                logger.warning(
                    "sequential decode failed (%s: %s); keeping the batched text",
                    type(e).__name__, scrub_text(str(e)))
                segments = []
            if cut_off is not None:
                if any((seg.text or "").strip() for seg in segments):
                    _dense_languages.add(info.language)
                else:
                    segments, info = cut_off
        # Normalise to the shape segment_transcript(...) expects: a dict with
        # `chunks` (for backwards compat with mlx output) AND `segments` +
        # `language` (so callers that peek at language metadata keep working).
        chunks = [
            {"text": seg.text, "timestamp": (seg.start, seg.end)}
            for seg in segments
        ]
        out = {
            "chunks": chunks,
            "segments": [
                {
                    "text": seg.text,
                    "start": seg.start,
                    "end": seg.end,
                    "words": (
                        [
                            {
                                "word": w.word,
                                "start": w.start,
                                "end": w.end,
                                "probability": w.probability,
                            }
                            for w in (seg.words or [])
                        ]
                        if word_timestamps
                        else []
                    ),
                }
                for seg in segments
            ],
            "language": info.language,
            "language_probability": info.language_probability,
            "duration": info.duration,
        }
        return out

    def unload(self) -> None:
        # #memory: this cleared self._asr — an attribute FasterWhisperBackend
        # never assigns — so the actual model in self._model was never freed and
        # a warm faster-whisper stayed resident for the life of the process.
        # Clear the real handle so the model is released.
        """Release the isolated worker or local model and reclaim cached GPU memory."""
        from core.windows_rocm.asr_isolation import unload_isolated

        if unload_isolated(self):
            return
        model, self._model = getattr(self, "_model", None), None
        # The batched wrapper and its cache key both reference the model; drop
        # them too or the CUDA weights outlive the unload.
        _sever_ct2_pipeline(getattr(self, "_batched_pipe", None))
        _sever_ct2_pipeline(model)
        del model
        self._batched_pipe = None
        self._batched_for = None
        self._asr = None  # harmless if a subclass ever used it; keeps idempotence
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def execution_evidence_loaded(self) -> bool:
        """Check the live delegate when this instance uses isolated inference."""
        from core.windows_rocm.asr_isolation import isolation_required, evidence_loaded

        if isolation_required() or getattr(self, "_rocm_asr_proxy", None) is not None:
            return evidence_loaded(self)
        return super().execution_evidence_loaded()


# ── MLX Whisper (Apple Silicon optional) ────────────────────────────────────

# Default model for general transcription (dub pipeline etc.)
_MLX_MODEL_DEFAULT = "mlx-community/whisper-large-v3-mlx"
# Turbo model for dictation / capture — 5× faster, 0.8B params vs 1.5B.
_MLX_MODEL_TURBO = "mlx-community/whisper-large-v3-turbo"


def mlx_whisper_model_id() -> str:
    return os.environ.get("ASR_MODEL", _MLX_MODEL_DEFAULT)


class MLXWhisperBackend(ASRBackend):
    id = "mlx-whisper"
    display_name = "MLX Whisper (Apple Silicon CoreML)"
    gpu_compat = ("mps", "cpu")

    def __init__(self, model_name: str | None = None):
        self._model_name = model_name or _load_model_id("mlx-whisper")

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # #390: shared platform gate FIRST — one rule for MLX-Audio + MLX-Whisper.
        # Returns False on Linux/Windows/mac-Intel before any package import, so
        # a stray mlx-whisper wheel never reports available or advertises `mps`.
        from core.device_caps import mlx_supported
        ok, why = mlx_supported()
        if not ok:
            return False, why
        try:
            import_probe.ensure_importable("mlx_whisper")
            return True, "ready"
        # Catch OSError/RuntimeError too, not just ImportError: in a
        # PyInstaller bundle mlx's native dylib/metallib can fail to load
        # even when the package imports, raising OSError/RuntimeError. We must
        # report unavailable (so the picker falls back) rather than crash the
        # registry scan (Wave 4.4).
        except (ImportError, OSError, RuntimeError) as e:
            return False, f"mlx-whisper unavailable: {e}"

    def supports_translation(self) -> bool:
        return whisper_checkpoint_translates(self._model_name)

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, initial_prompt: str | None = None,
                   temperature: float | None = None,
                   task: str = "transcribe") -> dict:
        import mlx_whisper
        from services.model_manager import bound_mlx_cache

        bound_mlx_cache()
        logger.info(
            "MLX Whisper transcribing %s (model=%s, word_timestamps=%s)",
            audio_path, self._model_name, word_timestamps,
        )
        # Decode here, once, with the validated ffmpeg: handed a path,
        # mlx_whisper runs a bare `ffmpeg` from PATH, which a from-source
        # install may not have (same fix WhisperX got in #479).
        audio = _decode_audio_16k_mono(audio_path)
        # mlx_whisper decodes the whole file in one call with no hook, so a
        # cancelled request can only stop before it and before alignment.
        raise_if_cancelled()
        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=_local_model_source(self._model_name),
            word_timestamps=word_timestamps,
            **WHISPER_LONG_FORM_OPTIONS,
            **whisper_request_options(language, initial_prompt, temperature, task),
        )
        raise_if_cancelled()
        if word_timestamps and result.get("segments"):
            # wav2vec2 alignment gives ~10-30 ms word edges vs Whisper's
            # 100-300 ms, which matters for dub lip-sync. Reuses `audio`.
            result["segments"] = forced_align(
                result["segments"], audio, result.get("language", "en"),
            )
        # Normalise to the `chunks` shape the rest of the pipeline expects.
        if "segments" in result:
            result["chunks"] = [
                {"text": seg.get("text", ""),
                 "timestamp": (seg.get("start"), seg.get("end"))}
                for seg in result["segments"]
            ]
        return result

    def warmup(self) -> None:
        """Eagerly load model weights into memory so first transcribe is instant.

        mlx_whisper internally caches via a class-level ModelHolder singleton.
        Calling ``load_model`` triggers the download (if needed) and loads
        weights onto the GPU — subsequent transcribe() calls hit the warm cache.
        It must warm the same source ``transcribe`` passes: the singleton is
        keyed by that string, and a repo id asks the Hub for ``main`` (#2583).
        """
        import time
        t0 = time.perf_counter()
        try:
            from mlx_whisper.transcribe import ModelHolder
            import mlx.core as mx
            from services.model_manager import bound_mlx_cache

            bound_mlx_cache()
            # load_model populates the class-level singleton; after this call
            # the model is resident in unified memory.
            ModelHolder.get_model(_local_model_source(self._model_name), dtype=mx.float16)
            dt = time.perf_counter() - t0
            logger.info("MLX Whisper model '%s' warmed up in %.1fs", self._model_name, dt)
        except Exception as e:
            dt = time.perf_counter() - t0
            logger.warning("MLX Whisper warmup failed after %.1fs: %s", dt, e)


    def unload(self) -> None:
        # mlx-whisper owns the weights in a library-level singleton, not on
        # this wrapper. Dropping the wrapper alone retains unified memory.
        import sys
        module = sys.modules.get("mlx_whisper.transcribe")
        holder = getattr(module, "ModelHolder", None)
        # Its word-timing aligner is module-level too (#4573).
        release_align_models()
        if holder is None:
            return
        holder.model = None
        holder.model_path = None
        import gc
        gc.collect()
        mx = sys.modules.get("mlx.core")
        if mx is not None:
            mx.clear_cache()


# ── PyTorch Whisper fallback (CUDA / CPU via pipeline) ─────────────────────


class PyTorchWhisperBackend(ASRBackend):
    gpu_self_test_policy = "forceable"  # _pick_device uses get_best_device()
    id = "pytorch-whisper"
    display_name = "PyTorch Whisper (CUDA / CPU via transformers pipeline)"
    # Pure transformers pipeline → runs wherever torch does. A ROCm (HIP)
    # torch answers torch.cuda, so get_best_device() hands it the AMD GPU;
    # _auto_detect already prefers this engine on ROCm hosts.
    gpu_compat = ("cuda", "rocm", "mps", "cpu")

    @classmethod
    def runtime_gpu_compat(cls):
        """Include only the qualified opt-in Windows HIP runtime in GPU claims."""
        from core.windows_rocm.torch_asr import gpu_compatible

        return gpu_compatible(cls.gpu_compat)

    def __init__(self, asr_pipe=None, model_name: str | None = None):
        # Reuses the `_asr_pipe` attached to the TTS model when available.
        self._pipe = asr_pipe
        # A pipeline handed in belongs to the TTS model; only one this instance
        # built is released by unload().
        self._owns_pipe = asr_pipe is None
        # Explicit checkpoint override. The capture picker passes the model it
        # verified is installed (the catalogue's ROCm entry), so the gate, the
        # loader and the dictation preflight all name the same repo. Callers
        # that pass nothing keep the env-pinned/default resolution.
        self._explicit_model = model_name
        # One cold load per instance: dictation can share this backend across
        # concurrent requests, and a second GPU pipeline build can OOM.
        self._pipe_lock = threading.Lock()

    def _resolved_model_name(self) -> str:
        """The checkpoint this instance loads: explicit override, else the default."""
        return self._explicit_model or self._model_name()

    @property
    def execution_device(self):
        """Read the loaded pipeline's execution device rather than its intent."""
        device = getattr(self._pipe, "device", None)
        return str(device) if device is not None else None

    @property
    def dtype(self):
        """Read actual model parameter precision for execution diagnostics."""
        dtype = getattr(getattr(self._pipe, "model", None), "dtype", None)
        return str(dtype) if dtype is not None else None

    # Free VRAM needed on CUDA, where _ensure_pipe loads fp16 weights: the
    # weights (parameters x 2 bytes), the batch-16 decode workspace, and
    # headroom. Loading onto a nearly full card works, then the first
    # transcribe fails with a CUDA OOM and yields zero segments, so the device
    # pick checks this against actually-free VRAM first.
    #
    # #2041: this was a flat 5.0 GB for every model, sized for full large-v3.
    # The default is large-v3-turbo (0.81B parameters, about 1.6 GB in fp16),
    # so a 6 GB card with nothing else resident reported 5.0 GB free and was
    # sent to CPU every time, although CUDA transcribed the same audio in 37 s.
    _CUDA_VRAM_BUDGET_GB = 5.0  # full large-v3, and any model not listed below
    # fp16 weights (GB) of the OpenAI Whisper checkpoints, by exact repo id.
    # Anything else, including a fine-tune or a custom repo whose name happens
    # to contain "small" or "turbo", keeps the conservative 5.0 GB budget.
    _FP16_WEIGHTS_GB = {
        "openai/whisper-large-v3-turbo": 1.6,
        "openai/whisper-large-v3": 3.1,
        "openai/whisper-large-v2": 3.1,
        "openai/whisper-large": 3.1,
        "openai/whisper-medium": 1.5,
        "openai/whisper-medium.en": 1.5,
        "openai/whisper-small": 0.5,
        "openai/whisper-small.en": 0.5,
        "openai/whisper-base": 0.15,
        "openai/whisper-base.en": 0.15,
        "openai/whisper-tiny": 0.08,
        "openai/whisper-tiny.en": 0.08,
    }
    _CUDA_WORKSPACE_GB = 1.5  # batch 16 x 15 s chunks
    _CUDA_HEADROOM_GB = 0.5

    @classmethod
    def _cuda_budget_gb(cls, model_name: str) -> float:
        """Free VRAM (GB) this model needs on CUDA; never above the 5.0 GB
        that full large-v3 was measured to need."""
        weights_gb = cls._FP16_WEIGHTS_GB.get((model_name or "").strip().lower())
        if weights_gb is None:
            return cls._CUDA_VRAM_BUDGET_GB
        return min(
            cls._CUDA_VRAM_BUDGET_GB,
            weights_gb + cls._CUDA_WORKSPACE_GB + cls._CUDA_HEADROOM_GB,
        )

    @staticmethod
    def _model_name() -> str:
        return os.environ.get(
            "OMNIVOICE_PYTORCH_ASR_MODEL", "openai/whisper-large-v3-turbo"
        )

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        from services.pytorch_whisper_options import dependency_status

        return dependency_status()

    @classmethod
    def _pick_device(cls, model_name: str | None = None) -> str:
        from services.model_manager import get_best_device

        device = str(get_best_device())
        if not device.startswith("cuda") or os.environ.get(
            "OMNIVOICE_ASR_VRAM_PREFLIGHT", "1"
        ).strip().lower() in ("0", "false", "no"):
            return device
        try:
            import torch

            free, _total = torch.cuda.mem_get_info()
            free_gb = free / 1024**3
        except Exception:  # noqa: BLE001 — an unavailable probe must not block ASR
            return device
        model_name = model_name or cls._model_name()
        budget_gb = cls._cuda_budget_gb(model_name)
        if free_gb >= budget_gb:
            return device
        logger.warning(
            "PyTorch Whisper VRAM preflight: %.1f GB free < %.1f GB needed "
            "for %s on CUDA — using CPU instead. Close other GPU apps or Flush "
            "models to restore GPU-speed ASR, or set "
            "OMNIVOICE_ASR_VRAM_PREFLIGHT=0 to skip this check.",
            free_gb,
            budget_gb,
            model_name,
        )
        return "cpu"

    def ensure_loaded(self) -> None:
        # Unlike the CTranslate2 backends, this fallback used to inherit the
        # protocol's no-op loader. Import/model failures therefore appeared on
        # every chunk as the misleading "produced no segments" result. Load it
        # once during the stream preflight so the real failure is reported once.
        self._ensure_pipe()

    def _ensure_pipe(self):
        """Lazily create the standalone PyTorch Whisper pipeline on the chosen device."""
        if self._pipe is not None:
            return
        # Dictation can run several requests against this one shared backend, so
        # two cold loads could otherwise both build a GPU pipeline and one could
        # fail on VRAM. Serialise the cold path and re-check under the lock.
        with self._pipe_lock:
            if self._pipe is not None:
                return
            self._build_pipe()

    def unload(self) -> None:
        """Drop a pipeline this instance built and return its device memory.

        The inherited no-op kept the weights resident, so releasing an
        ephemeral reference recognizer freed nothing before the next one or the
        TTS model loaded (#4740 review). A pipeline borrowed from the TTS model
        is left alone. The next transcription rebuilds lazily. The idle release
        goes through ``unload_when_idle`` (the transcribe lease), so a running
        request keeps its pipeline until it finishes.
        """
        if not getattr(self, "_owns_pipe", True):
            return
        with self._pipe_lock:
            pipe, self._pipe = self._pipe, None
        if pipe is None:
            return
        device = str(getattr(pipe, "device", "") or "")
        del pipe
        import gc

        gc.collect()
        if device and not device.startswith("cpu"):
            from services.model_manager import release_device_cache

            release_device_cache(device=device)

    def _build_pipe(self):
        """Build the standalone pipeline. Caller holds ``_pipe_lock``."""
        # Build a standalone transformers Whisper pipeline on demand. This runs
        # on PyTorch's own stack (cuDNN 9 ships with torch), so it works as a
        # fallback on machines where WhisperX / faster-whisper can't load
        # cuDNN 8 (the `cudnn_ops_infer64_8.dll` failure, issue #255) — and it
        # needs neither OMNIVOICE_PRELOAD_TTS_ASR=1 nor a loaded TTS model.
        # When the TTS model already has an ASR head, dub_core passes it via the
        # constructor and this path is skipped.
        import torch
        try:
            from transformers import pipeline as hf_pipeline
        except ImportError as exc:
            # Keep ImportError for deep-load fallback, but do not relabel an
            # installed package's broken transitive import as an absent package.
            raise ImportError(f"PyTorch Whisper could not load Transformers pipeline: {exc}") from exc
        model_name = self._resolved_model_name()
        device = self._pick_device(model_name)
        asr_dtype = torch.float16 if str(device).startswith("cuda") else torch.float32
        logger.info(
            "PyTorchWhisperBackend: loading standalone ASR pipeline %s on %s",
            model_name, device,
        )
        try:
            self._pipe = hf_pipeline(
                "automatic-speech-recognition",
                model=_local_model_source(model_name),
                dtype=asr_dtype,
                # `device_map="cpu"` only controls weight placement; the
                # pipeline can still choose CUDA as its execution device.
                # `device` is the pipeline-level contract and keeps the
                # low-VRAM fallback entirely on CPU.
                device=device,
            )
        except Exception as e:
            # Pipeline construction can fail for OOM, an unreadable checkpoint,
            # missing packages or networking. Do not inject AutoFeatureExtractor
            # into every exception: that makes the failure classifier invent a
            # dependency mismatch and recommend an unrelated reinstall (#2128).
            raise RuntimeError(
                f"PyTorch Whisper ASR initialization failed: {type(e).__name__}: {e}"
            ) from e

    # Candidate batch sizes on a dedicated GPU (CUDA or Intel XPU), biggest first. The load-time VRAM check only
    # accounts for model weights; activation memory grows with the batch, so
    # a large batch may still not fit. Word-level timestamps retain
    # cross-attention tensors for every item in the batch, so that mode
    # starts lower.
    _CUDA_BATCH_LADDER = (16, 4, 1)
    _CUDA_BATCH_LADDER_WORDS = (8, 2, 1)

    @staticmethod
    def _is_oom(exc: BaseException) -> bool:
        """True when `exc` signals GPU memory exhaustion. Never raises."""
        try:
            try:
                import torch

                oom_type = torch.cuda.OutOfMemoryError
            except Exception:  # noqa: BLE001
                oom_type = None
            if oom_type is not None and isinstance(exc, oom_type):
                return True
            from core.failure import is_gpu_oom

            # Covers every accelerator's spelling, incl. Intel XPU's
            # UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY.
            return "out of memory" in str(exc).casefold() or is_gpu_oom(exc)
        except Exception:  # noqa: BLE001
            return False

    # Free host RAM (GB) below which the CPU fallback stops asking for word
    # timestamps: segment timestamps need no attention tensors at all.
    _CPU_WORD_TIMESTAMP_MIN_FREE_GB = 3.0

    def _limit_encoder_attention(self) -> None:
        """Stop the encoder from retaining its self-attention maps.

        Word timestamps make transformers request ``output_attentions`` for the
        whole model, so the encoder keeps a ``[batch, heads, 1500, 1500]`` map
        per layer (about 0.18 GB per layer per sample for large-v3-turbo: 11 GB
        at batch 2) although DTW alignment reads only decoder cross-attention.
        A forward pre-hook pins the encoder's flag off; the decoder keeps its
        cross-attentions, so word timestamps are unchanged. Idempotent, and a
        pipeline whose model cannot take the hook is left as it was.
        """
        encoder = getattr(getattr(getattr(self._pipe, "model", None), "model", None), "encoder", None)
        if encoder is None or getattr(encoder, "_vs_no_encoder_attentions", False):
            return
        try:
            def _force_off(_module, args, kwargs):
                if kwargs.get("output_attentions"):
                    kwargs["output_attentions"] = False
                return args, kwargs

            encoder.register_forward_pre_hook(_force_off, with_kwargs=True)
            encoder._vs_no_encoder_attentions = True
        except Exception as exc:  # noqa: BLE001 — memory optimisation only
            logger.warning(
                "PyTorch Whisper: could not disable encoder attention capture "
                "(%s: %s); word timestamps will use more memory.",
                type(exc).__name__, exc,
            )

    @classmethod
    def _host_free_gb(cls) -> float | None:
        try:
            import psutil

            return psutil.virtual_memory().available / 1024**3
        except Exception:  # noqa: BLE001 — unknown RAM must not block ASR
            return None

    def _cpu_word_timestamps_ok(self, word_timestamps: bool) -> bool:
        """On CPU, keep word timestamps only while host RAM has headroom."""
        if not word_timestamps:
            return False
        free_gb = self._host_free_gb()
        if free_gb is not None and free_gb < self._CPU_WORD_TIMESTAMP_MIN_FREE_GB:
            logger.warning(
                "PyTorch Whisper on CPU: only %.1f GB RAM free (< %.1f GB) — "
                "using segment timestamps instead of word timestamps to avoid "
                "exhausting memory.",
                free_gb, self._CPU_WORD_TIMESTAMP_MIN_FREE_GB,
            )
            return False
        return True

    def _call_pipe(self, audio, rate, batch, word_timestamps, generate_kwargs):
        options = {
            "return_timestamps": "word" if word_timestamps else True,
            "chunk_length_s": 15,
            "batch_size": batch,
        }
        if generate_kwargs:
            options["generate_kwargs"] = generate_kwargs
        result = self._pipe({"array": audio, "sampling_rate": rate}, **options)
        if isinstance(result, dict):
            # Record what was decoded, not what was asked: the CPU low-RAM rule
            # downgrades a word request to phrase-level chunks, which must not
            # be reported as words.
            result["timestamp_granularity"] = "word" if word_timestamps else "segment"
        return result

    def _run_with_oom_fallback(self, audio, rate, word_timestamps, generate_kwargs):
        """Run the pipeline; on a dedicated GPU shrink the batch after each OOM,
        and as a last resort finish on CPU."""
        def attempt(batch):
            return self._call_pipe(audio, rate, batch, word_timestamps, generate_kwargs)

        if not self._pipe_on_gpu():
            return self._attempt_on_cpu(audio, rate, word_timestamps, generate_kwargs)
        sizes = list(
            self._CUDA_BATCH_LADDER_WORDS if word_timestamps
            else self._CUDA_BATCH_LADDER
        )
        while sizes:
            current = sizes.pop(0)
            try:
                return attempt(current)
            except Exception as exc:
                if not self._is_oom(exc):
                    raise
                # Free the failed batch's activations, still pinned by this
                # traceback, before the smaller retry.
                from services.model_manager import release_after_oom

                release_after_oom(exc)
            if sizes:
                logger.warning(
                    "Whisper hit a GPU memory limit with batch=%d; trying batch=%d. "
                    "Closing other GPU programs would free VRAM.",
                    current, sizes[0],
                )
        logger.warning(
            "Whisper cannot fit even a single-item batch on the GPU; "
            "moving the pipeline to CPU for this request."
        )
        self._rebuild_on_cpu()
        return self._attempt_on_cpu(audio, rate, word_timestamps, generate_kwargs)

    def _attempt_on_cpu(self, audio, rate, word_timestamps, generate_kwargs):
        # Only a pipeline that really sits on the CPU gets batch 1 and the
        # host-RAM rule; MPS also lands here (it is not on the CUDA/XPU ladder)
        # and keeps its batch of 2 and the requested word timestamps.
        if not self._pipe_on_cpu():
            return self._call_pipe(audio, rate, 2, word_timestamps, generate_kwargs)
        # Batch 1: float32 activations on CPU gain nothing from batching.
        return self._call_pipe(
            audio, rate, 1, self._cpu_word_timestamps_ok(word_timestamps),
            generate_kwargs,
        )

    def _pipe_on_cpu(self) -> bool:
        try:
            return str(getattr(self._pipe, "device", "cpu")).lower().startswith("cpu")
        except Exception:  # noqa: BLE001
            return True

    def _rebuild_on_cpu(self) -> None:
        """Move the existing pipeline to CPU without resolving any model files."""
        import torch

        # Keep the loaded checkpoint, tokenizer and feature extractor. Looking
        # up the default model here could download a different model offline.
        gpu = str(getattr(self._pipe, "device", "") or "")
        self._pipe.model.to(device="cpu", dtype=torch.float32)
        self._pipe.device = torch.device("cpu")
        if gpu and not gpu.startswith("cpu"):
            # Return the weights' blocks to the GPU they left (CUDA or XPU).
            from services.model_manager import release_device_cache

            release_device_cache(device=gpu)

    def supports_translation(self) -> bool:
        # A reused TTS-model ASR head may differ from the env default: ask the
        # loaded pipeline first.
        """Check the loaded or configured checkpoint for multilingual translation support."""
        from services.pytorch_whisper_options import english_only

        if english_only(self._pipe):
            return False
        loaded = getattr(getattr(self._pipe, "model", None), "name_or_path", None)
        return whisper_checkpoint_translates(loaded or self._resolved_model_name())

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, task: str = "transcribe") -> dict:
        """Decode audio and normalize PyTorch Whisper output with safe generation options."""
        import soundfile as sf
        self._ensure_pipe()
        self._limit_encoder_attention()
        # transformers' Whisper generate() takes language/task; a prompt needs
        # tokenizer-specific prompt_ids, so it is not advertised here.
        generate_kwargs = whisper_request_options(language, None, None, task)
        from services.pytorch_whisper_options import generation_options

        generate_kwargs = generation_options(self._pipe, generate_kwargs)
        # #2039: libsndfile cannot open MP4/M4A (AAC), which /transcribe and
        # the MCP tool both accept. Those decode through the validated ffmpeg
        # path, which resamples to 16 kHz properly. Anything soundfile can
        # read keeps its native rate, so the pipeline's band-limited
        # resampler does the conversion rather than a linear interpolation.
        try:
            audio_np, sr = sf.read(audio_path, dtype="float32")
        except Exception:
            audio_np, sr = _decode_audio_16k_mono(audio_path), 16000
        if audio_np.ndim > 1:
            audio_np = audio_np.mean(axis=1)

        result = self._run_with_oom_fallback(
            audio_np, sr, word_timestamps, generate_kwargs
        )
        return result if isinstance(result, dict) else {"chunks": [], "raw": result}

    def _pipe_on_gpu(self) -> bool:
        # Look at the built pipeline, not torch.cuda.is_available(): it may sit
        # on CPU even on a CUDA host. get_best_device() also picks XPU on Intel Arc.
        try:
            return str(getattr(self._pipe, "device", "cpu")).lower().startswith(("cuda", "xpu"))
        except Exception:  # noqa: BLE001
            return False


# ── NeMo Parakeet TDT (NVIDIA — Open ASR Leaderboard SOTA, 25 langs) ────────


class NeMoASRBackend(ASRBackend):
    """NVIDIA Parakeet TDT via NeMo toolkit.

    FastConformer encoder + Token-and-Duration Transducer decoder.
    Beats Whisper large-v3 on English benchmarks (~6% WER).
    Supports 25 (mostly European) languages with auto language detection.
    CUDA or CPU — parakeet-tdt-0.6b-v3 measured RTF 0.08–0.23 on an Apple
    Silicon M2 *CPU* (2026-07-02), ~20× faster than faster-whisper large-v3
    int8 on the same host, so the old hard CUDA gate was a false claim.
    """
    id = "nemo-parakeet"
    # Linux HIP Torch exposes AMD devices through torch.cuda; Windows ROCm
    # is not claimed without validation of the NeMo runtime.
    gpu_compat = ("cuda", "cpu") if os.name == "nt" else ("cuda", "rocm", "cpu")
    display_name = "Parakeet TDT (NVIDIA NeMo — 25 langs, CUDA/CPU)"

    def __init__(self):
        self._model_name = os.environ.get(
            "ASR_MODEL_NEMO", "nvidia/parakeet-tdt-0.6b-v3"
        )
        self._model = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # No CUDA gate: the 0.6B TDT model is comfortably faster than realtime
        # on CPU (see class docstring), so availability is a pure dependency
        # check and engine_routing picks the effective device from gpu_compat.
        try:
            import torch  # noqa: F401
        except ImportError:
            return False, "PyTorch not installed"
        try:
            import_probe.ensure_importable("nemo.collections.asr")
            return True, "ready"
        except ImportError as e:
            return False, f"nemo_toolkit[asr] not installed: {e}"
        except Exception as e:  # noqa: BLE001 - native load failure / probe crash
            return False, f"nemo_toolkit[asr] failed to load ({type(e).__name__}): {e}"

    def _ensure_model(self):
        if self._model is not None:
            return
        import nemo.collections.asr as nemo_asr
        logger.info("NeMo loading %s", self._model_name)
        if getattr(self, "_offline_archive", None):
            self._model = nemo_asr.models.ASRModel.restore_from(restore_path=self._offline_archive)
            return
        self._model = nemo_asr.models.ASRModel.from_pretrained(
            model_name=self._model_name
        )

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True) -> dict:
        self._ensure_model()
        logger.info(
            "NeMo Parakeet transcribing %s (word_timestamps=%s)",
            audio_path, word_timestamps,
        )
        outputs = self._model.transcribe(
            [audio_path], timestamps=word_timestamps
        )
        # NeMo returns a list of Hypothesis objects with .text and optional
        # .timestep / .alignments. Normalise to VoiceStudio's expected shape.
        hyp = outputs[0] if outputs else None
        if hyp is None:
            return {"chunks": [], "segments": [], "language": "en"}

        text = hyp.text if hasattr(hyp, "text") else str(hyp)

        # Extract word-level timestamps if available
        words = []
        segments_out = []
        # NeMo 2.2 renamed ``timestep`` to ``timestamp``. Only start/end are
        # seconds; start_offset/end_offset count encoder frames.
        ts = getattr(hyp, "timestamp", None)
        if not isinstance(ts, dict):
            ts = getattr(hyp, "timestep", None)
        if word_timestamps and isinstance(ts, dict):
            words = [
                {"word": w.get("word", ""), "start": float(w["start"]), "end": float(w["end"])}
                for w in ts.get("word") or () if "start" in w and "end" in w
            ]
            for sentence in ts.get("segment") or ():
                if (sentence.get("segment") or "").strip() and "start" in sentence and "end" in sentence:
                    start, end = float(sentence["start"]), float(sentence["end"])
                    segments_out.append({
                        "text": sentence["segment"].strip(), "start": start, "end": end,
                        "words": [w for w in words if start <= (w["start"] + w["end"]) / 2 <= end],
                    })

        # Without sentence times, the full transcription is one segment.
        if text.strip() and not segments_out:
            segments_out.append({
                "text": text,
                "start": words[0]["start"] if words else 0.0,
                "end": words[-1]["end"] if words else None,
                "words": words,
            })

        chunks = [
            {"text": seg["text"], "timestamp": (seg["start"], seg["end"])}
            for seg in segments_out
        ]
        return {
            "chunks": chunks,
            "segments": segments_out,
            "language": "en",  # Parakeet v3 auto-detects but doesn't expose it cleanly
        }

    def unload(self) -> None:
        self._model = None
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


# ── Parakeet TDT v3 via MLX (Apple Silicon — the mac Parakeet tier) ─────────

# Default model for the parakeet-mlx backend. ~1.2 GB download, ~2 GB unified
# memory at runtime, 25 European languages, TDT token/word timestamps.
_PARAKEET_MLX_DEFAULT = "mlx-community/parakeet-tdt-0.6b-v3"


class ParakeetMLXBackend(ASRBackend):
    """NVIDIA Parakeet TDT v3 on Apple Silicon via MLX (senstella/parakeet-mlx).

    Gives macs the Parakeet tier that CUDA/CPU users already have through
    sherpa-onnx / NeMo: 25 European languages, TDT token timestamps (so word
    timing comes from the decoder itself — no wav2vec2 alignment pass needed),
    ~2 GB unified memory, dictation-grade speed on the GPU. Unlike the
    nemo-parakeet backend it needs no nemo_toolkit (whose transformers pin
    conflicts with ours) — parakeet-mlx is a small pure-Python package on top
    of mlx, installed by default on Apple Silicon source installs.
    """
    id = "parakeet-mlx"
    display_name = "Parakeet TDT v3 (MLX — Apple Silicon, 25 langs)"
    # MLX runs on the unified-memory GPU only; there is no meaningful CPU tier
    # (is_available hard-gates on Apple Silicon via mlx_supported()).
    gpu_compat = ("mps",)

    def __init__(self, model_name: str | None = None):
        self._model_name = model_name or os.environ.get(
            "ASR_MODEL_PARAKEET_MLX", _PARAKEET_MLX_DEFAULT,
        )
        self._model = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # Shared platform gate FIRST — one rule for every MLX engine (#390).
        # Returns False on Linux/Windows/mac-Intel before any package import.
        from core.device_caps import mlx_supported
        ok, why = mlx_supported()
        if not ok:
            return False, why
        try:
            import_probe.ensure_importable("parakeet_mlx")
            return True, "ready"
        # OSError/RuntimeError too, not just ImportError: in a PyInstaller
        # bundle mlx's native dylib/metallib can fail to load even when the
        # package imports (same guard as MLXWhisperBackend).
        except (ImportError, OSError, RuntimeError) as e:
            return False, f"parakeet-mlx unavailable: {e}"

    def _ensure_model(self):
        if self._model is not None:
            return
        import parakeet_mlx
        from services.model_manager import bound_mlx_cache

        bound_mlx_cache()
        logger.info("parakeet-mlx loading %s", self._model_name)
        self._model = parakeet_mlx.from_pretrained(_local_model_source(self._model_name))

    def ensure_loaded(self) -> None:
        self._ensure_model()

    @staticmethod
    def _tokens_to_words(tokens) -> list[dict]:
        """Merge parakeet-mlx AlignedTokens (subword pieces; a leading space
        marks a word start) into whisper-shaped word dicts."""
        words: list[dict] = []
        for tok in tokens:
            text = tok.text or ""
            if not text.strip():
                continue
            if text.startswith(" ") or not words:
                words.append({
                    "word": text,
                    "start": float(tok.start),
                    "end": float(tok.end),
                })
            else:
                words[-1]["word"] += text
                words[-1]["end"] = float(tok.end)
        for w in words:
            w["word"] = w["word"].strip()
        return words

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None) -> dict:
        self._ensure_model()
        logger.info(
            "parakeet-mlx transcribing %s (model=%s, word_timestamps=%s)",
            audio_path, self._model_name, word_timestamps,
        )
        # chunk_duration bounds unified-memory use on long files (the
        # upstream-recommended long-audio setting); short capture buffers and
        # bounded dub chunks are unaffected.
        result = self._model.transcribe(audio_path, chunk_duration=120.0)

        # Map AlignedResult (sentences → subword tokens with start/end) to the
        # repo's standard shape: segments/words dicts + `chunks`, like the
        # other backends.
        segments_out = []
        for sent in result.sentences:
            text = (sent.text or "").strip()
            if not text:
                continue
            seg = {
                "text": text,
                "start": float(sent.start),
                "end": float(sent.end),
                "words": self._tokens_to_words(sent.tokens) if word_timestamps else [],
            }
            segments_out.append(seg)

        chunks = [
            {"text": seg["text"], "timestamp": (seg["start"], seg["end"])}
            for seg in segments_out
        ]
        return {
            "text": (result.text or "").strip(),
            "chunks": chunks,
            "segments": segments_out,
            # Parakeet v3 auto-detects among its 25 languages but does not
            # expose the pick — report the caller's requested language when
            # given, else None. Never hardcode 'en': consumers treat this
            # value as detected truth (aligner pick, UI badge), and this
            # backend serves 25 languages, not one.
            "language": language,
        }

    def unload(self) -> None:
        self._model = None
        import gc
        gc.collect()
        try:
            import mlx.core as mx
            mx.clear_cache()  # release MLX's unified-memory buffer cache
        except Exception:  # noqa: BLE001 — best-effort; absent on older mlx
            pass


# ── Moonshine (edge-optimized, variable-length — from ASR Leaderboard) ─────


#: Moonshine loses and repeats sentences in long audio; with pieces of this
#: length, cut at pauses, both sizes kept every sentence.
_MOONSHINE_MAX_CHUNK_S = 30.0


def _moonshine_onnx_folder(name: str) -> str | None:
    """Folder with the ONNX files, when the user set up ``useful-moonshine-onnx``
    themselves. It keeps working; new setups need no extra package."""
    import importlib.util

    if importlib.util.find_spec("moonshine_onnx") is None:
        return None
    folder = name
    if not os.path.isabs(folder):
        size = name.rsplit("/", 1)[-1].lower().removeprefix("moonshine-")
        if size not in ("base", "tiny"):
            return None
        from huggingface_hub import try_to_load_from_cache

        encoder = try_to_load_from_cache(
            "UsefulSensors/moonshine", f"onnx/merged/{size}/float/encoder_model.onnx")
        if not isinstance(encoder, str):
            return None
        folder = os.path.dirname(encoder)
    try:
        complete = all(os.path.getsize(os.path.join(folder, file)) > 0
                       for file in ("encoder_model.onnx", "decoder_model_merged.onnx"))
    except OSError:
        return None
    return folder if complete else None


def _moonshine_folder(name: str) -> str | None:
    """Complete local folder with the files the bundled transformers loads."""
    folder = name if os.path.isabs(name) else _resolve_model_source(_licence_repo(name) or "")
    try:
        complete = os.path.isabs(folder) and all(
            os.path.getsize(os.path.join(folder, file)) > 0
            for file in ("config.json", "preprocessor_config.json", "tokenizer.json", "model.safetensors"))
    except OSError:
        return None
    return folder if complete else None


class MoonshineASRBackend(ASRBackend):
    """Moonshine through the transformers library the app already ships.

    Small English models for the CPU: variable-length input, so a short clip is
    not padded to 30 seconds as with Whisper. Loads what the Model Catalogue
    installs (``UsefulSensors/moonshine-base`` / ``-tiny``).
    """
    id = "moonshine"
    gpu_compat = ("cpu",)  # edge/CPU-optimized by design
    display_name = "Moonshine (edge-optimized)"

    def __init__(self):
        self._model_name = os.environ.get("ASR_MODEL_MOONSHINE") or "moonshine/base"
        self._transcriber = None
        self._load_lock = threading.Lock()

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        import importlib.util

        if importlib.util.find_spec("transformers") is None:
            return False, "transformers not installed"
        return True, "ready"

    def ensure_loaded(self) -> None:
        with self._load_lock:
            if self._transcriber is None:
                self._transcriber = self._load()

    def _load(self):
        """A function from 16 kHz mono samples to text."""
        folder = _moonshine_folder(self._model_name)
        onnx = None if folder else _moonshine_onnx_folder(self._model_name)
        if onnx:
            import moonshine_onnx

            model = moonshine_onnx.MoonshineOnnxModel(
                models_dir=onnx, model_name=os.path.basename(os.path.normpath(onnx)))
            return lambda samples: " ".join(moonshine_onnx.transcribe(samples, model=model))

        import torch
        from transformers import AutoProcessor, MoonshineForConditionalGeneration

        if folder:
            source, where = folder, {"local_files_only": True}
        elif getattr(self, "_installed_only", False):
            raise FileNotFoundError("The installed Moonshine model is no longer complete")
        else:
            source = _local_model_source(_licence_repo(self._model_name) or self._model_name)
            from services.hf_revisions import CURATED_REVISIONS

            where = {"revision": CURATED_REVISIONS.get(source), "local_files_only": _local_only.get()}
        processor = AutoProcessor.from_pretrained(source, **where)  # nosec B615 -- catalogue models are pinned
        model = MoonshineForConditionalGeneration.from_pretrained(source, **where).eval()  # nosec B615

        def transcribe(samples) -> str:
            inputs = processor(samples, sampling_rate=16000, return_tensors="pt")
            # The authors' limit: speech has at most about 6.5 tokens a second,
            # anything beyond that is the model repeating itself.
            limit = max(8, int(len(samples) / 16000 * 6.5))
            with torch.inference_mode():
                tokens = model.generate(**inputs, max_new_tokens=limit)
            return processor.batch_decode(tokens, skip_special_tokens=True)[0]

        return transcribe

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True) -> dict:
        self.ensure_loaded()
        logger.info("Moonshine transcribing %s (model=%s)", audio_path, self._model_name)
        from services.inference_cancellation import raise_if_cancelled

        samples, sr = _load_audio_16k_mono_f32(audio_path)
        segments, start = [], 0
        for chunk in _split_sherpa_offline_chunks(samples, sr, _MOONSHINE_MAX_CHUNK_S):
            raise_if_cancelled()
            end = start + len(chunk)
            # Under 0.1 s is too short for the model, and it invents a word for
            # digital silence.
            if len(chunk) >= sr // 10 and float(abs(chunk).max()) > 1e-3:
                text = self._transcriber(chunk).strip()
                if text:
                    segments.append({"text": text, "start": start / sr, "end": end / sr, "words": []})
            start = end
        return {
            "chunks": [{"text": s["text"], "timestamp": (s["start"], s["end"])} for s in segments],
            "segments": segments,
            "language": "en",
            # The bounds are where the audio was cut, not where words are.
            "timestamps_available": False,
        }

    def unload(self) -> None:
        with self._load_lock:
            self._transcriber = None


# ── sherpa-onnx live dictation (ONNX, CPU, streaming + offline) ─────────────


def _load_audio_16k_mono_f32(audio_path: str):
    """Decode any audio file to 16 kHz mono float32 in [-1, 1] for sherpa.

    Prefers soundfile (WAV/FLAC — the dictation buffers are already WAV) and
    resamples to 16 kHz when needed; falls back to VoiceStudio's validated ffmpeg
    for containers soundfile can't read (WebM/Opus). 16 kHz is sherpa's cheapest
    feed; it resamples internally too, but doing it here keeps the contract tight.
    """
    import numpy as np
    try:
        import soundfile as sf
        data, sr = sf.read(audio_path, dtype="float32", always_2d=False)
        if getattr(data, "ndim", 1) > 1:
            data = data.mean(axis=1)
        data = np.ascontiguousarray(data, dtype=np.float32)
        if sr != 16000:
            # Lightweight linear resample — adequate for ASR features.
            n = int(round(len(data) * 16000 / sr))
            if n > 0:
                xp = np.linspace(0.0, 1.0, num=len(data), endpoint=False)
                x = np.linspace(0.0, 1.0, num=n, endpoint=False)
                data = np.interp(x, xp, data).astype(np.float32)
            sr = 16000
        return data, sr
    except Exception:
        # Container soundfile can't read (WebM/Opus) — use the validated ffmpeg
        # path, which already yields 16 kHz mono float32.
        return _decode_audio_16k_mono(audio_path), 16000


_SHERPA_OFFLINE_MAX_CHUNK_S = 120.0
_SHERPA_OFFLINE_WHISPER_MAX_CHUNK_S = 30.0
_SHERPA_OFFLINE_SEARCH_FRACTION = 0.25
_SHERPA_OFFLINE_MAX_SEARCH_S = 15.0
_SHERPA_OFFLINE_FRAME_S = 0.1
_SHERPA_OFFLINE_MIN_TAIL_S = 1.0


def _split_sherpa_offline_chunks(samples, sr: int | float, max_chunk_s: float) -> list:
    """Partition ``samples`` into bounded chunks, preferring quiet cuts.

    Feeding a long recording into a single sherpa-onnx offline stream exhausts
    memory (#4885) because offline Conformer/Whisper encoders process the whole
    sequence in one pass. Audio within ``max_chunk_s`` stays in a single chunk
    without copying; longer buffers cut at the quietest 100 ms frame inside the
    tail search window ending at ``max_chunk_s``.
    """
    total = len(samples)
    if total == 0:
        return []
    if not sr or sr <= 0 or max_chunk_s <= 0:
        return [samples]
    max_samples = max(1, int(round(max_chunk_s * sr)))
    if total <= max_samples:
        return [samples]

    import numpy as np

    search_s = min(_SHERPA_OFFLINE_MAX_SEARCH_S, max_chunk_s * _SHERPA_OFFLINE_SEARCH_FRACTION)
    search_samples = int(round(search_s * sr))
    frame_len = max(1, int(round(_SHERPA_OFFLINE_FRAME_S * sr)))
    # Avoid stranding a tiny terminal chunk with zero fbank frames in sherpa-onnx.
    min_tail = min(int(round(_SHERPA_OFFLINE_MIN_TAIL_S * sr)), max_samples // 2)

    chunks = []
    start = 0
    while start < total:
        end = start + max_samples
        if end >= total:
            chunks.append(samples[start:])
            break
        upper = end if total - end >= min_tail else max(start + 1, total - min_tail)
        search_start = max(start + frame_len, upper - search_samples)
        cut = upper
        if search_start < upper:
            window = np.asarray(samples[search_start:upper], dtype=np.float32)
            n_frames = len(window) // frame_len
            if n_frames >= 2:
                frames = window[: n_frames * frame_len].reshape(n_frames, frame_len)
                energies = np.mean(frames * frames, axis=1)
                if float(energies.min()) < float(energies.max()):
                    # Break ties toward the latest quiet frame to keep chunks full.
                    min_idx = n_frames - 1 - int(np.argmin(energies[::-1]))
                    cut = search_start + min_idx * frame_len + frame_len // 2
        if cut <= start:
            cut = upper
        chunks.append(samples[start:cut])
        start = cut
    return chunks


class SherpaDictationBackend(ASRBackend):
    """k2-fsa/sherpa-onnx ONNX dictation engine (CPU, live + offline).

    One :class:`ASRBackend` instance is bound to one of the seven sherpa
    dictation models (see :mod:`services.sherpa_dictation`). For the offline
    ``transcribe(path)`` contract it runs an ``OfflineRecognizer`` for offline
    models and a one-shot ``OnlineRecognizer`` decode for streaming models
    (so ``POST /transcribe`` works for every sherpa model). The *live* WS path
    drives the streaming recognizer incrementally — see ``capture_ws.py``.

    CPU provider only (cross-platform default-parity rule); no CUDA dep.
    """
    id = "sherpa-onnx-asr"
    display_name = "Sherpa-ONNX dictation (live, CPU — streaming + offline)"
    gpu_compat = ("cpu",)

    def __init__(self, model_id: str | None = None):
        from services import sherpa_dictation as _sd
        mid = model_id or sherpa_engine_model_id()
        spec = _sd.get_spec(mid)
        if spec is None:
            raise ValueError(
                f"Unknown sherpa dictation model {mid!r}. Known: "
                f"{[s.id for s in _sd.list_specs()]}"
            )
        self._spec = spec
        from services.performance_profiles import requested_tier
        self.performance_tier = requested_tier("dictation")
        self._rec = None  # lazy OfflineRecognizer / OnlineRecognizer
        # One backend is shared across live-dictation WS sessions (see
        # get_sherpa_dictation_backend), so guard the one-time recognizer build
        # against two sessions racing to construct it concurrently. Each session
        # still owns its own decode stream — only the recognizer is shared.
        self._rec_lock = threading.Lock()

    @property
    def spec(self):
        return self._spec

    @property
    def streaming(self) -> bool:
        return self._spec.streaming

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        from services.sherpa_dictation import sherpa_available
        return sherpa_available()

    def ensure_loaded(self) -> None:
        self._ensure_rec()

    def warmup(self) -> None:
        """Eagerly build the recognizer so the FIRST live-dictation session
        doesn't pay the 1.3–2.5s ONNX-session load (#888 'instant first
        dictation'). Called by the background capture-ASR preload; idempotent,
        and the built recognizer is reused across sessions via
        get_sherpa_dictation_backend (the same singleton the preload warms)."""
        self._ensure_rec()

    def _ensure_rec(self):
        if self._spec.kind == "transcribe-cpp":
            from services.speech_gguf import Session
            with self._rec_lock:
                if self._rec is None or self._rec.proc.poll() is not None:
                    self._rec = Session(self._spec)
            return
        if self._rec is not None:
            return
        with self._rec_lock:
            if self._rec is not None:
                return
            from services import sherpa_dictation as _sd
            if self._spec.kind == "tinyasr":
                from services.tinyasr import Recognizer
                self._rec = Recognizer(self._spec)
            elif self._spec.streaming:
                self._rec = _sd.build_online_recognizer(self._spec)
            else:
                self._rec = _sd.build_offline_recognizer(self._spec)

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True, initial_prompt: str | None = None) -> dict:
        self._ensure_rec()
        logger.info(
            "sherpa-onnx dictation transcribing %s (model=%s, kind=%s)",
            audio_path, self._spec.id, self._spec.kind,
        )
        samples, sr = _load_audio_16k_mono_f32(audio_path)
        if self._spec.kind in ("transcribe-cpp", "tinyasr"):
            return self._rec.decode(samples, sr, initial_prompt or "")
        if self._spec.streaming:
            text = self._decode_online_oneshot(samples, sr)
        else:
            text = self._decode_offline(samples, sr)
        return _sherpa_result(text, samples, sr)

    def _offline_max_chunk_s(self) -> float:
        if getattr(self._spec, "kind", None) == "offline-whisper":
            return _SHERPA_OFFLINE_WHISPER_MAX_CHUNK_S
        return _SHERPA_OFFLINE_MAX_CHUNK_S

    def _decode_offline(self, samples, sr, hint="") -> str:
        if self._spec.kind == "transcribe-cpp":
            self._ensure_rec()
            return self._rec.decode(samples, sr, hint)["text"]
        max_chunk_s = self._offline_max_chunk_s()
        chunks = _split_sherpa_offline_chunks(samples, sr, max_chunk_s)
        if not chunks:
            return ""
        if len(chunks) > 1:
            logger.info(
                "sherpa-onnx offline decode split %.1fs audio into %d chunks (max=%.0fs)",
                len(samples) / float(sr), len(chunks), max_chunk_s,
            )
        from services.inference_cancellation import raise_if_cancelled

        parts = []
        for chunk in chunks:
            raise_if_cancelled()
            s = self._rec.create_stream()
            s.accept_waveform(sr, chunk)
            self._rec.decode_stream(s)
            text = (s.result.text or "").strip()
            if text:
                parts.append(text)
        from services.dictation_cleanup import join_dictation_pieces

        return join_dictation_pieces(parts)

    def _decode_online_oneshot(self, samples, sr) -> str:
        """One-shot decode of a whole buffer through the streaming recognizer
        (for the non-streaming ``transcribe()`` / partial re-decode path)."""
        import numpy as np
        from services.sherpa_dictation import start_online_stream

        s = start_online_stream(self._rec, sr)
        s.accept_waveform(sr, samples)
        tail = np.zeros(int(0.5 * sr), dtype=np.float32)
        s.accept_waveform(sr, tail)
        s.input_finished()
        while self._rec.is_ready(s):
            self._rec.decode_stream(s)
        return (self._rec.get_result(s) or "").strip()

    def unload(self) -> None:
        self._rec = None
        import gc
        gc.collect()


# ── Registry ────────────────────────────────────────────────────────────────


# ── FunASR (SenseVoice — all-in-one multilingual, opt-in alternative, #182) ──

# SenseVoice emits rich tokens like `<|en|><|NEUTRAL|><|Speech|>` around the
# text; strip them when no postprocessor is applied.
_FUNASR_TAG_RE = re.compile(r"<\|[^|>]*\|>")


def _ms_to_s(value):
    """Milliseconds → seconds (FunASR reports ms). None on bad input."""
    try:
        return round(float(value) / 1000.0, 3)
    except (TypeError, ValueError):
        return None


def _clean_funasr_text(text):
    return _FUNASR_TAG_RE.sub("", str(text or "")).strip()


def _normalize_funasr(res) -> dict:
    """Normalise FunASR ``generate()`` output → VoiceStudio's
    ``{chunks, segments, language}`` shape (the same one the Whisper backends
    return, consumed by ``services.segmentation``). Defensive about FunASR's
    output variations: prefers VAD ``sentence_info`` (ms timestamps + optional
    ``spk`` speaker id) and falls back to a single utterance from ``text``.
    Pure — testable without funasr installed.
    """
    item = (res[0] if isinstance(res, (list, tuple)) and res else res) or {}
    if not isinstance(item, dict):
        item = {"text": str(item)}
    language = item.get("language") or item.get("lang") or None

    segments = []
    for s in item.get("sentence_info") or []:
        if not isinstance(s, dict):
            continue
        # FunASR 1.3.1 vad mode names the text field "sentence".
        txt = _clean_funasr_text(s.get("text") or s.get("sentence") or "")
        if not txt:
            continue
        seg = {"text": txt, "start": _ms_to_s(s.get("start", 0)) or 0.0, "end": _ms_to_s(s.get("end"))}
        spk = s.get("spk")
        if spk is not None:
            seg["speaker"] = f"Speaker {int(spk) + 1}" if isinstance(spk, (int, float)) else str(spk)
        segments.append(seg)

    if not segments:
        txt = _clean_funasr_text(item.get("text", ""))
        if txt:
            ts = item.get("timestamp") or []  # [[start_ms, end_ms], ...]
            start = _ms_to_s(ts[0][0]) if ts else 0.0
            end = _ms_to_s(ts[-1][1]) if ts else None
            segments.append({"text": txt, "start": start or 0.0, "end": end})

    chunks = [{"text": seg["text"], "timestamp": (seg["start"], seg.get("end"))} for seg in segments]
    return {"chunks": chunks, "segments": segments, "language": language}


class FunASRBackend(ASRBackend):
    """FunASR — SenseVoiceSmall + FSMN-VAD. All-in-one multilingual ASR:
    transcription + punctuation across 50+ languages, with optional speaker
    diarization via the cam++ model. Opt-in alternative to WhisperX (issue
    #182); WhisperX remains the cross-platform default.
    """
    id = "funasr"
    # Linux HIP Torch exposes AMD devices through torch.cuda; Windows ROCm
    # is not claimed without validation of the FunASR runtime.
    gpu_compat = ("cuda", "cpu") if os.name == "nt" else ("cuda", "rocm", "cpu")
    display_name = "FunASR (SenseVoice — 50+ languages, all-in-one)"

    def __init__(self):
        self._model_name = os.environ.get("ASR_MODEL_FUNASR", "iic/SenseVoiceSmall")
        self._vad_model = os.environ.get("ASR_FUNASR_VAD", "fsmn-vad")
        # cam++ speaker model → inline diarization (Phase 2). Set ASR_FUNASR_SPK=""
        # to disable and fall back to the dub pipeline's pyannote/heuristic path.
        self._spk_model = os.environ.get("ASR_FUNASR_SPK", "cam++")
        self._model = None

    @property
    def requires_full_audio_for_speaker_consistency(self) -> bool:
        # Speaker clusters from the cam++ model are per call, so whole-file input is needed.
        return bool(self._spk_model)

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            import_probe.ensure_importable("funasr")
            return True, "ready"
        except ImportError:
            return False, "funasr not installed. Install with: uv pip install funasr"
        except Exception as e:  # noqa: BLE001 - native load failure / probe crash
            return False, f"funasr failed to load ({type(e).__name__}): {e}"

    def _ensure_model(self):
        if self._model is not None:
            return
        from funasr import AutoModel
        kwargs = {"model": self._model_name, "vad_model": self._vad_model, "disable_update": True}
        if self._spk_model:
            kwargs["spk_model"] = self._spk_model
            # FunASR 1.3.1's default speaker mode wants a separate punctuation
            # model and fails with SenseVoice loaded alone; segment by VAD instead.
            kwargs["spk_mode"] = "vad_segment"
        logger.info("FunASR loading %s (vad=%s, spk=%s)", self._model_name, self._vad_model, self._spk_model or "off")
        self._model = AutoModel(**kwargs)

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True) -> dict:
        self._ensure_model()
        logger.info("FunASR transcribing %s", audio_path)
        gen_kwargs = {"input": audio_path, "cache": {}, "language": "auto", "use_itn": True}
        if self._spk_model:
            # VAD-segment speaker mode builds sentence info from timestamps.
            gen_kwargs["output_timestamp"] = True
        res = self._model.generate(**gen_kwargs)
        return _normalize_funasr(res)

    def unload(self) -> None:
        self._model = None
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


# ── OpenAI-compatible remote transcription (#877 — Qwen3-ASR / FunASR / any
#    compatible server, today, without waiting on transformers to catch up) ──
#
# transformers doesn't yet ship a stable Qwen3-ASR integration (issue #877),
# but a self-hosted Qwen3-ASR/FunASR/SenseVoice server exposing an
# OpenAI-compatible `POST /v1/audio/transcriptions` endpoint — or OpenAI's own
# Whisper API — is usable right now. This backend is a pure network client:
# no model runs locally, so it needs no install and claims no GPU.
#
# Settings mirror the LLM-providers convention exactly (services/
# llm_providers.py): base_url/model are plain settings_store text rows; the
# API key is Fernet-encrypted via settings_store.set_secret/get_secret — never
# a .env row, never echoed back to the client. Optional: some self-hosted
# servers (vLLM, LM Studio-style) don't check the key at all.

_ASR_OPENAI_COMPAT_BASE_URL_KEY = "asr.openai_compat.base_url"
_ASR_OPENAI_COMPAT_MODEL_KEY = "asr.openai_compat.model"
_ASR_OPENAI_COMPAT_SECRET_NAME = "asr_openai_compat_key"


def normalize_openai_compat_asr_base_url(value: str) -> str:
    """Normalize a safe ASR endpoint, allowing plain HTTP only on loopback."""
    base = (value or "").strip().rstrip("/")
    if not base:
        return ""
    try:
        parsed = urlsplit(base)
        _ = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid OpenAI-compatible ASR base URL") from exc
    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "OpenAI-compatible ASR base URL must be a credential-free HTTP(S) URL"
        )
    host = parsed.hostname.lower()
    loopback = host == "localhost"
    if not loopback:
        try:
            address = ipaddress.ip_address(host)
            address = getattr(address, "ipv4_mapped", None) or address
            loopback = address.is_loopback
        except ValueError:
            loopback = False
    if scheme == "http" and not loopback:
        raise ValueError("Non-loopback OpenAI-compatible ASR endpoints require HTTPS")
    return base


def resolve_openai_compat_asr_base_url() -> str:
    from services import settings_store
    return (
        os.environ.get("ASR_OPENAI_COMPAT_BASE_URL")
        or settings_store.get_text(_ASR_OPENAI_COMPAT_BASE_URL_KEY)
        or ""
    )


def resolve_openai_compat_asr_model() -> str:
    from services import settings_store
    return (
        os.environ.get("ASR_OPENAI_COMPAT_MODEL")
        or settings_store.get_text(_ASR_OPENAI_COMPAT_MODEL_KEY)
        or "whisper-1"
    )


def resolve_openai_compat_asr_api_key() -> Optional[str]:
    """Env → encrypted stored key → None. Unlike LLM providers, no 'local'
    sentinel: many self-hosted transcription servers accept an empty/omitted
    Authorization header outright, so the OpenAI SDK is constructed with
    ``api_key="not-needed"`` (a non-empty placeholder the SDK requires) when
    this returns None, rather than treating a keyless server as unconfigured.
    """
    from services import settings_store
    return os.environ.get("ASR_OPENAI_COMPAT_API_KEY") or settings_store.get_secret(
        _ASR_OPENAI_COMPAT_SECRET_NAME
    )


def openai_compat_asr_has_key() -> bool:
    """Whether a key is configured, without ever decrypting it — mirrors
    llm_providers.has_key()'s no-plaintext-round-trip contract."""
    from services import settings_store
    if os.environ.get("ASR_OPENAI_COMPAT_API_KEY"):
        return True
    return _ASR_OPENAI_COMPAT_SECRET_NAME in settings_store.list_secret_names()


def probe_openai_compat_server(
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    *,
    timeout_s: float = 8.0,
) -> dict:
    """Cheap reachability probe for the Settings "Test connection" button.

    ``GET {base_url}/models`` — no audio is uploaded, no transcription runs.
    The Settings route probes the PERSISTED config (the panel saves first,
    then tests — same stale-config contract as /llm-providers/{id}/test);
    the optional arguments override it for programmatic/test use: ``None``
    falls back to the persisted setting, and for ``api_key`` an explicit
    ``""`` probes without a key (many self-hosted servers need none). Never
    raises, never logs or echoes the key; ``detail`` is passed through
    core.scrub so a leaked token or home path can't reach the UI.

    Returns ``{ok, status, latency_ms, http_status, models_count,
    model_found, detail}`` where ``status`` is a machine code the frontend
    maps to a translated message:

      not_configured   no base URL anywhere
      invalid_url      malformed URL or non-loopback HTTP endpoint
      ok               2xx — ``model_found`` says whether the configured
                       model appears in the server's list (None = unknown)
      ok_no_models     404/405/501 — reachable, but no /models endpoint
                       (some minimal transcription servers); transcription
                       may still work
      auth_failed      401/403 — the server rejected the key
      http_error       any other status (see ``http_status``)
      timeout          no answer within ``timeout_s``
      unreachable      connection failed (wrong port, server down, DNS…)
    """
    from time import perf_counter

    from core.scrub import scrub_text

    configured_base = base_url if base_url is not None else resolve_openai_compat_asr_base_url()
    mdl = (model if model is not None else resolve_openai_compat_asr_model()).strip()
    if api_key is None:
        key = resolve_openai_compat_asr_api_key()
    else:
        key = api_key.strip() or None

    out: dict = {
        "ok": False,
        "status": "not_configured",
        "latency_ms": None,
        "http_status": None,
        "models_count": None,
        "model_found": None,
        "detail": None,
    }
    if not configured_base.strip():
        return out
    try:
        base = normalize_openai_compat_asr_base_url(configured_base)
    except ValueError:
        out["status"] = "invalid_url"
        return out

    import httpx

    from services.local_http import avoids_proxy

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    t0 = perf_counter()
    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout_s, connect=min(5.0, timeout_s)),
            follow_redirects=False,
            trust_env=not avoids_proxy(base),
        ) as client:
            resp = client.get(f"{base}/models", headers=headers)
    except httpx.TimeoutException as exc:
        out.update(
            status="timeout",
            latency_ms=round((perf_counter() - t0) * 1000.0, 1),
            detail=scrub_text(f"{type(exc).__name__}: {exc}"),
        )
        return out
    except Exception as exc:  # noqa: BLE001 — ConnectError, UnsupportedProtocol, SSL…
        out.update(
            status="unreachable",
            latency_ms=round((perf_counter() - t0) * 1000.0, 1),
            detail=scrub_text(f"{type(exc).__name__}: {exc}"),
        )
        return out

    out["latency_ms"] = round((perf_counter() - t0) * 1000.0, 1)
    out["http_status"] = resp.status_code

    if 200 <= resp.status_code < 300:
        out.update(ok=True, status="ok")
        try:
            data = resp.json()
            entries = data.get("data") if isinstance(data, dict) else data
            if isinstance(entries, list):
                ids = [e.get("id") for e in entries if isinstance(e, dict) and e.get("id")]
            else:
                ids = None
        except Exception:  # noqa: BLE001 — non-JSON 200 still proves reachability
            ids = None
        if ids is not None:
            out["models_count"] = len(ids)
            out["model_found"] = mdl in ids if mdl else None
        return out

    if resp.status_code in (401, 403):
        out["status"] = "auth_failed"
    elif resp.status_code in (404, 405, 501):
        # Reachable server without a /models endpoint — the transcription
        # route may still work, so this is a (qualified) success.
        out.update(ok=True, status="ok_no_models")
    else:
        out["status"] = "http_error"
        out["detail"] = scrub_text((resp.text or "")[:300]) or None
    return out


class OpenAICompatASRBackend(ASRBackend):
    """Remote transcription via any OpenAI-compatible server.

    Adapts whatever the server returns into this module's expected shape.
    Prefers `response_format="verbose_json"` for real per-segment timestamps
    (OpenAI's own API and most compatible servers support it); falls back to
    plain text with rough single-segment bounds — mirroring
    MoonshineASRBackend's degraded shape — for minimal servers that reject it.
    """
    id = "openai-compat-asr"
    display_name = "OpenAI-compatible (remote server)"
    gpu_compat = ("cpu",)  # network client only — no local compute

    def __init__(self):
        self._base_url = normalize_openai_compat_asr_base_url(
            resolve_openai_compat_asr_base_url()
        )
        self._model = resolve_openai_compat_asr_model()

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        base_url = resolve_openai_compat_asr_base_url()
        if not base_url:
            return False, "Configure a server endpoint in Settings → Models → ASR"
        try:
            normalize_openai_compat_asr_base_url(base_url)
        except ValueError as exc:
            return False, str(exc)
        try:
            import openai  # noqa: F401
        except ImportError:
            return False, "openai package not installed. Install with: uv pip install openai"
        return True, "ready"

    def _client(self):
        from openai import DefaultHttpxClient, OpenAI
        from services.local_http import avoids_proxy
        api_key = resolve_openai_compat_asr_api_key() or "not-needed"
        # max_retries=0: mirrors llm_skills.resolve_skill_client — a
        # rate-limited/slow server retrying inside the SDK would blow past
        # whatever bounded timeout the caller (dub transcribe, dictation)
        # expects from a single call.
        return OpenAI(
            base_url=self._base_url,
            api_key=api_key,
            max_retries=0,
            # Recordings for a server on this computer or LAN skip any proxy.
            http_client=DefaultHttpxClient(
                follow_redirects=False, trust_env=not avoids_proxy(self._base_url)),
        )

    def supports_translation(self) -> bool:
        # The remote server's own /audio/translations decides (and errors).
        return True

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, initial_prompt: str | None = None,
                   temperature: float | None = None,
                   task: str = "transcribe") -> dict:
        from services.asr_timing import remaining_s
        deadline = file_transcribe_deadline(audio_path)
        logger.info(
            "OpenAI-compat ASR transcribing %s (base_url=%s, model=%s)",
            audio_path, self._base_url, self._model,
        )
        client = self._client()
        extra: dict = {}
        if initial_prompt:
            extra["prompt"] = initial_prompt
        if temperature is not None:
            extra["temperature"] = temperature
        if task == "translate":
            endpoint = client.audio.translations
        else:
            endpoint = client.audio.transcriptions
            if language:
                extra["language"] = language
        try:
            with open(audio_path, "rb") as f:
                try:
                    resp = endpoint.create(
                        file=f, model=self._model, response_format="verbose_json",
                        timeout=remaining_s(deadline),
                        **extra,
                    )
                except Exception:
                    # Minimal/older compatible servers reject verbose_json
                    # outright — retry plain before treating it as a real
                    # failure. Re-open: the SDK may have partially consumed
                    # the file handle on the first attempt.
                    f.seek(0)
                    if remaining_s(deadline) <= 0:
                        raise ASRTimeoutError("Remote ASR transcription deadline expired") from None
                    resp = endpoint.create(
                        file=f, model=self._model, response_format="json",
                        timeout=remaining_s(deadline), **extra,
                    )
        except ASRTimeoutError:
            raise
        except Exception as exc:
            # Never leak a raw SDK/httpx exception object (auth headers,
            # connection internals) straight into a user-facing message —
            # same convention as generation.py's _safe_exc_text (#977 class).
            raise RuntimeError(
                f"OpenAI-compatible ASR server at {self._base_url!r} failed: "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        out = self._adapt_response(resp)
        if language and not getattr(resp, "language", None):
            out["language"] = language
        return out

    @staticmethod
    def _adapt_response(resp) -> dict:
        segments_out = []
        # verbose_json: resp.segments is a list of objects with start/end/text.
        raw_segments = getattr(resp, "segments", None)
        if raw_segments:
            for seg in raw_segments:
                seg_dict = seg if isinstance(seg, dict) else seg.model_dump()
                segments_out.append({
                    "text": (seg_dict.get("text") or "").strip(),
                    "start": seg_dict.get("start", 0.0),
                    "end": seg_dict.get("end", 0.0),
                    "words": [],  # word-level timing isn't part of this API
                })
        else:
            # Plain text response (json/text format) — single-segment shape,
            # matching MoonshineASRBackend's degraded fallback exactly.
            text = (getattr(resp, "text", None) or "").strip()
            if text:
                segments_out.append({"text": text, "start": 0.0, "end": None, "words": []})
        chunks = [
            {"text": seg["text"], "timestamp": (seg["start"], seg["end"])}
            for seg in segments_out
        ]
        language = getattr(resp, "language", None) or "en"
        return {"chunks": chunks, "segments": segments_out, "language": language}


def _isolated_faster_whisper():
    """Lazy import so the subprocess_asr → subprocess_backend chain isn't
    pulled in at registry definition time."""
    from services.subprocess_asr import IsolatedFasterWhisperBackend
    return IsolatedFasterWhisperBackend


def _whisper_cpp():
    """Lazy import so whisper_cpp isn't pulled in at registry definition time."""
    from engines.whisper_cpp import WhisperCppBackend
    return WhisperCppBackend


def _cohere_transcribe():
    """Lazy import so listing/selecting the engine doesn't pull the subprocess
    stack unless it's used."""
    from services.subprocess_asr import CohereTranscribeBackend
    return CohereTranscribeBackend


class _LazyASRRegistry(dict):
    """Registry with one lazily-resolved entry (Wave 4.2). Mirrors the TTS
    registry's lazy pattern so listing/selecting the crash-isolated ASR
    backend doesn't import the subprocess stack unless it's used."""

    _LAZY = {
        "cohere-transcribe": _cohere_transcribe,
        "faster-whisper-isolated": _isolated_faster_whisper,
        "whisper-cpp": _whisper_cpp,
    }

    def __contains__(self, key):
        return dict.__contains__(self, key) or key in self._LAZY

    def __getitem__(self, key):
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        if key in self._LAZY:
            cls = self._LAZY[key]()
            self[key] = cls
            return cls
        raise KeyError(key)

    def __iter__(self):
        seen = set()
        # Snapshot the live keys before yielding — see _LazyRegistry.__iter__ in
        # tts_backend.py. A concurrent lazy __getitem__ inserts into self, and
        # list_backends() runs in a FastAPI threadpool, so a *live* dict iterator
        # held open across the per-engine is_available() probes would raise
        # "dictionary changed size during iteration". list() consumes it
        # atomically under the GIL, closing the window.
        for k in list(dict.__iter__(self)):
            seen.add(k)
            yield k
        for k in self._LAZY:
            if k not in seen:
                yield k

    def items(self):
        for k in self:
            yield k, self[k]


_REGISTRY: dict[str, type[ASRBackend]] = _LazyASRRegistry({
    "whisperx":        WhisperXBackend,
    "faster-whisper":  FasterWhisperBackend,
    "mlx-whisper":     MLXWhisperBackend,
    "pytorch-whisper": PyTorchWhisperBackend,
    "nemo-parakeet":   NeMoASRBackend,
    "parakeet-mlx":    ParakeetMLXBackend,
    "moonshine":       MoonshineASRBackend,
    "funasr":          FunASRBackend,
    "sherpa-onnx-asr": SherpaDictationBackend,
    "openai-compat-asr": OpenAICompatASRBackend,
    # "cohere-transcribe": resolved lazily (own-venv subprocess sidecar).
    # "faster-whisper-isolated": resolved lazily (crash-isolated subprocess).
})


# Short install hints surfaced as tooltips on the Model Catalogue UI
# (parity with tts_backend._INSTALL_HINTS).
_INSTALL_HINTS: dict[str, str] = {
    "whisperx":        "pip install whisperx  (CTranslate2 + wav2vec2 alignment; CUDA or CPU)",
    "faster-whisper":  "pip install faster-whisper  (CTranslate2; cross-platform, CUDA or CPU)",
    "mlx-whisper":     "pip install mlx-whisper  (Apple Silicon only)",
    "pytorch-whisper": "Bundled with transformers — no extra install (CUDA/MPS/CPU)",
    "whisper-cpp":     "Place whisper-cli in backend/engines/whisper_cpp/bin/ (Vulkan/CUDA/CPU)",
    "nemo-parakeet":   (
        "No safe install path in this app yet — nemo_toolkit's ASR extras pin "
        "transformers>=4.57,<4.58, which conflicts with VoiceStudio's own "
        "transformers>=5.3 requirement and WILL break the backend "
        "(ImportError on startup) if installed into this shared venv. Do NOT "
        "install nemo_toolkit here. If you want to try Parakeet TDT, set it "
        "up in a separate/dedicated Python environment — not the one "
        "VoiceStudio manages; in-app isolation for this engine is tracked "
        "separately."
    ),
    "parakeet-mlx":    (
        "uv add parakeet-mlx  (Apple Silicon only — installed by default on "
        "mac-ARM source installs since 0.3.22. Parakeet TDT v3 on the GPU via "
        "MLX: 25 European languages, word timestamps, ~2 GB unified memory.)"
    ),
    "moonshine":       "Included with VoiceStudio; install a Moonshine model from the Model Catalogue (small, English, CPU).",
    "funasr":          "pip install funasr  (SenseVoiceSmall + FSMN-VAD; CUDA or CPU)",
    "sherpa-onnx-asr": "uv add sherpa-onnx  (ONNX live dictation; CPU, cross-platform)",
    "openai-compat-asr": (
        "No install needed — configure a server endpoint in "
        "Settings → Models → ASR. Points VoiceStudio at any OpenAI-compatible "
        "server (a self-hosted Qwen3-ASR/FunASR/SenseVoice server, OpenAI's "
        "own Whisper API, or similar) — a path to Qwen3-ASR today, without "
        "waiting on a direct transformers integration."
    ),
    "faster-whisper-isolated": (
        "No extra install (reuses faster-whisper). Escape hatch for hanging "
        "transcribes: runs ASR in a separate process that can be force-killed "
        "to reclaim a hung transcribe and its VRAM (#730). Slightly slower per "
        "call than in-process faster-whisper."
    ),
    "cohere-transcribe": (
        "Install from Model Catalogue → Engines (its own sidecar venv, "
        "transformers>=5.27) and the CohereLabs/cohere-transcribe-2.0-nano "
        "weights (Apache-2.0). Fast multilingual transcription on CUDA/MPS/CPU."
    ),
}

# Most-recent failure per backend, so a transient probe error survives between
# Settings refreshes (parity with tts_backend._LAST_ERRORS).
_LAST_ERRORS: dict[str, str] = {}

# Backends whose *deep* import chain proved broken at load time (#1185).
# ``is_available()`` is deliberately shallow — ``import whisperx`` succeeds
# even when a transitive dep of ``whisperx.load_model()`` is missing (the
# reported case: whisperx → pyannote.audio → pytorch_lightning →
# ``lightning_fabric``, which ships *inside* the pytorch_lightning wheel and
# only imports at load time). A module missing that deep is env rot — a
# partial/broken install (interrupted sync, antivirus quarantine): every
# uv.lock we ever shipped resolves it — so it can't be repaired from inside
# the process. Record it here so probes report the backend unavailable (with
# the repair hint) and selection falls through to the next engine instead of
# failing ASR wholesale. Per-process by design: repairing the env requires a
# reinstall / ``uv sync --reinstall`` and an app restart anyway.
_DEEP_IMPORT_BROKEN: dict[str, str] = {}
_RUNTIME_EVIDENCE: dict[str, dict] = {}
_RUNTIME_INSTANCES: weakref.WeakValueDictionary[str, "ASRBackend"] = weakref.WeakValueDictionary()


def _deep_import_reason(cls: type["ASRBackend"], exc: ImportError) -> str:
    """User-facing reason for a load-time import failure: names the missing
    module and the repair command (the ``install_hint`` contract of #1185)."""
    missing = getattr(exc, "name", None)
    what = (
        f"its Python dependency {missing!r} is missing"
        if missing else f"a Python dependency is broken ({exc})"
    )
    return (
        f"{cls.display_name} failed to load: {what}. The app environment "
        "looks partially installed — reinstall VoiceStudio (or run "
        "`uv sync --reinstall` on a source checkout; plain `uv sync` "
        "trusts the intact package metadata and skips the broken files) "
        "to repair it."
    )


def _sidecar_installable_ids() -> frozenset[str]:
    """Engine ids whose sidecar installer can provision them on THIS host.
    Same deferred, defensive shape as the TTS registry's helper (the
    EngineInstall button must never take the picker down)."""
    try:
        from services.sidecar_install import installable_engine_ids
        return installable_engine_ids()
    except Exception:  # pragma: no cover, defensive only
        return frozenset()


def list_backends() -> list[dict]:
    """Enumerate every ASR backend with the **same 11-key shape as TTS** so the
    Engine Compatibility Matrix renders all families uniformly.

    Per-entry: id, display_name, available, reason (scrubbed), install_hint,
    last_error, isolation_mode, gpu_compat, effective_device, routing_status,
    routing_reason, one_click_install. A backend whose ``is_available()``
    raises is reported ``available: false`` (never a 500), exactly like TTS.
    """
    from core.device_caps import detect_host_caps
    from core.scrub import scrub_text
    from services.engine_evidence import snapshot as execution_snapshot
    from services.engine_routing import runtime_compute_profile
    caps = detect_host_caps()
    installable = _sidecar_installable_ids()

    out: list[dict] = []
    for bid, cls in _REGISTRY.items():
        broken = _DEEP_IMPORT_BROKEN.get(bid)
        if broken is not None:
            # Loading this backend already proved a missing transitive module
            # (#1185) — the shallow probe below would wrongly report "ready",
            # so surface the recorded truth (which carries the repair hint).
            ok, msg = False, broken
        else:
            try:
                ok, msg = cls.is_available()
            except Exception:
                ok = False
                msg = "Availability probe failed; check the backend log."
                logger.warning("asr list_backends: availability probe failed for registered backend %s", bid)
        if ok:
            _LAST_ERRORS.pop(bid, None)
        else:
            _LAST_ERRORS[bid] = scrub_text(msg)
        implicit_isolation = bool(getattr(cls, "runtime_runs_out_of_process", lambda: False)())
        isolation = "subprocess" if getattr(cls, "_is_subprocess_isolated", False) or implicit_isolation else "in-process"
        routing = runtime_compute_profile(cls, caps)
        gpu_compat = routing["gpu_compat"]
        routing["routing_reason"] = scrub_text(routing["routing_reason"]) if routing["routing_reason"] else None
        # Cached load-time facts are valid only while their exact backend still
        # owns live model state. Recompute from that instance so unload/reaping
        # cannot leave ghost GPU/provider evidence in diagnostics.
        instance = (
            _ISOLATED_INSTANCES.get(bid)
            if isolation == "subprocess" and not implicit_isolation
            else _RUNTIME_INSTANCES.get(bid)
        )
        execution_evidence = execution_snapshot(
            engine_id=bid,
            engine_cls=cls,
            instance=instance,
            routing={**routing, "gpu_compat": gpu_compat},
            caps=caps,
        )
        if execution_evidence["evidence_state"] == "not_loaded":
            _RUNTIME_EVIDENCE.pop(bid, None)
        out.append({
            "id": bid,
            "display_name": cls.display_name,
            "available": ok,
            # ASR previously emitted `reason` UNMASKED — scrub it now (closes a
            # pre-existing token-leak gap, matching TTS's redaction guarantee).
            "reason": None if ok else scrub_text(msg),
            "install_hint": _INSTALL_HINTS.get(bid),
            "one_click_install": bid in installable,
            "last_error": _LAST_ERRORS.get(bid),
            "isolation_mode": isolation,
            "gpu_compat": list(gpu_compat),
            **routing,
            "execution_evidence": execution_evidence or execution_snapshot(
                engine_id=bid,
                engine_cls=cls,
                instance=None,
                routing={**routing, "gpu_compat": gpu_compat},
                caps=caps,
            ),
        })
    return out


def _probe_available(cls) -> bool:
    """``is_available()`` that never raises. A probe that explodes (e.g. a native
    lib that refuses to load — CTranslate2's exec-stack rejection, #692) means the
    engine is unusable on this host, so treat it as unavailable and fall through
    to the next candidate rather than crash engine selection."""
    from services.performance_readiness import inventory_active, asr_installed

    if inventory_active():
        return asr_installed(cls, _DEEP_IMPORT_BROKEN)
    if getattr(cls, "id", None) in _DEEP_IMPORT_BROKEN:
        # A previous load proved this backend's deep import chain is broken
        # (#1185) — the shallow probe would succeed, so consult the record
        # and let auto-detect fall through to the next engine.
        return False
    try:
        ok, _ = cls.is_available()
        return bool(ok)
    except Exception:  # noqa: BLE001
        logger.warning(
            "ASR auto-detect: %s.is_available() raised — treating as unavailable",
            cls.__name__, exc_info=True,
        )
        return False


def _mps_available() -> bool:
    try:
        import torch

        return bool(hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
    except Exception:  # noqa: BLE001 — no torch / no MPS
        return False


def _cuda_reported_available() -> bool:
    """``torch.cuda.is_available()`` verbatim — True on real CUDA *and* HIP."""
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001 — no torch
        return False


def _rocm_torch() -> bool:
    """True when torch is the ROCm (HIP) build.

    ROCm torch masquerades as CUDA: ``torch.cuda.is_available()`` answers True
    and tensors live on ``"cuda"`` devices, but the CUDA *runtime libraries*
    other packages ship are still NVIDIA-only. ``torch.version.hip`` is the
    one honest tell.
    """
    try:
        import torch

        return getattr(torch.version, "hip", None) is not None
    except Exception:  # noqa: BLE001 — no torch
        return False


def _gpu_probe_skipped() -> bool:
    """Whether this process runs on an explicit CPU choice (#4006).

    A "restart on CPU" recovery must not initialise the driver it is avoiding,
    so any gate that would call ``torch.cuda.is_available()`` asks this first.
    """
    from core.device_caps import gpu_probe_skipped

    return gpu_probe_skipped()


def _ctranslate2_cuda_ok() -> bool:
    """Whether CTranslate2 (whisperx / faster-whisper) may use ``"cuda"``.

    Stock NVIDIA CT2 must never receive a HIP GPU (#1529). Only the pinned,
    locally verified Windows HIP binary extends the existing CUDA behavior;
    Linux HIP keeps its prior CPU CT2/PyTorch-ASR behavior.

    Also honors the user compute-device override (Settings → Performance /
    ``OMNIVOICE_DEVICE``): a host pinned to cpu (or any non-cuda family)
    must not hand CTranslate2 a CUDA device — the probe applies the
    override, so gating on its family covers every CT2 loader at once.
    """
    try:
        from core.device_caps import detect_host_caps

        family = detect_host_caps().family
        if family == "rocm":
            from core.windows_rocm.ct2 import hip_ct2_available

            return hip_ct2_available()
        if family != "cuda":
            return False
    except Exception:  # noqa: BLE001 — fail SAFE, not fast
        # Without a working probe we can't know whether an override or a
        # ROCm build is in play — guessing "cuda" from torch here is exactly
        # the #1529 crash. CPU always works.
        logger.warning("device probe failed — CTranslate2 taking the CPU path", exc_info=True)
        return False
    # Availability checks are not a load-time guarantee: an already selected
    # or directly constructed adapter can bypass them. Missing cuDNN aborts
    # inside native CUDA code, so choose the supported CPU path before loading.
    return (
        _cuda_reported_available()
        and not _rocm_torch()
        and _ctranslate2_cudnn_ok()[0]
    )


def _auto_detect() -> str:
    """Pick the best available ASR engine **for this hardware**.

    The order used to be whisperx-first, unconditionally — and that quietly cost
    Apple Silicon users a 4.4x slowdown on every dub (#1127). WhisperX and
    faster-whisper are CTranslate2, which has **no Metal backend**: on a Mac they
    transcribe on the *CPU*, no matter what GPU is sitting there. Measured on an
    M2, one 30 s dub chunk, whisper-large-v3: **90.4 s on WhisperX (CPU) vs 20.5 s
    on MLX (GPU)** — 3x slower than realtime, which is how a 16-minute video turned
    into a ~48-minute transcribe and looked like a hang.

    So the pick is device-aware:

      1. mlx-whisper    — **Apple Silicon only.** Runs the *same* whisper-large-v3
                          on the GPU, and we layer WhisperX's wav2vec2 forced
                          alignment on top (see MLXWhisperBackend.transcribe), so
                          word timing — and therefore lip-sync — is unchanged.
                          Same model, same alignment, ~4x the speed.
      2. whisperx       — everywhere else: faster-whisper + wav2vec2 forced
                          alignment (±10-30 ms word timing). On CUDA it uses the
                          GPU, so it remains the right default there.
      3. faster-whisper — transcription only (no forced alignment); safe fallback
                          when whisperx isn't installed.
      4. pytorch-whisper — last resort; requires the TTS model to be loaded so it
                          can reuse `_asr_pipe`.

    Auto-detect only. An explicit ``OMNIVOICE_ASR_BACKEND`` or the ``asr_backend``
    pref still wins, so anyone who pinned an engine keeps it.
    """
    if _mps_available() and _probe_available(MLXWhisperBackend):
        return "mlx-whisper"
    from core.windows_rocm.ct2 import windows_hip_installed

    if windows_hip_installed() and _ctranslate2_cuda_ok() and _probe_available(FasterWhisperBackend):
        return "faster-whisper"
    # Generic/Linux HIP still cannot use stock NVIDIA CT2 (#1529).
    # pytorch-whisper is a pure transformers pipeline riding torch itself,
    # so it genuinely uses the HIP GPU there.
    if _rocm_torch() and _cuda_reported_available() and _probe_available(PyTorchWhisperBackend):
        return "pytorch-whisper"
    if _probe_available(WhisperXBackend):
        return "whisperx"
    if _probe_available(FasterWhisperBackend):
        return "faster-whisper"
    return "pytorch-whisper"


def active_backend_id() -> str:
    explicit = os.environ.get("OMNIVOICE_ASR_BACKEND")
    if explicit:
        # #1582's public spelling predates the registry name. Keep it as a
        # compatibility alias for the PyTorch-native Whisper implementation
        # that can use ROCm/HIP; every ASR consumer resolves through here.
        return "pytorch-whisper" if explicit == "omnivoice" else explicit
    from core import prefs
    picked = prefs.get("asr_backend")
    if picked:
        return picked
    stand_in = _installed_whisper_stand_in()
    return stand_in[0] if stand_in else _auto_detect()


# ── Installed stand-in for a missing default model ──────────────────────────
# Auto-detect picks an engine for the hardware; its default model may not be the
# Whisper model this user downloaded. Transcribing with the installed one beats
# answering "no speech-to-text model is installed".
#
# Multilingual Whisper only, strongest first. A model limited to some languages
# (distil-large-v3, Parakeet, Moonshine) would return wrong text for the others
# without any error, so those run only when the user picks them.
_STAND_IN_MLX = (
    "mlx-community/whisper-large-v3-mlx",
    "mlx-community/whisper-large-v3-turbo",
)
_STAND_IN_CT2 = (
    "Systran/faster-whisper-large-v3",
    "deepdml/faster-whisper-large-v3-turbo-ct2",
    "Systran/faster-whisper-medium",
    "Systran/faster-whisper-small",
    "Systran/faster-whisper-base",
)
_STAND_IN_MLX_SMALL = ("mlx-community/whisper-tiny-mlx",)


def _whisper_on_disk(repo: str | None) -> bool:
    """A complete local copy, found without scanning the whole model cache."""
    from services import model_catalogue as models

    entry = models.catalogue_entry(repo) if repo else None
    return entry is not None and any(
        models.snapshot_is_complete(entry, path) for path in models._snapshot_dirs(repo))


def _pick_installed_whisper(engine: str) -> tuple[str, str] | None:
    """``(engine, repo)`` of the strongest installed Whisper model this host can
    run in place of ``engine``'s own, or None."""
    ct2_engine = None
    if engine in ("whisperx", "faster-whisper"):
        ct2_engine = engine
    elif not os.environ.get("ASR_MODEL_WHISPERX") and _probe_available(WhisperXBackend):
        ct2_engine = "whisperx"
    elif _probe_available(FasterWhisperBackend):
        ct2_engine = "faster-whisper"
    candidates: list[tuple[str, str]] = []
    if engine == "mlx-whisper":
        candidates += [(engine, repo) for repo in _STAND_IN_MLX]
    if ct2_engine:
        candidates += [(ct2_engine, repo) for repo in _STAND_IN_CT2]
    if engine == "mlx-whisper":
        candidates += [(engine, repo) for repo in _STAND_IN_MLX_SMALL]
    for chosen, repo in candidates:
        # Never stand in with a model whose licence is not accepted (#2689).
        if _whisper_on_disk(repo) and _licence_accepted(repo):
            return chosen, repo
    return None


def _installed_whisper_stand_in() -> tuple[str, str] | None:
    """What to run when auto-detect's engine has no model on disk but another
    Whisper model is installed. None keeps the normal selection: always when the
    user chose the engine or its model, or when the default model is there."""
    try:
        if _asr_backend_pinned():
            return None
        engine = _auto_detect()
        if engine == "mlx-whisper":
            chosen, default = os.environ.get("ASR_MODEL"), _MLX_MODEL_DEFAULT
        elif engine == "whisperx":
            chosen, default = os.environ.get("ASR_MODEL_WHISPERX"), _FASTER_WHISPER_DEFAULT
        elif engine == "faster-whisper":
            from core import prefs

            chosen = prefs.resolve("asr_model_faster", env="ASR_MODEL_FASTER", default=None)
            default = _FASTER_WHISPER_DEFAULT
        else:
            return None
        if chosen or _whisper_on_disk(default):
            return None
        stand_in = _pick_installed_whisper(engine)
    except Exception:  # noqa: BLE001 — a failed lookup keeps the normal selection
        logger.warning("Looking for an installed speech-to-text model failed", exc_info=True)
        return None
    if stand_in is not None:
        _log_stand_in(engine, *stand_in)
    return stand_in


@functools.lru_cache(maxsize=None)
def _log_stand_in(engine: str, chosen: str, repo: str) -> None:
    """Once per combination: selection runs on every request."""
    logger.info("Speech to text: the default model of %s is not installed; using %s with %s",
                engine, chosen, repo)


def _load_model_id(engine: str) -> str:
    """The Whisper model ``engine`` loads: the configured one, or the installed
    stand-in when :func:`active_backend_id` is running on one."""
    stand_in = _installed_whisper_stand_in()
    if stand_in is not None and stand_in[0] == engine:
        return stand_in[1]
    if engine == "whisperx":
        return os.environ.get("ASR_MODEL_WHISPERX", "large-v3")
    if engine == "mlx-whisper":
        return mlx_whisper_model_id()
    return faster_whisper_model_id()


def _whisper_models_key() -> str:
    """The configured faster-whisper model, whether the user chose it (a chosen
    one is never replaced), and the Whisper models that could stand in for it:
    installed, with their licence accepted."""
    from core import prefs

    chosen = prefs.resolve("asr_model_faster", env="ASR_MODEL_FASTER", default=None)
    try:
        usable = [repo for repo in _STAND_IN_MLX + _STAND_IN_CT2 + _STAND_IN_MLX_SMALL
                  if _whisper_on_disk(repo) and _licence_accepted(repo)]
    except Exception:  # noqa: BLE001 — same as a failed lookup in the pick
        usable = []
    return ",".join([faster_whisper_model_id(), "chosen" if chosen else "auto", *usable])


def _capture_whisper_pick(engine: str) -> tuple[str, str]:
    """``(engine, model)`` for dictation's Whisper step on ``engine``: its own
    model, or an installed one when that is missing and was not chosen."""
    own = _MLX_MODEL_TURBO if engine == "mlx-whisper" else faster_whisper_model_id()
    try:
        from core import prefs

        chosen = engine == "faster-whisper" and prefs.resolve(
            "asr_model_faster", env="ASR_MODEL_FASTER", default=None)
        if not chosen and not _whisper_on_disk(own):
            stand_in = _pick_installed_whisper(engine)
            if stand_in is not None:
                # Dictation needs no word alignment, so skip WhisperX's extra pass.
                found = "faster-whisper" if stand_in[0] == "whisperx" else stand_in[0]
                if found == engine or FasterWhisperBackend.is_available()[0]:
                    return found, stand_in[1]
    except Exception:  # noqa: BLE001 — a failed lookup keeps the normal selection
        logger.warning("Looking for an installed dictation model failed", exc_info=True)
    return engine, own


# Subprocess-isolated backends must be process-wide singletons: their
# ``__init__`` registers an atexit shutdown hook and the instance owns the
# sidecar child process, so a fresh instance per request would leak handler
# entries and respawn the sidecar (reloading its model) on every transcribe.
# Same rationale as api.routers.engines._ENGINE_INSTANCES.
_ISOLATED_INSTANCES: dict[str, "ASRBackend"] = {}


# ── Speech-to-text switch (#4959) ───────────────────────────────────────────
#: Machine-readable error id for "the user turned it off". Deliberately not
#: ``asr_model_missing``: a client must offer to turn it on, not a download.
ASR_DISABLED = "asr_disabled"


def asr_disabled_payload() -> dict | None:
    """The typed refusal while speech to text is off, else None."""
    if asr_enabled():
        return None
    payload = {
        "error": ASR_DISABLED,
        "missing_repo_id": None,
        "reason": "disabled",
        "recommended": None,
    }
    # Clients that do not know this id show the message, so it is always there.
    return {**payload, "message": asr_model_missing_detail(payload)}


def _ensure_asr_enabled() -> None:
    """Every loader calls this, so no path can load a recognizer while off."""
    disabled = asr_disabled_payload()
    if disabled is not None:
        raise ASRModelMissingError(disabled)


def set_asr_enabled(enabled: bool) -> None:
    """Persist the switch. Off also frees loaded recognizers; their files, and
    the selected engine and model, stay as they are."""
    from core import prefs

    prefs.set_(ASR_ENABLED_PREF, bool(enabled))
    if not enabled:
        _release_all_asr()


def _release_all_asr() -> None:
    """Free every resident recognizer. One in use finishes first. Never raises."""
    release_transcription_backend()
    release_idle_capture_backend(0.0)
    for backend in list(_ISOLATED_INSTANCES.values()):
        try:
            _unload_when_idle(backend)
        except Exception:  # noqa: BLE001 — the switch is saved either way
            logger.warning("could not unload an isolated recognizer", exc_info=True)
    # OMNIVOICE_PRELOAD_TTS_ASR keeps a recognizer attached to the TTS model, in
    # this process or in its helper process.
    model = getattr(sys.modules.get("services.model_manager"), "model", None)
    if getattr(model, "_asr_pipe", None) is not None:
        # Waits for a clone that is transcribing its reference right now.
        threading.Thread(
            target=model.release_reference_asr, name="asr-switch-release", daemon=True,
        ).start()
    if tts_asr_preload_requested():
        from services.subprocess_backend import unload_sidecar

        try:
            unload_sidecar("omnivoice-subprocess")  # skipped while it is working
        except Exception:  # noqa: BLE001 — the helper refuses to use it anyway
            logger.warning("could not unload the OmniVoice helper", exc_info=True)


def get_active_asr_backend(*, asr_pipe=None) -> ASRBackend:
    _ensure_asr_enabled()
    # Engine and model come from one lookup: a model installed or removed in
    # between must not pair this engine with a model nobody checked.
    stand_in = _installed_whisper_stand_in()
    bid, model = stand_in if stand_in else (active_backend_id(), None)
    if bid == "pytorch-whisper":
        return PyTorchWhisperBackend(asr_pipe=asr_pipe)
    if bid == "mlx-whisper":
        return MLXWhisperBackend(model_name=model)
    if bid == "faster-whisper":
        return FasterWhisperBackend(model_name=model)
    if bid == "whisperx":
        return WhisperXBackend(model_name=model)
    if bid not in _REGISTRY:
        raise ValueError(f"Unknown ASR backend: {bid!r}. Known: {list(_REGISTRY)}")
    cls = _REGISTRY[bid]
    if getattr(cls, "_is_subprocess_isolated", False):
        inst = _ISOLATED_INSTANCES.get(bid)
        if inst is None:
            inst = cls()
            _ISOLATED_INSTANCES[bid] = inst
        return inst
    return cls()


def _asr_backend_pinned() -> bool:
    """True when the user explicitly pinned an ASR engine (env var or pref) —
    a pinned engine is honored, never silently swapped (see _auto_detect)."""
    if os.environ.get("OMNIVOICE_ASR_BACKEND"):
        return True
    from core import prefs
    return bool(prefs.get("asr_backend"))


class ASRModelMissingError(RuntimeError):
    """A fallback ASR selection has no installed weights (see
    :func:`load_active_asr_backend`). Carries the typed ``asr_model_missing``
    ``payload`` so consumers render the same one-click download CTA as the
    initial preflight instead of a generic load failure — and, critically, so
    ``ensure_loaded()`` is never reached for that candidate (loading would
    silently auto-download multi-GB weights, violating the local-first
    no-download-without-consent guarantee)."""

    diagnostic_expected = True

    def __init__(self, payload: dict):
        self.payload = payload
        super().__init__(asr_model_missing_detail(payload))


# ── Model licence acceptance (#2689) ───────────────────────────────────────
# A model whose declared licence is not in the commercial category must be
# accepted before use (services.model_acceptance). Every ASR / dictation
# choke point resolves the concrete repo the backend instance will load and
# checks it per use, so a revoked acceptance also applies to cached backends.
# A sibling model of the same engine never decides the outcome.

_MOONSHINE_REPOS = {
    "moonshine/base": "UsefulSensors/moonshine-base",
    "moonshine/tiny": "UsefulSensors/moonshine-tiny",
}
_HF_CACHE_DIR = re.compile(r"models--([^/\\]+?)--([^/\\]+)")


_DRIVE_PATH = re.compile(r"[A-Za-z]:")


def _licence_repo(name: str | None, *, faster_whisper: bool = False) -> str | None:
    """HF repo id for a backend model name, alias, or installed snapshot path.

    A local directory outside the HF cache has no registry identity (it is a
    user-provided asset) and yields None. Local paths are recognised by syntax
    (absolute, a leading separator, ``./``, ``../``, ``~``, drive letters),
    never by probing the filesystem with a user-provided name.
    """
    name = str(name or "").strip()
    if not name:
        return None
    cached = _HF_CACHE_DIR.search(name)
    if cached:
        return f"{cached.group(1)}/{cached.group(2)}"
    if os.path.isabs(name) or name.startswith(("/", ".", "~")) or "\\" in name or _DRIVE_PATH.match(name):
        return None
    if name.lower() in _MOONSHINE_REPOS:
        return _MOONSHINE_REPOS[name.lower()]
    if faster_whisper:
        return _fw_repo(name)
    return name if "/" in name else None


def backend_model_repos(backend: ASRBackend) -> list[str]:
    """The concrete model repos ``backend`` loads (empty for remote engines)."""
    if isinstance(backend, SherpaDictationBackend):
        return [backend.spec.repo_id]
    if isinstance(backend, PyTorchWhisperBackend):
        # The checkpoint the instance will actually load, not the default: the
        # capture picker can pass an explicit override.
        repo = _licence_repo(backend._resolved_model_name())
    else:
        name = getattr(backend, "_model_name", None)
        if isinstance(name, str):
            repo = _licence_repo(
                name,
                faster_whisper=isinstance(backend, (FasterWhisperBackend, WhisperXBackend)),
            )
        else:
            # Sidecar-isolated backends resolve their model in the child; the
            # preflight helper mirrors that resolution exactly.
            bid = getattr(backend, "id", None)
            repo = _offline_asr_repo(bid) if bid else None
    return [repo] if repo else []


def ensure_backend_licence(backend: ASRBackend) -> None:
    """Raise ``ModelLicenceNotAccepted`` before an unaccepted model is used."""
    from services.model_acceptance import ensure_accepted

    ensure_accepted(backend_model_repos(backend))


def _licence_accepted(repo_id: str | None) -> bool:
    """True when ``repo_id`` may be used now (accepted, or not gated)."""
    from services.model_acceptance import ModelLicenceNotAccepted, ensure_accepted

    try:
        ensure_accepted([repo_id] if repo_id else [])
    except ModelLicenceNotAccepted:
        return False
    return True


def load_active_asr_backend(
    *, asr_pipe=None, require_installed: bool = False, defer_pytorch: bool = False,
    warm: bool = False,
) -> ASRBackend:
    """:func:`get_active_asr_backend` + eager ``ensure_loaded()``, degrading
    past backends whose deep import chain is broken (#1185).

    ``warm=True`` reuses one loaded instance across requests (see
    :func:`_load_warm_transcription_backend`); dub and batch keep private
    instances because they release ASR before TTS loads.

    ``is_available()`` is a shallow probe (``import whisperx`` succeeds even
    with broken transitive deps, because pyannote/pytorch_lightning only
    import inside ``load_model``), so auto-detect can pick a backend that then
    dies at load with ``No module named 'lightning_fabric'`` — which used to
    fail ASR init wholesale even though the next engine in line works fine.
    Instead: record the backend as broken (Model Catalogue shows why),
    re-select, and load the next candidate — mirroring how
    :func:`_probe_available` already swallows broken natives at probe time.

    An *explicitly pinned* backend (``OMNIVOICE_ASR_BACKEND`` / the
    ``asr_backend`` pref) is never silently swapped: the enriched error —
    naming the missing module and the repair command — is raised instead.

    Callers run the no-download :func:`asr_model_missing_error` preflight for
    the *initial* selection only, so every re-selected fallback gets the same
    preflight here, BEFORE its ``ensure_loaded()`` — otherwise a broken
    primary would let the fallback silently auto-download multi-GB weights.
    A fallback without installed weights raises :class:`ASRModelMissingError`
    (typed payload → the caller's download CTA).
    Reference transcription uses ``defer_pytorch`` to leave that pipeline to
    the TTS model's installed-only fallback, without eagerly loading a second
    copy that the reference caller would immediately discard.
    """
    if warm and asr_pipe is None and not defer_pytorch:
        return _load_warm_transcription_backend(require_installed=require_installed)
    from core.scrub import scrub_text
    tried: set[str] = set()
    while True:
        backend = get_active_asr_backend(asr_pipe=asr_pipe)
        # Licence first, per use: a refused model surfaces its own typed error
        # and is never swapped for a different model (#2689).
        ensure_backend_licence(backend)
        if defer_pytorch and isinstance(backend, PyTorchWhisperBackend):
            return backend
        bid = getattr(backend, "id", "?")
        if tried or require_installed:
            # Preflight the SPECIFIC candidate about to load — not the global
            # selection, which can disagree when an asr_pipe steers
            # get_active_asr_backend (Greptile review, #1198).
            missing = asr_model_missing_error(backend_id=bid, require_installed=require_installed)
            if missing is not None:
                raise ASRModelMissingError(missing)
        try:
            if require_installed and bid in _OPTIONAL_LOCAL_ASR:
                # Bind the verified files to the actual instance before loading it.
                if not _bind_installed_asr(backend):
                    raise ASRModelMissingError(_manual_asr_missing(bid))
            backend.ensure_loaded()
            from core.device_caps import detect_host_caps
            from services.engine_evidence import snapshot as execution_snapshot
            from services.engine_routing import runtime_compute_profile

            cls = type(backend)
            caps = detect_host_caps()
            routing = runtime_compute_profile(cls, caps)
            routing["routing_reason"] = scrub_text(routing["routing_reason"]) if routing["routing_reason"] else None
            _RUNTIME_EVIDENCE[bid] = execution_snapshot(
                engine_id=bid,
                engine_cls=cls,
                instance=backend,
                routing=routing,
                caps=caps,
            )
            _RUNTIME_INSTANCES[bid] = backend
            return backend
        except ImportError as e:
            # ModuleNotFoundError and its ImportError parent ("cannot import
            # name X" version skew) are the same env-rot class: the backend
            # cannot work in this process, but siblings with independent
            # import chains can. Record it either way so Model Catalogue
            # reports the truth (unavailable + why + how to repair).
            from core.windows_rocm.pipelines import PipelineCompatibilityError

            reason = str(e) if isinstance(e, PipelineCompatibilityError) else _deep_import_reason(type(backend), e)
            if not isinstance(e, PipelineCompatibilityError):
                _DEEP_IMPORT_BROKEN[bid] = scrub_text(reason)
            _LAST_ERRORS[bid] = scrub_text(reason)
            if _asr_backend_pinned() or bid in tried:
                # Pinned engine (never silently swapped), or auto-detect has
                # no fresh candidate left (its last resort repeats) —
                # surface the actionable cause instead of looping.
                raise RuntimeError(reason) from e
            tried.add(bid)
            logger.warning(
                "ASR backend %r failed to load with a broken import chain "
                "(%s) — marking it unavailable and falling through to the "
                "next engine (#1185)", bid, e,
            )


# ── Warm transcription backend ──────────────────────────────────────────────
# `get_active_asr_backend()` builds a fresh instance per call for the whisper
# family, so every accurate / reference / OpenAI-route / voice-convert
# transcription reloaded the weights (seconds of load for a second of
# decoding). Those request paths opt in with ``warm=True`` and share one loaded
# instance per (engine, model). It is released like the warm dictation ASR: by
# the idle worker, before TTS loads or generates, and by the Unload control.
# Releasing drops this reference, so a request still holding the instance
# finishes normally and the weights are freed once it lets go. State the
# engine keeps outside the instance is released too (#4573): see
# _release_shared_transcription_state.
_transcribe_backend: ASRBackend | None = None
_transcribe_backend_key: tuple | None = None
_transcribe_last_used: float = 0.0
_transcribe_backend_lock = threading.Lock()


def _backend_identity(backend: ASRBackend) -> tuple:
    """What a warm instance was loaded for: a Settings change of engine or
    model makes the next request load the new selection."""
    name = getattr(backend, "_model_name", None)
    if callable(name):
        try:
            name = name()
        except Exception:  # noqa: BLE001 — identity only, never fatal
            name = None
    spec_id = getattr(getattr(backend, "spec", None), "id", None)
    return (type(backend), getattr(backend, "id", None), str(name or ""), str(spec_id or ""))


def _load_warm_transcription_backend(*, require_installed: bool) -> ASRBackend:
    global _transcribe_backend, _transcribe_backend_key, _transcribe_last_used
    selected = get_active_asr_backend()
    key = _backend_identity(selected)
    with _transcribe_backend_lock:
        cached = _transcribe_backend if _transcribe_backend_key == key else None
    if (cached is not None and require_installed and selected.id in _OPTIONAL_LOCAL_ASR
            and not getattr(cached, "_installed_only", False)):
        cached = None
    if cached is not None and require_installed:
        # Also when it is already loaded: an online recognizer can be, and the
        # caller asked for an installed one.
        missing = asr_model_missing_error(backend_id=selected.id, require_installed=True)
        if missing is not None:
            raise ASRModelMissingError(missing)
        if _local_only.get() and not getattr(cached, "_local_only_load", False):
            cached = None
    if cached is not None:
        ensure_backend_licence(cached)  # per use: a revoked acceptance applies now
        with _transcribe_backend_lock:
            _transcribe_last_used = time.monotonic()
        return cached
    backend = load_active_asr_backend(require_installed=require_installed)
    if require_installed and _local_only.get():
        backend._local_only_load = True
    with _transcribe_backend_lock:
        # Kept even when turned off while it loaded: MLX and CTranslate2 weights
        # outlive the instance, so something has to own it to unload it. The next
        # idle sweep then does, without waiting for the idle timeout.
        _transcribe_backend = backend
        _transcribe_backend_key = _backend_identity(backend)
        _transcribe_last_used = time.monotonic() if asr_enabled() else float("-inf")
    return backend


def warm_transcription_backend() -> ASRBackend | None:
    """The warm transcription instance, if one is loaded (listing only)."""
    return _transcribe_backend


def release_transcription_backend(
    idle_s: float = 0.0, *, now: float | None = None, keep: object | None = None,
) -> bool:
    """Drop the warm transcription instance once unused for ``idle_s`` seconds.
    Returns True when one was released. Never raises."""
    global _transcribe_backend, _transcribe_backend_key
    now = time.monotonic() if now is None else now
    keeping = False
    with _transcribe_backend_lock:
        if _transcribe_backend is None or now - _transcribe_last_used < idle_s:
            return False
        # On Windows ROCm the worker requests eviction on behalf of its cached owner.
        keeping = keep is not None and (
            _transcribe_backend is keep or getattr(_transcribe_backend, "_rocm_asr_proxy", None) is keep
        )
        if not keeping:
            backend = _transcribe_backend
            _transcribe_backend, _transcribe_backend_key = None, None
    if keeping:
        # The caller is making room for itself: keep it, but the shared
        # aligners belong to no instance and still free their memory.
        try:
            release_align_models()
        except Exception:  # noqa: BLE001 — a failed release must not fail the caller
            logger.warning("releasing aligners failed", exc_info=True)
        return False
    logger.info("Releasing the warm transcription ASR (%s).", type(backend).__name__)
    _release_shared_transcription_state(backend)
    return True


def _unload_when_idle(backend) -> None:
    """Deferred unload for any backend; one without the lease unloads now."""
    (getattr(backend, "unload_when_idle", None) or backend.unload)()


def _release_shared_transcription_state(released: ASRBackend) -> None:
    """Free what dropping a warm instance cannot reach (#4573).

    mlx-whisper keeps its weights in a library-level singleton and MLX keeps a
    buffer cache, and the wav2vec2 aligners live in a module-level cache shared
    by every engine. None of them belongs to the instance, so dropping it left
    gigabytes of GPU memory resident while the loaded-model list showed
    nothing. Each of these is safe while a request is still running: it holds
    its own model reference and the next request reloads lazily. The MLX
    singleton stays while the dictation ASR is MLX Whisper, which shares it.
    Never raises.
    """
    try:
        release_align_models()
        if isinstance(released, MLXWhisperBackend):
            with _capture_backend_lock:
                capture = _capture_backend
            if not isinstance(capture, MLXWhisperBackend):
                _unload_when_idle(released)
        else:
            # CTranslate2 (WhisperX / faster-whisper) keeps its weights outside
            # torch's allocator and only returns them when the model object is
            # freed. Merely dropping the instance left them resident (#4672).
            _unload_when_idle(released)
    except Exception:  # noqa: BLE001 — a failed release must not fail the caller
        logger.warning("releasing transcription state failed", exc_info=True)


# ── Reference-transcript cache (#1032) ──────────────────────────────────────
# `get_active_asr_backend()` returns a FRESH backend instance per call for the
# whisper family, so every `transcribe_reference` used to reload whisper
# weights from scratch — a multi-second (CPU: tens of seconds) hit on EVERY
# /generate whose reference clip has no stored transcript (#308 introduced the
# call; profiles saved without a transcript hit it per request). The reference
# audio is identical across those requests, so cache the *transcript* keyed by
# the file's content hash: no model or VRAM is held, repeated generates with
# the same clip skip ASR entirely. Bounded LRU; failures (None) are never
# cached so a transient ASR problem still retries next request.
_REF_TRANSCRIPT_CACHE_MAX = 64
_ref_transcript_cache: "OrderedDict[str, str]" = OrderedDict()
_ref_transcript_lock = threading.Lock()


def _ref_audio_fingerprint(audio_path: str) -> str | None:
    """sha256 of the clip's bytes, or None when unreadable (→ no caching).

    Content-keyed (not path-keyed) because ad-hoc clone uploads land in a new
    NamedTemporaryFile per request — the path changes, the bytes don't.
    Reference clips are seconds long, so hashing is negligible next to ASR."""
    import hashlib
    try:
        h = hashlib.sha256()
        with open(audio_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _installed_reference_fallbacks(
    selected: list[ASRBackend],
) -> list[ASRBackend]:
    """Return the strongest compatible local fallbacks without changing prefs."""
    fallbacks: list[ASRBackend] = []
    if not asr_enabled():
        return fallbacks
    selected_repos = {
        _fw_repo(str(getattr(item, "_model_name", "")))
        for item in selected
        if isinstance(item, FasterWhisperBackend)
    }
    try:
        from api.routers.setup.models import (
            KNOWN_MODELS,
            _model_supported,
            _snapshot_dirs,
            snapshot_is_complete,
        )

        available, _reason = FasterWhisperBackend.is_available()
        if available:
            compatible = sorted(
                (
                    model
                    for model in KNOWN_MODELS
                    if str(model.get("role", "")).lower() == "asr"
                    and not model.get("dictation_id")
                    and (
                        str(model.get("repo_id", "")).startswith("Systran/faster-")
                        or model.get("repo_id")
                        == "deepdml/faster-whisper-large-v3-turbo-ct2"
                    )
                    and _model_supported(model)
                    and model.get("repo_id") not in selected_repos
                    # Never fall back onto an unaccepted gated model (#2689).
                    and _licence_accepted(str(model.get("repo_id")))
                ),
                key=lambda model: float(model.get("size_gb") or 0),
                reverse=True,
            )
            for model in compatible:
                snapshots = [
                    path
                    for path in _snapshot_dirs(str(model["repo_id"]))
                    if snapshot_is_complete(model, path)
                ]
                if not snapshots:
                    continue
                # A concrete complete snapshot cannot trigger a Hub download.
                snapshot = max(snapshots, key=lambda path: os.path.getmtime(path))
                backend = FasterWhisperBackend(model_name=snapshot)
                setattr(backend, "_reference_ephemeral", True)
                fallbacks.append(backend)
                break
    except Exception as exc:  # noqa: BLE001 - optional local fallback
        logger.warning("reference ASR cache fallback unavailable (%s)", exc)

    try:
        from services import sherpa_dictation

        selected_sherpa = {
            item.spec.id
            for item in selected
            if isinstance(item, SherpaDictationBackend)
        }
        installed = sorted(
            (
                spec
                for spec in sherpa_dictation.list_specs()
                if spec.id not in selected_sherpa
                and sherpa_dictation.is_installed(spec)
                and _licence_accepted(spec.repo_id)
            ),
            key=lambda spec: float(spec.size_gb or 0),
            reverse=True,
        )
        if installed:
            fallbacks.append(get_sherpa_dictation_backend(installed[0].id))
    except Exception as exc:  # noqa: BLE001 - optional local fallback
        logger.warning("reference dictation cache fallback unavailable (%s)", exc)
    return fallbacks


class _DeferredReferencePass:
    """State of one ``release_reference_asr_after`` block.

    ``get_active_asr_backend`` builds a fresh recognizer per call, and some
    (faster-whisper) own their weights. Every window of the pass therefore
    reuses one discovered candidate set, so the pass holds one recognizer, not
    one per window, and ``used`` is what gets unloaded when the block ends.
    """

    def __init__(self) -> None:
        self.used: list[ASRBackend] = []
        self.candidates: list[ASRBackend] | None = None
        self.fallbacks: list[ASRBackend] | None = None
        # The recognizer that last produced words in this pass. Later windows try
        # it first, so a selected-but-unhelpful recognizer is not reloaded beside
        # the one that is already resident.
        self.winner: ASRBackend | None = None


# Set only by ``release_reference_asr_after``.
_deferred_reference_release: contextvars.ContextVar[_DeferredReferencePass | None] = (
    contextvars.ContextVar("deferred_reference_release", default=None)
)


@contextlib.contextmanager
def release_reference_asr_after():
    """Unload every ASR a reference pass used when the block exits.

    For serialized sidecar use only (like ``transcribe_reference(release_after=)``):
    ranking a long reference transcribes several windows, and releasing after
    each one would reload the recognizer per window. Inside the block every
    ``transcribe_reference`` call defers its release to the end of the block,
    so the recognizer is gone before the much larger synthesis model runs.
    """
    state = _DeferredReferencePass()
    token = _deferred_reference_release.set(state)
    try:
        yield
    finally:
        _deferred_reference_release.reset(token)
        for backend in {id(b): b for b in state.used}.values():
            _release_reference_backend(backend)


def release_reference_asr_now() -> None:
    """Unload what the enclosing ``release_reference_asr_after`` pass has used so far.

    Called right before the TTS model builds its prompt: its own fallback may load
    another recognizer, and two speech models must not be resident together on a
    memory-tight host. A no-op outside such a pass (API process, tests).
    """
    state = _deferred_reference_release.get()
    if state is None:
        return
    for backend in {id(b): b for b in state.used}.values():
        _release_reference_backend(backend)
    state.used.clear()
    state.candidates = None  # a later transcribe in this pass rediscovers fresh ones
    state.fallbacks = None
    state.winner = None


def _transcribe_reference_candidates(
    candidates: list[ASRBackend], audio_path: str, *, release_after: bool = False,
    vocabulary: Vocabulary | None = None,
) -> str:
    deferred = _deferred_reference_release.get()
    if deferred is not None:
        deferred.used.extend(candidates)  # unloaded once, by release_reference_asr_after

        def drop_unhelpful(backend: ASRBackend) -> None:
            # A recognizer that found no words is released NOW, before the next
            # candidate (or the model's own fallback) loads beside it; the one
            # that succeeds stays resident and is reused for the next window.
            _release_reference_backend(backend)
            deferred.used[:] = [b for b in deferred.used if b is not backend]
            if deferred.winner is backend:
                deferred.winner = None

        def remember_winner(backend: ASRBackend) -> None:
            deferred.winner = backend

        return _try_reference_candidates(
            candidates, audio_path, release_after=True,
            on_failed=drop_unhelpful, on_success=remember_winner, vocabulary=vocabulary,
        )
    # Sidecars serialize ASR and TTS; release even preloaded candidates skipped
    # after the first success before loading the much larger synthesis model.
    with contextlib.ExitStack() as releases:
        if release_after:
            for backend in candidates:
                releases.callback(_release_reference_backend, backend)
        return _try_reference_candidates(
            candidates, audio_path, release_after=release_after, vocabulary=vocabulary,
        )


def _release_reference_backend(backend: ASRBackend) -> None:
    try:
        backend.unload()
    except Exception:  # noqa: BLE001 - release is best-effort
        logger.warning("reference ASR fallback unload failed")


def _try_reference_candidates(
    candidates: list[ASRBackend], audio_path: str, *, release_after: bool,
    on_failed: "Callable[[ASRBackend], None] | None" = None,
    on_success: "Callable[[ASRBackend], None] | None" = None,
    vocabulary: Vocabulary | None = None,
) -> str:
    """First candidate that produces words wins.

    ``on_failed`` is called for every candidate that produced no words (or
    raised) before the next one is tried, so a recognizer that did not help is
    not kept loaded beside the one that is about to load.
    """
    from services.model_acceptance import ModelLicenceNotAccepted

    for backend in candidates:
        try:
            ensure_backend_licence(backend)
            from services.asr_vocabulary import local_prompt
            opts = transcribe_request_kwargs(
                backend, {"initial_prompt": local_prompt(backend, vocabulary) or None},
            ) if vocabulary and vocabulary.terms else {}
            result = backend.transcribe(audio_path, word_timestamps=False, **opts) or {}
            candidate_text = result.get("text") or " ".join(
                (seg.get("text") or "").strip()
                for seg in result.get("segments", [])
            )
            candidate_text = (candidate_text or "").strip()
            if candidate_text:
                if on_success is not None:
                    on_success(backend)
                return candidate_text
        except InferenceCancelled:
            raise  # nobody is waiting: do not start the next recognizer
        except ModelLicenceNotAccepted:
            logger.info("transcribe_reference: %s skipped — model licence not accepted", backend.id)
        except Exception:  # noqa: BLE001 - try the next local engine
            logger.warning("transcribe_reference: %s failed", backend.id)
        finally:
            if not release_after and getattr(backend, "_reference_ephemeral", False):
                _release_reference_backend(backend)
        if on_failed is not None:
            on_failed(backend)
    return ""


def _discover_reference_candidates(*, use_active_asr: bool = False) -> list[ASRBackend]:
    """The installed recognizers a reference transcription may use, in order.

    ``use_active_asr`` keeps the selected offline engine even when it is the
    PyTorch Whisper pipeline, as the clone screen's
    ``/transcribe?mode=reference`` does. Profile saves use it so creating a
    profile and replacing its clip transcribe with the same model (#4703).
    A private instance is released after the attempt, so it never holds
    memory while the caller moves the TTS model back.
    """
    # Prefer the selected offline ASR engine. When its selected weights are not
    # installed, reuse the selected dictation engine if that model is already
    # local. Short clone references need plain transcription, which dictation
    # engines provide well. Falling straight through to the TTS model's bundled
    # fallback produced incomplete reference conditioning for longer clips and
    # introduced spurious words at the start of short generations. Neither
    # branch may download weights implicitly.
    candidates: list[ASRBackend] = []
    # This provider is only reachable through an explicit settings/env choice;
    # it has no local weights to verify and must keep the user's opt-in working.
    selected_remote = active_backend_id() == "openai-compat-asr"
    offline_missing = asr_model_missing_error(require_installed=not selected_remote)
    if offline_missing is None:
        try:
            # `load_*`, not `get_*`: a backend whose shallow probe passes but
            # whose deep import chain is broken must fall through cleanly.
            if use_active_asr:
                backend = load_active_asr_backend(require_installed=not selected_remote)
                # A cached isolated sidecar is shared: keep its warm lifecycle.
                if not any(backend is shared for shared in _ISOLATED_INSTANCES.values()):
                    setattr(backend, "_reference_ephemeral", True)
                candidates.append(backend)
            else:
                backend = load_active_asr_backend(
                    require_installed=not selected_remote, defer_pytorch=True,
                )
                if not isinstance(backend, PyTorchWhisperBackend):
                    candidates.append(backend)
        except Exception:  # noqa: BLE001 — reference ASR is best-effort
            logger.warning("transcribe_reference: offline ASR unavailable")

    capture_missing = asr_model_missing_error(purpose="dictation", require_installed=True)
    if capture_missing is None:
        try:
            capture = get_capture_asr_backend()
            if not isinstance(capture, PyTorchWhisperBackend) and not any(
                type(item) is type(capture) and item.id == capture.id
                for item in candidates
            ):
                candidates.append(capture)
        except Exception:  # noqa: BLE001 — reference ASR is best-effort
            logger.warning("transcribe_reference: dictation ASR unavailable")
    return candidates


def saved_vocabulary() -> Vocabulary:
    """Load desktop-local preferences without making the parser depend on the app."""
    from core import prefs
    from services.asr_vocabulary import PREF_KEY, Vocabulary, parse_vocabulary

    raw = prefs.get(PREF_KEY, "")
    if isinstance(raw, str):
        try:
            return parse_vocabulary(raw)
        except ValueError:
            return Vocabulary()  # A manually edited invalid preference must not block ASR.
    return Vocabulary()


def transcribe_reference(
    audio_path: str,
    *,
    release_after: bool = False,
    vocabulary: Vocabulary | None = None,
    use_active_asr: bool = False,
) -> str | None:
    """Transcribe a voice-clone reference clip with the active ASR backend.

    Voice cloning without a user-supplied transcript used to fall through to
    ``VoiceStudio.load_asr_model()`` — a transformers ``pipeline()`` load of
    whisper-large-v3-turbo that fails outright on transformers 5.3 (#308),
    even when whisperx / faster-whisper / mlx-whisper are installed and
    working. Route the reference transcript through the registry instead, so
    the model-attached pipeline is only reached when it is genuinely the last
    resort. Returns ``None`` on any failure — callers pass ``ref_text=None``
    through and the model's installed-only fallback still gets its chance.

    Results are cached by audio content (#1032) — see the cache notes above.
    ``release_after`` is for serialized sidecar use only: unload all selected
    ASR weights before TTS loads, without evicting the API's shared live ASR.
    ``use_active_asr`` is for profile saves: see
    :func:`_discover_reference_candidates`. It skips the cached text, which may
    come from another engine, and stores its own result for generation.
    """
    import hashlib

    if vocabulary is None:
        # Saved vocabulary is desktop-private: only callers that checked direct
        # desktop authority pass it, so remote profile saves never apply it.
        from services.asr_vocabulary import Vocabulary as _Vocabulary

        vocabulary = _Vocabulary()
    fingerprint = _ref_audio_fingerprint(audio_path)
    if fingerprint is not None and vocabulary.hint:
        fingerprint += ":" + hashlib.sha256(vocabulary.hint.encode("utf-8")).hexdigest()
    if fingerprint is not None and not use_active_asr:
        with _ref_transcript_lock:
            cached = _ref_transcript_cache.get(fingerprint)
            if cached is not None:
                _ref_transcript_cache.move_to_end(fingerprint)
                return vocabulary.correct(cached)
    deferred = _deferred_reference_release.get()
    # A recognizer that already produced words earlier in this pass is still
    # resident: try it first, so later windows never reload an unhelpful
    # recognizer beside it.
    text = ""
    tried = None  # the resident winner, once it has had its turn on this window
    if deferred is not None and deferred.winner is not None:
        tried = deferred.winner
        text = _transcribe_reference_candidates(
            [tried], audio_path, release_after=release_after, vocabulary=vocabulary,
        )
    if deferred is not None and deferred.candidates is not None:
        candidates = deferred.candidates
    elif text:
        candidates = []  # not needed: the resident recognizer already answered
    else:
        candidates = _discover_reference_candidates(use_active_asr=use_active_asr)
        if deferred is not None:
            deferred.candidates = candidates
    if not text:
        # Never retry the winner that just failed on this window: it was already
        # unloaded, and trying it again would reload its weights for nothing.
        text = _transcribe_reference_candidates(
            [c for c in candidates if c is not tried], audio_path, release_after=release_after,
            vocabulary=vocabulary,
        )
    fallbacks: list[ASRBackend] = []
    if not text:
        if deferred is not None and deferred.fallbacks is not None:
            fallbacks = deferred.fallbacks
        else:
            fallbacks = _installed_reference_fallbacks(candidates)
            if deferred is not None:
                deferred.fallbacks = fallbacks
        text = _transcribe_reference_candidates(
            [f for f in fallbacks if f is not tried], audio_path, release_after=release_after,
            vocabulary=vocabulary,
        )

    if not text and not candidates and not fallbacks:
        logger.info(
            "transcribe_reference: no installed ASR model available — skipping "
            "reference auto-transcription (no silent download)."
        )
        return None
    if not text:
        logger.warning(
            "transcribe_reference: installed ASR engines returned no transcript "
            "— deferring to the model's built-in ASR fallback"
        )
        return None
    if text and fingerprint is not None:
        with _ref_transcript_lock:
            _ref_transcript_cache[fingerprint] = text
            _ref_transcript_cache.move_to_end(fingerprint)
            while len(_ref_transcript_cache) > _REF_TRANSCRIPT_CACHE_MAX:
                _ref_transcript_cache.popitem(last=False)
    return vocabulary.correct(text) or None


def reference_asr_installed() -> bool:
    """True when :func:`transcribe_reference` has a local recognizer to try.

    The selected offline engine, the selected dictation engine, or any
    installed fallback counts: a user whose selection points at a model that
    is not on disk, but who has another speech-to-text model installed, must
    not be told that none exists (#2929/#2678). Never downloads, never raises.
    """
    try:
        if asr_model_missing_error(
            require_installed=active_backend_id() != "openai-compat-asr",
        ) is None:
            return True
        if asr_model_missing_error(purpose="dictation", require_installed=True) is None:
            return True
        return bool(_installed_reference_fallbacks([]))
    except Exception:  # noqa: BLE001 — a failed probe must not block typing a transcript
        logger.warning("reference ASR availability probe failed", exc_info=True)
        return False


_capture_backend: ASRBackend | None = None
# The sherpa model id the cached capture backend was built for, so a model
# switch in Settings rebuilds the singleton instead of serving the old model.
_capture_backend_key: str | None = None
# Guards the read-modify-write of the two globals above. Both the background
# capture-ASR preload (runs in the GPU-pool thread) and the live-dictation WS
# handlers (run on the event loop) resolve/replace the singleton, so the
# check-then-build must be atomic to avoid two threads each building a model.
_capture_backend_lock = threading.RLock()

# ── Idle release of the warm capture/dictation ASR (#1101 class) ────────────
#
# The TTS model has always been idle-unloaded (model_manager.idle_worker), but
# the capture ASR singleton above was not: once you dictated even once, its
# model stayed resident for the life of the process. Measured on a 16 GB M2:
# the backend sits at ~6.2 GB idle — TTS 3.8 GB plus ~2 GB of warm ASR — while
# an actual generate costs only ~116 MB on top. That baseline, not any spike, is
# what pushes a 16 GB machine into memory pressure until the OS kills the
# backend mid-generate — the death behind #1076/#1092/#1093/#1101. Freeing
# 3.8 GB of TTS while silently holding 2 GB of ASR forever was the asymmetry.
#
# Reclaiming it costs a model re-warm on the next dictation (~1.4 s for
# mlx-whisper turbo) and only after a full idle timeout — the same bargain the
# TTS model already makes.
_capture_last_used: float = 0.0
# Live dictation streams hold the singleton for the WHOLE session while calling
# nothing that would refresh `_capture_last_used`, so a long session could have
# its model unloaded mid-sentence. A lease pins it for exactly that window.
_capture_leases: int = 0


def _touch_capture() -> None:
    """Mark the capture backend as used now (resets its idle clock)."""
    global _capture_last_used
    _capture_last_used = time.monotonic()


@contextlib.contextmanager
def capture_lease():
    """Pin the warm capture backend for the duration of a live session, so the
    idle reaper can never unload the model out from under an open dictation
    stream. Releasing the lease restarts the idle clock."""
    global _capture_leases
    with _capture_backend_lock:
        _capture_leases += 1
    try:
        yield
    finally:
        with _capture_backend_lock:
            _capture_leases = max(0, _capture_leases - 1)
        _touch_capture()
        _release_retired_capture()
        if not asr_enabled():
            # Turned off while this session was live: free it now, not when idle.
            release_idle_capture_backend(0.0)


#: Dictation models another selection replaced, waiting for live sessions to end.
_retired_capture: list[ASRBackend] = []


@contextlib.contextmanager
def _capture_selection() -> Iterator[None]:
    """Hold the lock while a dictation model is selected, then free the one it
    replaced. Dropping the reference is not enough: MLX and CTranslate2 keep
    weights outside the instance, and once it is gone no unload can reach them.
    Both steps share the lock, so overlapping selections each retire their own."""
    try:
        with _capture_backend_lock:
            before = _capture_backend
            try:
                yield
            finally:
                if before is not None and before is not _capture_backend:
                    _retired_capture.append(before)
    finally:
        _release_retired_capture()


def _release_retired_capture() -> None:
    """Unload replaced models once no live session can still be using one.
    Never raises."""
    with _capture_backend_lock:
        if _capture_leases > 0:
            return
        mlx = [b for b in _retired_capture if isinstance(b, MLXWhisperBackend)]
        retired = [b for b in _retired_capture if b not in mlx]
        _retired_capture.clear()
        # MLX Whisper has one library-level model: unloading an old instance
        # would drop the weights a current one is using. Checked and unloaded
        # (it only drops references) under the lock that installs a new one.
        # Each one is unloaded: a busy one may still be loading, and frees its
        # weights when it finishes.
        if not any(isinstance(other, MLXWhisperBackend)
                   for other in (_capture_backend, _transcribe_backend)):
            for backend in mlx:
                try:
                    _unload_when_idle(backend)
                except Exception:  # noqa: BLE001 — a failed release must not fail dictation
                    logger.warning("releasing a replaced dictation model failed", exc_info=True)
    for backend in retired:
        try:
            _unload_when_idle(backend)
        except Exception:  # noqa: BLE001 — a failed release must not fail dictation
            logger.warning("releasing a replaced dictation model failed", exc_info=True)


def release_idle_capture_backend(idle_s: float, *, now: float | None = None) -> bool:
    """Unload the warm capture/dictation ASR once it has gone unused for
    ``idle_s`` seconds. Returns True when a model was actually released.

    No-ops while a live session holds a lease, when nothing is loaded, or when
    the model was used recently. Never raises — a failed unload must not take
    the idle worker down with it."""
    global _capture_backend, _capture_backend_key
    now = time.monotonic() if now is None else now
    with _capture_backend_lock:
        if _capture_backend is None or _capture_leases > 0:
            return False
        if now - _capture_last_used < idle_s:
            return False
        backend, _capture_backend, _capture_backend_key = _capture_backend, None, None
    try:
        # A file transcription on the dictation model holds no session lease,
        # so the unload waits for any decode still running on it.
        _unload_when_idle(backend)
    except Exception:  # noqa: BLE001 — a stuck unload must not kill idle_worker
        logger.warning("capture ASR unload failed", exc_info=True)
    logger.info(
        "Idle timeout reached. Unloading capture ASR (%s) to free memory.",
        type(backend).__name__,
    )
    return True


def get_sherpa_dictation_backend(model_id: str) -> "SherpaDictationBackend":
    """Return a shared, warm-cached :class:`SherpaDictationBackend` for
    ``model_id``, building it at most once and reusing the recognizer across
    live-dictation WS sessions.

    Live sessions previously constructed a FRESH backend per WebSocket connect,
    so every session reloaded the ONNX recognizer (1.3–2.5s "loading…") and the
    #888 background preload was a no-op. This reuses the SAME module-level
    ``_capture_backend`` singleton the preload warms (when the ids match), and
    rebuilds on a model switch — identical invalidation to
    :func:`get_capture_asr_backend`. Thread-safe: the recognizer is shared;
    each session creates its own decode stream (see capture_ws)."""
    global _capture_backend, _capture_backend_key
    from services import sherpa_dictation as _sd
    from services.model_acceptance import ensure_accepted
    from services.performance_profiles import requested_tier

    _ensure_asr_enabled()
    # Checked on every handout, cached or not, so revocation applies (#2689).
    spec = _sd.get_spec(model_id)
    ensure_accepted([spec.repo_id] if spec is not None else [])
    performance_tier = requested_tier("dictation")
    _touch_capture()  # any handout resets the idle clock
    with _capture_selection():
        if (isinstance(_capture_backend, SherpaDictationBackend)
                and _capture_backend_key == model_id
                and _capture_backend.performance_tier == performance_tier):
            return _capture_backend
        backend = SherpaDictationBackend(model_id=model_id)
        _capture_backend = backend
        _capture_backend_key = model_id
        return backend


def sherpa_engine_model_id() -> str:
    """The sherpa model the ``sherpa-onnx-asr`` engine loads when nothing pins
    one explicitly: env var (power-user pin) → the dictation model the user
    picked in Settings / the Engines menu → the catalogue default.

    Unlike :func:`dictation_model_id` this ignores ``dictation.enabled`` — a
    user who turned the hotkey off but chose the Sherpa engine for dub/batch
    transcription still means *this* model — and never returns None: the
    engine needs *some* model to construct. A demoted model (decoded nothing
    on this host) falls through to the default rather than being re-picked.
    """
    from services import sherpa_dictation as _sd
    explicit = os.environ.get("OMNIVOICE_SHERPA_ASR_MODEL")
    if explicit:
        return explicit
    try:
        from core import prefs
        mid = prefs.get("dictation.model_id")
    except Exception:  # noqa: BLE001 — prefs store unavailable → default
        return _sd.picker_default()
    if _sd.is_sherpa_model(mid) and not _sd.is_demoted(mid):
        return _sd.get_spec(mid).id
    return _sd.picker_default()


def dictation_model_id() -> str | None:
    """The selected sherpa dictation model id, or None when dictation is off /
    no sherpa model is chosen. Env var wins (power-user pin), then prefs."""
    explicit = os.environ.get("OMNIVOICE_SHERPA_ASR_MODEL")
    if explicit:
        return explicit
    try:
        from core import prefs
        if not prefs.get("dictation.enabled", True):
            return None
        mid = prefs.get("dictation.model_id")
    except Exception:
        return None
    from services.sherpa_dictation import is_demoted, is_sherpa_model
    if not mid:
        from services.sherpa_dictation import picker_default
        from services.sherpa_dictation import is_installed, get_spec
        default = picker_default()
        mid = default if is_installed(get_spec(default)) else None
    if not is_sherpa_model(mid):
        return None
    if is_demoted(mid):
        # This model was observed decoding nothing on this machine (see
        # sherpa_dictation.demote_model). Returning None routes dictation to
        # the capture ASR engine, which works — silently degrading to a slower
        # engine beats confidently selecting one that returns no text at all.
        logger.warning(
            "dictation model %s is demoted (produced no text on this machine) "
            "— using the capture ASR engine instead", mid,
        )
        return None
    return mid


def _parakeet_mlx_installed() -> bool:
    """True only when the parakeet-mlx model weights are ALREADY on disk.

    The capture picker prefers Parakeet TDT v3 on Apple Silicon, but only when
    it costs nothing: like every whisper-family backend, parakeet-mlx
    auto-downloads from HF on first load, and the capture path must never
    trigger a surprise multi-GB download (the asr_model_missing contract).
    Installed state comes from the same HF-cache helpers the model store uses
    (positive results memoized — see :func:`_repo_installed`), so the answer
    matches the Model Catalogue's install badges. Never raises.
    """
    try:
        repo = os.environ.get("ASR_MODEL_PARAKEET_MLX", _PARAKEET_MLX_DEFAULT)
        return _repo_installed(repo)
    except Exception:  # noqa: BLE001 — a broken check must not break the picker
        logger.warning("parakeet-mlx installed-check failed", exc_info=True)
        return False


#: The 25 (European) languages Parakeet TDT 0.6B v3 supports (NVIDIA model
#: card). Everything else — CJK, Arabic, Hindi, … — is whisper-only.
_PARAKEET_MLX_LANGS = frozenset({
    "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hr", "hu",
    "it", "lt", "lv", "mt", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv",
    "uk",
})


def _locale_language() -> str | None:
    """Primary language subtag of the process locale (``de_DE.UTF-8`` → ``de``),
    or None when no usable locale is set (C/POSIX, empty — e.g. a launchd GUI
    environment). Same stdlib-only signal endpoint_race's probe-order hint
    uses. Never raises."""
    cands: list[str] = []
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(key)
        if v:
            cands.append(v)
    try:
        import locale as _locale
        cands.extend(x for x in _locale.getlocale() if x)
    except Exception:  # noqa: BLE001 — locale probing is best-effort
        pass
    for cand in cands:
        lang = re.split(r"[_\-.@]", cand.strip().lower(), maxsplit=1)[0]
        if lang and lang not in ("c", "posix"):
            return lang
    return None


def _capture_prefers_parakeet() -> bool:
    """Whether the capture picker should auto-prefer parakeet-mlx right now.

    Three gates, cheapest first: the backend is available (Apple Silicon +
    package), the user's language is covered, and the weights are already on
    disk (never a surprise download).

    Language-parity rule (smallest honest rule — there is no explicit
    dictation-language setting, the REST ``language`` field is an unused
    hint): Parakeet TDT v3 knows exactly 25 (European) languages, while the
    mlx-whisper tier it replaces covers ~100 — so auto-prefer Parakeet only
    when the OS locale (the one signal we have) names a covered language.
    No usable locale, or a non-covered one (CJK, Arabic, …) → keep whisper:
    installing a 25-language engine must never silently break dictation that
    worked yesterday. Pinning ``ASR_MODEL_PARAKEET_MLX`` explicitly bypasses
    the language gate (the user chose the engine; trust them).
    """
    ok, _ = ParakeetMLXBackend.is_available()
    if not ok:
        return False
    if not os.environ.get("ASR_MODEL_PARAKEET_MLX") \
            and _locale_language() not in _PARAKEET_MLX_LANGS:
        return False
    return _parakeet_mlx_installed()


def get_capture_asr_backend(*, skip_sherpa: bool = False) -> ASRBackend:
    """Pick the fastest ASR engine for capture / dictation.

    Selection order:

      0. sherpa-onnx dictation — when ``dictation.model_id`` names one of the
         seven sherpa models (live/CPU; the new live-dictation path).
      1. parakeet-mlx          — Apple Silicon, only when the model is ALREADY
                                 installed (never a surprise download) AND the
                                 OS-locale language is one of Parakeet's 25
                                 (European) languages — see
                                 :func:`_capture_prefers_parakeet`; a CJK/etc
                                 locale keeps the multilingual whisper tier
                                 below (language parity). TDT decoding is
                                 dictation-grade fast on the GPU.
      2. mlx-whisper Turbo     — Apple Silicon, ~5× faster than large-v3
      3. mlx-whisper large     — still native Metal, faster than CPU int8
      4. pytorch-whisper       — on a ROCm/HIP torch host only, where stock
                                 CTranslate2 has no GPU path (#1529, #4317) and
                                 the pipeline's weights are already installed
      5. faster-whisper        — cross-platform CTranslate2 fallback
      (2 and 5 use another installed Whisper model when their own is missing —
      see :func:`_capture_whisper_pick`)
      6. pytorch-whisper       — last resort

    The caller should also pass ``word_timestamps=False`` to the returned
    backend to skip per-word timing and shave another ~30% latency.

    Returns a cached singleton so the model stays warm between calls; the
    singleton is rebuilt if the selected sherpa model changes.

    ``skip_sherpa`` is used only to validate a token-silent Sherpa result with
    the installed capture fallback before persisting model demotion.

    The selected model's licence is checked on every handout, including the
    warm singleton, and an unaccepted model raises ``ModelLicenceNotAccepted``
    instead of falling through to another engine (#2689).
    """
    with _capture_selection():
        backend = _select_capture_asr_backend(skip_sherpa=skip_sherpa)
    ensure_backend_licence(backend)
    return backend


def _select_capture_asr_backend(*, skip_sherpa: bool) -> ASRBackend:
    global _capture_backend, _capture_backend_key

    _ensure_asr_enabled()
    _touch_capture()  # any handout resets the idle clock (#1101 class)
    # Atomic resolve+build so the preload thread and a WS session (which may
    # call get_sherpa_dictation_backend concurrently) can't both build a model.
    with _capture_backend_lock:
        # 0. Honor an explicit sherpa dictation model selection.
        sherpa_id = None if skip_sherpa else dictation_model_id()
        if sherpa_id:
            ok, _ = SherpaDictationBackend.is_available()
            if ok:
                from services.performance_profiles import requested_tier
                performance_tier = requested_tier("dictation")
                if not (isinstance(_capture_backend, SherpaDictationBackend)
                        and _capture_backend_key == sherpa_id
                        and _capture_backend.performance_tier == performance_tier):
                    try:
                        _capture_backend = SherpaDictationBackend(model_id=sherpa_id)
                        _capture_backend_key = sherpa_id
                    except Exception as e:  # noqa: BLE001 — fall through to Whisper
                        logger.warning(
                            "sherpa dictation model %r unavailable (%s) — falling "
                            "back to Whisper capture engine", sherpa_id, e,
                        )
                        _capture_backend = None
                        _capture_backend_key = None
                if _capture_backend is not None:
                    return _capture_backend
            else:
                logger.info(
                    "dictation.model_id=%r selected but sherpa-onnx not installed — "
                    "falling back to Whisper capture engine", sherpa_id,
                )

        # Prefer an already-installed Parakeet TDT v3 on Apple Silicon (when
        # the language gate allows it — see _capture_prefers_parakeet). Gated
        # on the weights being on disk so this NEVER triggers a download —
        # users opt in by installing the model from the engine's Weights list in Model Catalogue. The
        # gate's answer is part of the warm-singleton key so installing
        # parakeet mid-session rebuilds the singleton instead of serving the
        # stale whisper pick until restart (the memo in _repo_installed keeps
        # the repeated check cheap once it turns positive).
        prefer_parakeet = _capture_prefers_parakeet()
        # The ROCm/HIP tier is part of the warm-singleton key, not just a branch
        # below: without it, a capture pick cached before the user installed the
        # PyTorch weights would keep being served after the install, and the
        # (uncached) preflight would name the GPU repo while dictation stayed on
        # CTranslate2. Same reasoning as the parakeet gate above.
        # The resolved model is part of the key as well, so repinning
        # OMNIVOICE_PYTORCH_ASR_MODEL or a fit change rebuilds the singleton.
        rocm_pick = _rocm_capture_gpu_pick()
        rocm_pytorch = rocm_pick is not None
        pytorch_model = rocm_pick or _rocm_capture_pytorch_model()
        # So are the Whisper models it could run: installing, removing or
        # choosing one changes the pick. The key holds what is usable, not the
        # pick itself, because that needs the engine availability probes and one
        # of them starts a child process: a warm hit must not pay for it.
        auto_key = (
            f"auto:parakeet={int(prefer_parakeet)};rocm-pytorch={int(rocm_pytorch)}"
            f";pytorch={pytorch_model if _rocm_torch() else ''};whisper={_whisper_models_key()}"
        )
        if (_capture_backend is not None and _capture_backend_key == auto_key
                and getattr(_capture_backend, "id", None) not in _DEEP_IMPORT_BROKEN):
            return _capture_backend

        if prefer_parakeet:
            _capture_backend = ParakeetMLXBackend()
            _capture_backend_key = auto_key
            return _capture_backend

        whisper_pick = None
        if MLXWhisperBackend.is_available()[0]:
            whisper_pick = _capture_whisper_pick("mlx-whisper")
        elif not rocm_pytorch and FasterWhisperBackend.is_available()[0]:
            whisper_pick = _capture_whisper_pick("faster-whisper")
        # MLX Turbo on Apple Silicon, faster-whisper (CPU int8 without a CUDA
        # GPU) elsewhere, or the Whisper model installed in place of either.
        if whisper_pick is not None:
            cls = MLXWhisperBackend if whisper_pick[0] == "mlx-whisper" else FasterWhisperBackend
            # Installing a model that does not change the pick keeps the warm one.
            if not (type(_capture_backend) is cls
                    and getattr(_capture_backend, "_model_name", None) == whisper_pick[1]
                    and _capture_backend.id not in _DEEP_IMPORT_BROKEN):
                _capture_backend = cls(model_name=whisper_pick[1])
            _capture_backend_key = auto_key
            return _capture_backend

        # No Whisper pick on a ROCm/HIP torch host, where stock CTranslate2 is the
        # CUDA-only wheel (#1529): faster-whisper would silently transcribe on
        # the CPU while the HIP GPU sat idle (#4317). _auto_detect() already
        # prefers the torch-native pipeline on exactly this host, so the capture
        # picker agrees with it instead of contradicting it. NVIDIA (CTranslate2
        # owns the GPU), the qualified Windows HIP CT2 and plain CPU hosts all
        # keep the pick above: _ctranslate2_cuda_ok() is True on the first
        # two, and _rocm_torch() is False on the third.
        #
        # Gated on the weights already being on disk, exactly like the parakeet
        # branch above: switching an auto pick to an engine whose model is not
        # installed would turn dictation into a surprise multi-GB Hugging Face
        # download. On ROCm the catalogue offers openai/whisper-large-v3
        # (curated_on: [rocm]) as the opt-in install that reaches this branch,
        # and asr_model_missing_error()'s docstring records that
        # pytorch-whisper's default repo is deliberately not CTA-coverable.
        if rocm_pytorch:
            _capture_backend = PyTorchWhisperBackend(model_name=pytorch_model)
            _capture_backend_key = auto_key
            return _capture_backend

        # Last resort. On a ROCm host this loads the same checkpoint the gate
        # above verified against, so the catalogue backs what gets fetched
        # instead of the uncatalogued default. Off ROCm it is unchanged.
        _capture_backend = PyTorchWhisperBackend(
            model_name=pytorch_model if _rocm_torch() else None
        )
        _capture_backend_key = auto_key
        return _capture_backend


# ── No-ASR-installed preflight (TTS-only installs) ──────────────────────────
#
# Only the TTS model is required (models.yaml): a fresh install legitimately
# has NO ASR model on disk. Every whisper-family backend above happily
# *auto-downloads* its weights from HF on first load (faster_whisper's
# WhisperModel, mlx_whisper, whisperx and the transformers pipeline all
# default to download-on-miss), so an ASR-less install that hit dub / batch /
# dictation either silently pulled a multi-GB model or died with an opaque
# error offline. Consumers call :func:`asr_model_missing_error` BEFORE any
# backend is constructed or loaded and turn the typed payload into an
# actionable 409 / SSE / WS error carrying a one-click download CTA.

#: Machine-readable error id — the frontend keys its download-CTA UI on this.
ASR_MODEL_MISSING = "asr_model_missing"

_PYTORCH_ASR_DEFAULT = "openai/whisper-large-v3-turbo"
_FASTER_WHISPER_DEFAULT = "Systran/faster-whisper-large-v3"
_COHERE_TRANSCRIBE_DEFAULT = "CohereLabs/cohere-transcribe-2.0-nano"
#: The catalogue's curated PyTorch Whisper checkpoint for AMD GPUs
#: (backend/config/models.yaml: engines: [pytorch-whisper], curated_on: [rocm]).
#: The ROCm capture pick loads this one so that installing the model the Model
#: Catalogue advertises is what upgrades dictation to the GPU.
_ROCM_CAPTURE_PYTORCH_REPO = "openai/whisper-large-v3"


#: Curated ROCm PyTorch checkpoints in preference order (backend/config/models.yaml,
#: engines: [pytorch-whisper], curated_on: [rocm]). Turbo is the smaller one,
#: so a 4 GB card that cannot fit large-v3 still reaches the GPU (#4335).
_ROCM_CAPTURE_PYTORCH_CANDIDATES = (
    _ROCM_CAPTURE_PYTORCH_REPO,
    "openai/whisper-large-v3-turbo",
)
_rocm_capture_nofit_logged: set[str] = set()


def _rocm_capture_fits(repo: str) -> bool:
    """Whether ``repo`` fits the GPU now, by the PyTorch backend's own budget.

    Fails open (True) when the probe is unavailable or the VRAM preflight is
    disabled, exactly like ``PyTorchWhisperBackend._pick_device``. A model the
    live capture backend already holds on the GPU counts as fitting: its own weights are
    what shrank the free VRAM, and re-picking would evict it.
    """
    if os.environ.get("OMNIVOICE_ASR_VRAM_PREFLIGHT", "1").strip().lower() in (
        "0", "false", "no",
    ):
        return True
    live = _capture_backend
    if isinstance(live, PyTorchWhisperBackend) and getattr(live, "_pipe", None) is not None:
        try:
            # Only weights resident on the GPU count: a cold or CPU-moved
            # singleton holds no VRAM, so the probe must decide for it.
            if live._resolved_model_name() == repo and not live._pipe_on_cpu():
                return True
        except Exception:  # noqa: BLE001 — fall through to the probe
            pass
    try:
        import torch

        free, _total = torch.cuda.mem_get_info()
    except Exception:  # noqa: BLE001 — an unavailable probe must not block ASR
        return True
    return free / 1024**3 >= PyTorchWhisperBackend._cuda_budget_gb(repo)


def _rocm_capture_pick() -> str | None:
    """The PyTorch Whisper checkpoint the ROCm capture pick will use, if any.

    An explicit ``OMNIVOICE_PYTORCH_ASR_MODEL`` pin wins (the user chose it;
    it only has to be installed). Otherwise the first catalogue checkpoint
    that is installed on disk AND fits the GPU, large-v3 before turbo, so the
    card's VRAM decides rather than the name. ``None`` means nothing qualifies
    and the caller keeps its CTranslate2 fallback; nothing is downloaded.
    """
    pin = os.environ.get("OMNIVOICE_PYTORCH_ASR_MODEL")
    if pin:
        return pin if _repo_installed(pin) else None
    installed = [r for r in _ROCM_CAPTURE_PYTORCH_CANDIDATES if _repo_installed(r)]
    for repo in installed:
        if _rocm_capture_fits(repo):
            return repo
    if installed:
        key = ",".join(installed)
        if key not in _rocm_capture_nofit_logged:
            _rocm_capture_nofit_logged.add(key)
            logger.info(
                "ROCm capture: installed PyTorch Whisper %s does not fit the "
                "free VRAM; keeping the faster-whisper fallback", key,
            )
    return None


def _rocm_capture_pytorch_model() -> str:
    """The PyTorch Whisper checkpoint the ROCm capture pick verifies and loads.

    The pin, else the curated large-v3 repo, so naming stays catalogue-backed
    for the last-resort loader. It never probes the GPU; the fit-chosen
    installed checkpoint comes from :func:`_rocm_capture_gpu_pick`. Being on
    disk and fitting are separate gates there, so an uninstalled host keeps the
    preflighted CTranslate2 pick rather than starting a multi-GB download (see
    :func:`asr_model_missing_error` on why this repo is outside the CTA).
    """
    return os.environ.get("OMNIVOICE_PYTORCH_ASR_MODEL") or _ROCM_CAPTURE_PYTORCH_REPO


def _rocm_capture_gpu_pick() -> str | None:
    """The checkpoint the ROCm/HIP capture tier loads, or ``None`` to skip it.

    One evaluation shared by the picker and the dictation preflight, so both
    name the same repo. The cheap host gates run first and the VRAM probe in
    :func:`_rocm_capture_pick` only after them: ``_gpu_probe_skipped()`` is
    asked before anything touches the driver a "restart on CPU" recovery is
    avoiding (#4006), and non-ROCm hosts never probe at all.
    """
    if not (_rocm_torch() and not _gpu_probe_skipped()
            and _cuda_reported_available()
            and not _ctranslate2_cuda_ok()):
        return None
    pick = _rocm_capture_pick()
    if pick is None or not _probe_available(PyTorchWhisperBackend):
        return None
    return pick


def faster_whisper_model_id() -> str:
    """Resolve the UI-selected CTranslate2 model, with env pins authoritative."""
    from core import prefs

    return str(
        prefs.resolve(
            "asr_model_faster",
            env="ASR_MODEL_FASTER",
            default=_FASTER_WHISPER_DEFAULT,
        )
    )


def cohere_transcribe_model_id() -> str:
    """Resolve the Cohere Transcribe model, with env pins authoritative."""
    from core import prefs

    return str(prefs.resolve(
        "asr_model_cohere_transcribe",
        env="ASR_MODEL_COHERE_TRANSCRIBE",
        default=_COHERE_TRANSCRIBE_DEFAULT,
    ))


def select_faster_whisper_model(repo_id: str) -> None:
    """Persist and apply a CTranslate2 model selection for this process."""
    from core import prefs

    from services.model_acceptance import ensure_accepted

    if prefs.is_env_shadowed("ASR_MODEL_FASTER"):
        raise ValueError("ASR_MODEL_FASTER is set outside VoiceStudio")
    # Selecting a gated model asks for acceptance up front; use is still
    # checked at load, so a later revocation applies too (#2689).
    ensure_accepted([_licence_repo(repo_id, faster_whisper=True)])
    prefs.set_("asr_model_faster", repo_id)
    # Sidecars inherit the process environment. Updating it here makes the
    # selection effective immediately as well as after the next app launch.
    os.environ["ASR_MODEL_FASTER"] = repo_id
    instance = _ISOLATED_INSTANCES.pop("faster-whisper-isolated", None)
    if instance is not None:
        instance.shutdown()

# faster-whisper / WhisperX short model aliases → the HF repo they download.
# Covers our own defaults plus the documented size aliases; an unrecognized
# alias returns None and the preflight stays out of the way (never blocks).
_FW_ALIAS_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v2": "Systran/faster-whisper-large-v2",
    "large-v3": "Systran/faster-whisper-large-v3",
    "distil-large-v3": "Systran/faster-distil-whisper-large-v3",
}


def _fw_repo(name: str) -> str | None:
    """HF repo for a faster-whisper/WhisperX model name (alias or repo id)."""
    name = (name or "").strip()
    return name if "/" in name else _FW_ALIAS_REPOS.get(name.lower())


def _configured_fw_source(name: str) -> str | None:
    """:func:`_fw_repo` for the model this install is configured with, which may
    also be a local folder (a Windows path has no "/"). Never pass a name from a
    request: this looks at the disk."""
    return name if name and os.path.isdir(name) else _fw_repo(name)


def _holds_local_weights(source: str) -> bool:
    """True for a user-supplied model folder that has weights in it. Only an
    absolute path counts: a folder that happens to be named like a repo id in
    the working directory is not where an engine loads that repo from."""
    if not os.path.isabs(source):
        return False
    try:
        with os.scandir(source) as entries:
            return any(
                entry.name.lower().endswith((".bin", ".safetensors", ".npz", ".pt"))
                and entry.is_file() and entry.stat().st_size > 0
                for entry in entries
            )
    except OSError:
        return False


_local_only = contextvars.ContextVar("asr_local_only", default=False)


@contextlib.contextmanager
def local_sources_only() -> Iterator[None]:
    """Cover eager and lazy ASR loads in this worker without changing other jobs."""
    token = _local_only.set(True)
    try:
        yield
    finally:
        _local_only.reset(token)


def _whisper_source(name: str) -> str:
    source = _local_model_source(name)
    if _local_only.get():
        # faster-whisper otherwise resolves the tokenizer separately on the Hub.
        tokenizer = os.path.join(source, "tokenizer.json")
        if not os.path.isfile(tokenizer) or not os.path.getsize(tokenizer):
            raise FileNotFoundError("The local Whisper tokenizer is missing")
    return source


def _local_model_source(name: str) -> str:
    source = _resolve_model_source(name)
    if _local_only.get() and not (os.path.isabs(source) and os.path.isdir(source)):
        # The catalogue resolver does not cover user-configured repositories.
        from services import model_catalogue as models
        repo = _fw_repo(name)
        if repo and models.catalogue_entry(repo) is None:
            snapshots = [path for path in models._snapshot_dirs(repo)
                         if os.path.isabs(path) and models.snapshot_is_complete({"repo_id": repo}, path)]
            if snapshots:
                return max(snapshots, key=os.path.getmtime)
        raise FileNotFoundError("Local speech recognition weights are unavailable")
    return source


def _resolve_model_source(name: str) -> str:
    """What an ASR backend should hand its loader: the installed snapshot
    directory when ``name`` (repo id or faster-whisper alias) is installed,
    otherwise ``name`` unchanged.

    Loading by repo id asks the Hub for ``main`` first — an untimed request
    that stalls on a packet-dropping network and cannot resolve a pinned
    install offline — so profile saves and every other transcription hung or
    failed without internet even though the weights were on disk (#2583).
    A not-installed or custom name keeps its previous by-name behaviour.
    """
    if not name or os.path.isdir(name):
        return name
    repo = _fw_repo(name)
    if repo is None:
        return name
    try:
        from api.routers.setup.models import installed_snapshot_path
        return installed_snapshot_path(repo) or name
    except Exception:  # noqa: BLE001 — never block a load on the lookup
        return name


_OPTIONAL_LOCAL_ASR = {"moonshine", "funasr", "nemo-parakeet"}


def _manual_asr_missing(bid):
    if bid == "moonshine" and (repo := _offline_asr_repo(bid)):
        recommended = _recommended_asr_model("offline", repo)
        if recommended and recommended.get("repo_id") == repo:
            return {"error": ASR_MODEL_MISSING, "missing_repo_id": repo, "recommended": recommended}
    return {"error": ASR_MODEL_MISSING, "missing_repo_id": bid,
            "reason": "manual_install", "recommended": None}


def _bind_installed_asr(backend):
    """Prove every component is local. Never give a by-name loader a cache hint."""
    from pathlib import Path

    def present(path):
        return path.is_absolute() and path.is_file() and path.stat().st_size > 0

    try:
        name = backend._model_name
        if backend.id == "funasr":
            # These can each be a ModelScope alias. Only explicit folders are safe.
            if not all(_holds_local_weights(folder) for folder in
                       [name, backend._vad_model] + ([backend._spk_model] if backend._spk_model else [])):
                return False
            # Do not let an optional tokenizer resolve a remote repository.
            for folder in (name, backend._vad_model, backend._spk_model):
                if folder:
                    config = Path(folder) / "config.yaml"
                    metadata = Path(folder) / "configuration.json"
                    if metadata.exists():
                        import json
                        options = json.loads(metadata.read_text(encoding="utf-8"))
                        if not isinstance(options, dict):
                            return False
                        metas = options.get("file_path_metas", {})
                        if not isinstance(metas, dict):
                            return False
                        if "config" in metas:
                            config = Path(folder) / str(metas["config"])
                            if not present(config) or not config.resolve().is_relative_to(Path(folder).resolve()):
                                return False
                    if config.exists():
                        import yaml
                        try:
                            options = yaml.safe_load(config.read_text(encoding="utf-8"))
                        except yaml.YAMLError:
                            return False
                        if not isinstance(options, dict):
                            return False
                        names = options.get("tokenizer")
                        configs = options.get("tokenizer_conf")
                        for i, tokenizer in enumerate(names if isinstance(names, list) else [names]):
                            if str(tokenizer).lower() != "huggingfacetokenizer":
                                continue
                            if isinstance(configs, list):
                                settings = configs[i] if i < len(configs) else None
                            else:
                                settings = configs
                            if not isinstance(settings, dict):
                                return False
                            directory = Path(str(settings.get("init_param_path", "")))
                            if not any(present(directory / file) for file in
                                       ("tokenizer.json", "vocab.txt", "tokenizer.model")):
                                return False
        elif backend.id == "moonshine":
            if not (_moonshine_folder(name) or _moonshine_onnx_folder(name)):
                return False
        elif backend.id == "nemo-parakeet":
            archive = Path(name)
            if not archive.is_absolute():
                from huggingface_hub import try_to_load_from_cache
                local = try_to_load_from_cache(name, archive.name + ".nemo")
                if not isinstance(local, str):
                    return False
                archive = Path(local)
            if archive.suffix != ".nemo" or not present(archive):
                return False
            backend._offline_archive = str(archive)
        else:
            return False
    except (OSError, ValueError, ImportError):
        return False
    backend._installed_only = True
    return True


def _offline_asr_repo(backend_id: str | None = None) -> str | None:
    """The HF repo the active *offline* (dub/batch) ASR backend would download
    on first load, or None when the selection can't be preflighted (FunASR /
    NeMo / OpenAI-compat are explicit opt-ins — stay out of the
    way there). ``backend_id`` pins the check to a specific backend — the
    fallback loop in :func:`load_active_asr_backend` passes the candidate it
    is actually about to load, which can differ from ``active_backend_id()``
    when a preloaded ``asr_pipe`` steers selection (Greptile review, #1198)."""
    bid = backend_id or active_backend_id()
    if bid == "whisperx":
        return _configured_fw_source(_load_model_id(bid))
    if bid == "faster-whisper":
        return _configured_fw_source(_load_model_id(bid))
    if bid == "faster-whisper-isolated":
        # Mirror the sidecar's own resolution (_asr_sidecar/main.py):
        # ASR_MODEL_FW is a sidecar-only override, otherwise the shared
        # ASR_MODEL_FASTER selection applies — so the preflight can never
        # download a different repo than the sidecar will load.
        return _configured_fw_source(
            os.environ.get("ASR_MODEL_FW")
            or faster_whisper_model_id()
            or _FASTER_WHISPER_DEFAULT
        )
    if bid == "mlx-whisper":
        return _load_model_id(bid)
    if bid == "parakeet-mlx":
        return os.environ.get("ASR_MODEL_PARAKEET_MLX", _PARAKEET_MLX_DEFAULT)
    if bid == "sherpa-onnx-asr":
        # The offline sherpa backend loads the configured dictation model
        # (same resolution as SherpaDictationBackend.__init__ with no args).
        # Unknown/none → fail open.
        try:
            from services import sherpa_dictation as _sd
            spec = _sd.get_spec(sherpa_engine_model_id())
            return spec.repo_id if spec is not None else None
        except Exception:  # noqa: BLE001 — preflight must stay best-effort
            return None
    if bid == "pytorch-whisper":
        return os.environ.get("OMNIVOICE_PYTORCH_ASR_MODEL", _PYTORCH_ASR_DEFAULT)
    if bid == "moonshine":
        name = os.environ.get("ASR_MODEL_MOONSHINE") or "moonshine/base"
        # Nothing to download for a folder of the user's own, or while an ONNX
        # setup of theirs does the work.
        return None if _moonshine_onnx_folder(name) else _licence_repo(name)
    if bid == "cohere-transcribe":
        # Same resolution the backend hands its sidecar (extra_spawn_env),
        # so the preflight can never name a repo the child will not load.
        return cohere_transcribe_model_id()
    if bid == "whisper-cpp":
        # The physical target decides the repository: a cached model is a
        # symlink into a content-addressed blob, and the repository holding
        # those bytes is the one whose terms apply. The logical checkpoint
        # name stays with the resolver for capability checks.
        from engines.whisper_cpp.bootstrap import resolve_model_target
        target = resolve_model_target()
        return _licence_repo(str(target)) if target is not None else None
    return None


def _capture_whisper_repo() -> str | None:
    """The HF repo :func:`get_capture_asr_backend`'s non-sherpa fallback chain
    would download — same order, but WITHOUT constructing a backend. ``None``
    means the selection can't be preflighted (the caller fails open)."""
    # Mirrors the picker's parakeet-mlx step exactly (availability + installed
    # weights + the language gate): because that step is gated on the weights
    # being installed, when it wins the preflight is trivially satisfied
    # (installed state is what the gate checked).
    if _capture_prefers_parakeet():
        return os.environ.get("ASR_MODEL_PARAKEET_MLX", _PARAKEET_MLX_DEFAULT)
    ok, _ = MLXWhisperBackend.is_available()
    if ok:
        return _capture_whisper_pick("mlx-whisper")[1]
    # Mirrors the picker's ROCm/HIP step: stock CTranslate2 has no GPU path
    # there (#1529), so the preflight must name the torch-native repo the
    # picker will actually load (#4317) instead of the CTranslate2 one.
    rocm_pick = _rocm_capture_gpu_pick()
    if rocm_pick is not None:
        return rocm_pick
    pytorch_model = _rocm_capture_pytorch_model()
    ok, _ = FasterWhisperBackend.is_available()
    if ok:
        # An unrecognized-but-valid alias (a name faster_whisper itself can
        # resolve but our alias table doesn't know) yields None here — FAIL
        # OPEN rather than coerce to the default repo and demand a download
        # of a model the user never picked.
        return _configured_fw_source(_capture_whisper_pick("faster-whisper")[1])
    # Last resort: on a ROCm host the picker's PyTorch fallback loads the ROCm
    # checkpoint, so the preflight has to name that one instead of the default.
    if _rocm_torch():
        return pytorch_model
    return os.environ.get("OMNIVOICE_PYTORCH_ASR_MODEL", _PYTORCH_ASR_DEFAULT)


def _recommended_asr_model(
    purpose: str, missing_repo: str | None, *, prefer_sherpa: bool = True,
    excluded_sherpa_model_id: str | None = None,
) -> dict | None:
    """The catalog entry to offer in the download CTA.

    Offline: the missing repo itself when it's in the catalog (guarantees
    download → retry succeeds), else the first curated + host-supported
    non-sherpa ASR pick. Dictation: the curated sherpa dictation entry (the
    payload's ``dictation_id`` lets the client also set ``dictation.model_id``
    so a retry picks it up); when sherpa-onnx isn't importable the Whisper
    fallback repo is recommended instead.
    """
    from api.routers.setup.models import KNOWN_MODELS, _model_curated, _model_supported
    from services.model_catalogue import model_key

    def _shape(m: dict) -> dict:
        rec = {"repo_id": model_key(m), "label": m["label"], "size_gb": m["size_gb"]}
        if m.get("dictation_id"):
            rec["dictation_id"] = m["dictation_id"]
        return rec

    by_id = {model_key(m): m for m in KNOWN_MODELS}
    exact = by_id.get(missing_repo) if missing_repo else None

    def _eligible(m: dict, *, sherpa: bool) -> bool:
        if bool(m.get("dictation_id")) != sherpa:
            return False
        if sherpa and m.get("dictation_id") == excluded_sherpa_model_id:
            return False
        if m.get("engine") == "transcribe-cpp":
            from services.speech_gguf import executable
            if not executable().is_file():
                return False
        return _model_supported(m)

    if purpose != "dictation":
        if exact is not None and _model_supported(exact):
            return _shape(exact)
        prefer_sherpa = False

    if purpose == "dictation" and prefer_sherpa:
        ok, _ = SherpaDictationBackend.is_available()
        if ok:
            if exact is not None and _eligible(exact, sherpa=True):
                return _shape(exact)
            for m in KNOWN_MODELS:
                if (m.get("role") == "ASR" and _eligible(m, sherpa=True)
                        and _model_curated(m)):
                    return _shape(m)

    # No usable Sherpa recommendation remains (runtime unavailable, explicit
    # fallback probe, or the sole curated entry is the demoted model). Offer
    # the exact capture fallback so download → retry cannot loop.
    if exact is not None and _eligible(exact, sherpa=False):
        return _shape(exact)
    for m in KNOWN_MODELS:
        if m.get("role") != "ASR":
            continue
        if _eligible(m, sherpa=False) and _model_curated(m):
            return _shape(m)
    return None


#: Repos confirmed installed this session (positive-only memo). Installs only
#: ADD models, so the memo is dropped explicitly when the catalogue cache is
#: busted by an install or delete instead of on every call: dictation utterances
#: and generates then stop paying a full ``scan_cache_dir`` walk once a repo has
#: been confirmed. Test fixtures that stub ``is_cached`` clear this between
#: tests.
_INSTALLED_REPO_MEMO: set[str] = set()
#: Guards the memo against an install/delete that races a disk probe. The
#: generation is read before the probe and compared inside the lock, so a clear
#: that lands mid-probe cannot be undone by the add that follows it.
_INSTALLED_MEMO_LOCK = threading.Lock()
_INSTALLED_MEMO_GENERATION = 0


def invalidate_installed_memo() -> None:
    """Drop the positive-only installed memo after an install or delete.

    Without this, a checkpoint deleted mid-session keeps answering "installed",
    and any engine pick that trusts the answer would select a model that is no
    longer on disk. Registered with the catalogue cache that owns the state, so
    install and delete bust it without this module being imported by the router.
    """
    global _INSTALLED_MEMO_GENERATION

    with _INSTALLED_MEMO_LOCK:
        _INSTALLED_MEMO_GENERATION += 1
        _INSTALLED_REPO_MEMO.clear()


def _repo_installed(repo: str, *, refresh: bool = False) -> bool:
    """``is_cached`` + ``cache_is_complete`` with a positive-only session memo.

    Installed state comes from the same HF-cache helpers the model store uses,
    so the answer matches the Model Catalogue → Models install badges."""
    if not refresh and repo in _INSTALLED_REPO_MEMO:
        return True
    from api.routers.setup.models import (
        cache_is_complete,
        get_model_catalog,
        is_cached,
        register_invalidation_hook,
    )

    # Idempotent, and the dependency runs services → api only, never back.
    register_invalidation_hook(invalidate_installed_memo)
    generation = _INSTALLED_MEMO_GENERATION
    meta = get_model_catalog().get(repo) or {"repo_id": repo}
    if meta.get("engine") == "tinyasr":
        from services.sherpa_dictation import get_spec, is_installed
        spec = get_spec(repo)
        return bool(spec and is_installed(spec))
    if is_cached(repo) and cache_is_complete(meta):
        with _INSTALLED_MEMO_LOCK:
            # Same lock as the clear, so an invalidation cannot interleave
            # between this comparison and the insertion.
            if generation == _INSTALLED_MEMO_GENERATION:
                _INSTALLED_REPO_MEMO.add(repo)
        return True
    return False


def asr_model_missing_error(*, purpose: str = "transcribe",
                            sherpa_model_id: str | None = None,
                            backend_id: str | None = None,
                            skip_sherpa: bool = False,
                            require_installed: bool = False) -> dict | None:
    """None when the active ASR selection can transcribe without downloading
    anything; otherwise the typed ``{"error": "asr_model_missing", ...}``
    payload for a 409 / SSE / WS error with a download CTA.

    ``purpose="dictation"`` mirrors the capture selection order (sherpa pref →
    parakeet-mlx → MLX turbo → faster-whisper → pytorch); anything else uses
    the offline dub/batch selection (:func:`active_backend_id`).
    ``sherpa_model_id`` lets the live-dictation WS pass its per-session
    ``?model=`` override. Installed state comes from the same HF-cache helpers
    the model store uses (see :func:`_repo_installed`), so the answer matches
    the Model Catalogue's install badges.
    ``skip_sherpa`` probes only the non-Sherpa capture fallback; silent-model
    recovery uses it before deciding whether persistent demotion is warranted.
    ``require_installed`` makes unknown/custom selections fail closed for that
    recovery path so it can never turn the normal fail-open policy into an
    implicit model download.

    FAIL-OPEN rule: a repo the model catalog doesn't know (a custom
    ``ASR_MODEL_*`` pin, pytorch-whisper's default repo, an unrecognized
    alias) returns None — the download CTA can only install catalog entries,
    so a payload here would trap the user in an un-installable CTA loop; the
    previous auto-download behaviour is the honest fallback. Never raises —
    a broken preflight must degrade to the old behaviour, not block ASR.

    While the user has speech to text turned off, every purpose gets the
    ``asr_disabled`` payload instead (#4959).
    """
    disabled = asr_disabled_payload()
    if disabled is not None:
        return disabled
    try:
        if require_installed and purpose != "dictation":
            bid = backend_id or active_backend_id()
            if bid in _OPTIONAL_LOCAL_ASR:
                cls = _REGISTRY[bid]
                if cls.is_available()[0] and _bind_installed_asr(cls()):
                    return None
                return _manual_asr_missing(bid)
        if purpose != "dictation" and (backend_id or active_backend_id()) == "whisper-cpp":
            from engines.whisper_cpp.bootstrap import resolve_model
            if resolve_model() is not None:
                return None
            return {"error": ASR_MODEL_MISSING, "missing_repo_id": "whisper-cpp-local-model",
                    "reason": "manual_install", "recommended": None}
        prefer_sherpa_recommendation = not skip_sherpa
        excluded_sherpa_model_id = None
        if purpose == "dictation":
            sid = None if skip_sherpa else (sherpa_model_id or dictation_model_id())
            if sid:
                ok, _ = SherpaDictationBackend.is_available()
                if ok:
                    from services import sherpa_dictation as _sd
                    spec = _sd.get_spec(sid)
                    # A recognizer observed returning silence must follow the
                    # same capture fallback as execution, even when the
                    # frontend keeps sending its persisted `?model=` value.
                    if spec is not None:
                        if _sd.is_demoted(spec.id):
                            excluded_sherpa_model_id = spec.id
                        else:
                            if _sd.is_installed(spec):
                                return None
                            return {
                                "error": ASR_MODEL_MISSING,
                                "missing_repo_id": spec.repo_id,
                                "recommended": _recommended_asr_model(
                                    purpose, spec.repo_id,
                                ),
                            }
            repo = _capture_whisper_repo()
        else:
            repo = _offline_asr_repo(backend_id)
        if repo is None:
            if require_installed:
                return {
                    "error": ASR_MODEL_MISSING,
                    "missing_repo_id": "unresolved-capture-fallback",
                    "recommended": None,
                }
            return None  # explicit opt-in engine — can't (and shouldn't) preflight
        if _holds_local_weights(repo):
            return None  # weights the user supplied: loaded from there, never downloaded
        from api.routers.setup.models import get_model_catalog
        if require_installed:
            if os.path.isabs(repo) or os.path.isdir(repo):
                # A configured folder without usable weights. The payload goes to
                # API clients, so it never names a path on this computer.
                return {
                    "error": ASR_MODEL_MISSING,
                    "missing_repo_id": "unverified-local-model",
                    "reason": "verification_failed",
                    "recommended": None,
                }
            if _repo_installed(repo, refresh=True):
                return None
            return {
                "error": ASR_MODEL_MISSING,
                "missing_repo_id": repo,
                "recommended": _recommended_asr_model(
                    purpose, repo,
                    prefer_sherpa=prefer_sherpa_recommendation,
                    excluded_sherpa_model_id=excluded_sherpa_model_id,
                ),
            }
        # pytorch-whisper's own default repo is catalogued since #4335 (the ROCm
        # 4 GB pick) but stays fail-open here, as before: the CTA is not offered
        # for an engine default the user never chose.
        if repo == _PYTORCH_ASR_DEFAULT:
            return None
        if get_model_catalog().get(repo) is None:
            return None  # not installable from the CTA — fail open (see docstring)
        if _repo_installed(repo):
            return None
        return {
            "error": ASR_MODEL_MISSING,
            "missing_repo_id": repo,
            "recommended": _recommended_asr_model(
                purpose, repo,
                prefer_sherpa=prefer_sherpa_recommendation,
                excluded_sherpa_model_id=excluded_sherpa_model_id,
            ),
        }
    except Exception:  # noqa: BLE001 — preflight is best-effort, never a blocker
        if require_installed:
            logger.warning("ASR install preflight failed; refusing implicit download", exc_info=True)
            return {
                "error": ASR_MODEL_MISSING,
                "missing_repo_id": "unverified-local-model",
                "reason": "verification_failed",
                "recommended": None,
            }
        logger.warning("ASR install preflight failed — proceeding without it",
                       exc_info=True)
        return None


def asr_model_missing_detail(payload: dict) -> str:
    """Human-readable (English) fallback message for the typed payload —
    what legacy clients / logs see; the frontend renders its own i18n copy."""
    if payload.get("error") == ASR_DISABLED:
        return ("Speech to text is turned off. Turn it on in VoiceStudio on your computer: "
                "Settings > Models > Speech to text.")
    if payload.get("reason") == "manual_install":
        if payload.get("missing_repo_id") in _OPTIONAL_LOCAL_ASR:
            return f"Configure local {payload['missing_repo_id']} weights in speech recognition setup."
        return ("whisper.cpp needs a local GGML model. Set OMNIVOICE_WHISPER_CPP_MODEL "
                "to its file path; see the whisper.cpp setup guide in README.md.")
    if payload.get("reason") == "verification_failed":
        return ("Could not verify the local speech-to-text model. "
                "Check Settings > Logs > Backend, then retry. No model was downloaded.")
    rec = payload.get("recommended") or {}
    if rec.get("label"):
        return (
            "No speech-to-text model is installed. Download "
            f"{rec['label']} ({rec['size_gb']} GB) from the engine's Weights list in Model Catalogue, "
            "then retry."
        )
    return ("No speech-to-text model is installed. Download one from "
            "the engine's Weights list in Model Catalogue, then retry.")
