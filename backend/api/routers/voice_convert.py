"""Speech-to-speech voice changer — Studio's Convert method (POST /convert).

The user drops (or records) a source clip, picks an existing voice profile,
and gets the same words back in that profile's voice: the active ASR backend
transcribes the clip (no word timestamps — the text is all we need), the
active TTS engine re-synthesizes it conditioned on the profile's reference
audio, and — by default — the take is pitch-preservingly time-stretched
(ffmpeg atempo, clamped to one well-behaved 0.5–2.0 stage) so it lands near
the source clip's duration.

With ``keep_delivery`` on ("Keep my delivery", #3421) none of that runs:
the recording itself goes to an engine that converts speech to speech
(``services.voice_conversion``), so the speaker's timing, rhythm and
intonation are kept and only the voice changes.

Deliberately reuses the /generate choke points instead of re-deriving them:

* profile row → conditioning via ``generation._resolve_profile_conditioning``
  (lock wins, ``kind`` authoritative, #533 language fill),
* engine resolution via ``services.tts_backend.resolve_generation_backend``
  (never a silent OmniVoice fallback; ``require_cloning=True`` refuses
  clone-less engines with the actionable switch-engine message),
* synthesis via ``generation._run_backend_inference`` on the guarded GPU
  pool (#730 bound + reset; busy/timeout → retryable 503),
* provenance + persistence via ``services.watermark.mark_synthetic_async``
  and ``generation._finalize_generation`` (watermark → WAV in OUTPUTS_DIR →
  history row → retention prune), marked AFTER the stretch so the take users
  keep carries exactly one whole-take mark.

Local-first: no network calls; ASR-model-less installs get the same typed
409 download CTA as /transcribe; a backend mid-shutdown surfaces the global
503 ``[shutting_down]`` (ModelLoadInterruptedByShutdown → main.py handler).
Reachability matches /generate: loopback bind by default, with the shared
network-share PIN / API-key middleware gating any non-loopback exposure.
"""
from __future__ import annotations

import asyncio
import functools
import inspect
import io
import logging
import os
import shutil
import tempfile
import time
import wave

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from api.dependencies import consumer_generation, require_consumer_reads_admin_writes
from core.path_security import upload_suffix

router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])
logger = logging.getLogger("omnivoice.convert")

#: ffmpeg's atempo filter is well-behaved in [0.5, 2.0] per stage. Convert
#: clamps to ONE stage by design: needing more than 2× either way means the
#: synthesized speech differs so much from the source that "matching" it
#: would produce chipmunk/slow-motion artifacts worse than the mismatch.
ATEMPO_MIN = 0.5
ATEMPO_MAX = 2.0

#: Within this relative tolerance the durations already match — stretching
#: would resample the whole take for an inaudible gain.
_MATCH_TOLERANCE = 0.02

#: Convert clips are short conversational inputs, not long-form media. Stream
#: them to disk in bounded chunks so a network-share client cannot make the
#: backend materialize an arbitrarily large multipart upload in memory.
_MAX_SOURCE_AUDIO_BYTES = 64 * 1024 * 1024
#: A video swap (#3750) streams the same way, with room for a real video.
_MAX_SOURCE_VIDEO_BYTES = 4 * 1024 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 1024 * 1024


async def _copy_source_upload(audio: UploadFile, destination, *, video: bool = False) -> int:
    """Stream ``audio`` into ``destination`` with the Convert upload cap."""
    limit = _MAX_SOURCE_VIDEO_BYTES if video else _MAX_SOURCE_AUDIO_BYTES
    total = 0
    while True:
        chunk = await audio.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            return total
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=(
                    "Source video is too large (maximum 4 GB)."
                    if video else "Source audio is too large (maximum 64 MB)."
                ),
            )
        destination.write(chunk)


def _clamped_tempo_ratio(tts_duration_s: float, source_duration_s: float) -> "float | None":
    """The atempo ratio that fits the take into the source duration, or None.

    ratio > 1 speeds the take up (it came out longer than the source),
    ratio < 1 slows it down. Clamped to a single atempo stage's [0.5, 2.0];
    None when either duration is unusable or they already match.
    """
    if not source_duration_s or source_duration_s <= 0:
        return None
    if not tts_duration_s or tts_duration_s <= 0:
        return None
    ratio = tts_duration_s / source_duration_s
    if abs(ratio - 1.0) <= _MATCH_TOLERANCE:
        return None
    return min(ATEMPO_MAX, max(ATEMPO_MIN, ratio))


async def _match_source_duration(audio_tensor, sample_rate: int, source_duration_s: float):
    """Best-effort pitch-preserving stretch of the take toward the source
    clip's duration. Returns the input unchanged when no stretch is needed
    or ffmpeg fails — a duration mismatch is better than a failed convert."""
    n_samples = int(audio_tensor.shape[-1])
    ratio = _clamped_tempo_ratio(n_samples / sample_rate, source_duration_s)
    if ratio is None:
        return audio_tensor
    target_samples = max(1, int(round(n_samples / ratio)))
    from services.ffmpeg_utils import _pitch_preserving_stretch
    try:
        return await _pitch_preserving_stretch(audio_tensor, target_samples, sample_rate)
    except Exception as e:  # noqa: BLE001 — stretch is opt-in polish, never fatal
        logger.warning("duration match skipped — atempo stretch failed: %s", e)
        return audio_tensor


# Whisper's own language table (code -> name), plus the aliases the language
# picker uses. Kept here (not text_normalization's number-formatting table,
# which only knows a few dozen languages) so every Whisper-supported pick pins.
_WHISPER_LANGUAGES = {
    "en": "english", "zh": "chinese", "de": "german", "es": "spanish", "ru": "russian",
    "ko": "korean", "fr": "french", "ja": "japanese", "pt": "portuguese", "tr": "turkish",
    "pl": "polish", "ca": "catalan", "nl": "dutch", "ar": "arabic", "sv": "swedish",
    "it": "italian", "id": "indonesian", "hi": "hindi", "fi": "finnish", "vi": "vietnamese",
    "he": "hebrew", "uk": "ukrainian", "el": "greek", "ms": "malay", "cs": "czech",
    "ro": "romanian", "da": "danish", "hu": "hungarian", "ta": "tamil", "no": "norwegian",
    "th": "thai", "ur": "urdu", "hr": "croatian", "bg": "bulgarian", "lt": "lithuanian",
    "la": "latin", "mi": "maori", "ml": "malayalam", "cy": "welsh", "sk": "slovak",
    "te": "telugu", "fa": "persian", "lv": "latvian", "bn": "bengali", "sr": "serbian",
    "az": "azerbaijani", "sl": "slovenian", "kn": "kannada", "et": "estonian",
    "mk": "macedonian", "br": "breton", "eu": "basque", "is": "icelandic", "hy": "armenian",
    "ne": "nepali", "mn": "mongolian", "bs": "bosnian", "kk": "kazakh", "sq": "albanian",
    "sw": "swahili", "gl": "galician", "mr": "marathi", "pa": "punjabi", "si": "sinhala",
    "km": "khmer", "sn": "shona", "yo": "yoruba", "so": "somali", "af": "afrikaans",
    "oc": "occitan", "ka": "georgian", "be": "belarusian", "tg": "tajik", "sd": "sindhi",
    "gu": "gujarati", "am": "amharic", "yi": "yiddish", "lo": "lao", "uz": "uzbek",
    "fo": "faroese", "ht": "haitian creole", "ps": "pashto", "tk": "turkmen",
    "nn": "nynorsk", "mt": "maltese", "sa": "sanskrit", "lb": "luxembourgish",
    "my": "myanmar", "bo": "tibetan", "tl": "tagalog", "mg": "malagasy", "as": "assamese",
    "tt": "tatar", "haw": "hawaiian", "ln": "lingala", "ha": "hausa", "ba": "bashkir",
    "jw": "javanese", "su": "sundanese", "yue": "cantonese",
}
_WHISPER_NAME_TO_CODE = {name: code for code, name in _WHISPER_LANGUAGES.items()} | {
    "burmese": "my", "valencian": "ca", "flemish": "nl", "haitian": "ht",
    "letzeburgesch": "lb", "pushto": "ps", "panjabi": "pa", "moldavian": "ro",
    "moldovan": "ro", "sinhalese": "si", "castilian": "es", "mandarin": "zh",
    "filipino": "tl", "farsi": "fa",
    # Names the Electron language picker uses for these Whisper languages.
    "standard arabic": "ar", "norwegian bokmål": "no", "norwegian nynorsk": "nn",
    "plateau malagasy": "mg", "jv": "jw", "nb": "no",
}


def _whisper_language(language: "str | None") -> "str | None":
    """Language name (picker/profile) or ISO code -> Whisper code.

    ``None`` for blank/"Auto"/not a Whisper language, which keeps Whisper's
    auto-detect.
    """
    s = str(language or "").strip().lower()
    if not s or s == "auto":
        return None
    if s in _WHISPER_NAME_TO_CODE:
        return _WHISPER_NAME_TO_CODE[s]
    return s if s in _WHISPER_LANGUAGES else None


def _is_auto(language: "str | None") -> bool:
    return str(language or "").strip().lower() in ("", "auto")


async def _transcribe_source(
    tmp_path: str, *, source_lease=None, language: "str | None" = None,
) -> dict:
    """Active-ASR transcription of the uploaded clip (no word timestamps).

    Mirrors POST /transcribe: typed 409 + download CTA before any backend
    is constructed (never a silent multi-GB auto-download), the guarded GPU
    pool dispatch (#730), 504 on timeout, and the same 409 when the loader
    degrades onto an engine with no weights on disk (#1185).
    """
    from services.asr_backend import (
        ASRModelMissingError,
        ASRTimeoutError,
        asr_model_missing_detail,
        asr_model_missing_error,
        run_transcribe_guarded,
    )

    missing = await asyncio.to_thread(asr_model_missing_error, purpose="transcribe")
    if missing is not None:
        raise HTTPException(
            status_code=409,
            detail={**missing, "message": asr_model_missing_detail(missing)},
        )

    def _run():
        # `load_*`, not `get_*`: the loader runs ensure_loaded() and degrades
        # past an engine whose deep import chain is broken (#1185).
        from services.asr_backend import load_active_asr_backend
        backend = load_active_asr_backend(warm=True)
        kwargs = {"word_timestamps": False}
        code = _whisper_language(language)
        # Pin the spoken language: auto-detect on short clips misreads e.g.
        # Armenian as Russian. Backends without a ``language`` option keep
        # auto-detecting.
        if code and "language" in inspect.signature(backend.transcribe).parameters:
            kwargs["language"] = code
        return backend.transcribe(tmp_path, **kwargs)

    from services.model_manager import _gpu_pool
    release = source_lease.acquire() if source_lease is not None else None
    abandoned = False
    try:
        return await run_transcribe_guarded(
            _gpu_pool,
            _run,
            what="Voice convert",
            audio_path=tmp_path,
            on_abandon=release,
        )
    except asyncio.CancelledError:
        # The guard now owns the lease token until the native worker drains.
        abandoned = True
        raise
    except ASRTimeoutError as e:
        abandoned = True
        logger.warning("Convert transcription timed out: %s", e)
        raise HTTPException(status_code=504, detail=str(e))
    except ASRModelMissingError as e:
        raise HTTPException(
            status_code=409,
            detail={**e.payload, "message": asr_model_missing_detail(e.payload)},
        )
    finally:
        if release is not None and not abandoned:
            release()


async def _convert_keeping_delivery(
    row, profile_id: str, source_path: str, *, video: bool = False, preview: bool = False,
) -> dict | Response:
    """"Keep my delivery" (#3421): speech-to-speech, no transcribe/re-speak.

    Runs on the active engine when it converts speech itself, else on an
    installed engine that does (CosyVoice 3). The take keeps the source
    timing, so ``match_duration`` does not apply. With ``video`` (#3750) the
    source is a video: its voice is swapped and the picture kept.
    """
    from api.routers.generation import (
        _finalize_generation,
        _generate_timeout_s,
        _resolve_profile_conditioning,
    )
    from core.device_caps import detect_host_caps
    from services.engine_routing import runtime_compute_profile_async
    from services.model_manager import (
        GpuJobTimeoutError,
        GpuPoolBusyError,
        run_on_gpu_pool_guarded,
    )
    from services.voice_conversion import (
        CHARS_PER_SECOND,
        convert_recording,
        resolve_voice_conversion_backend,
    )

    try:
        backend = await resolve_voice_conversion_backend()
    except LookupError as e:
        raise HTTPException(
            status_code=409,
            detail={"error": "voice_conversion_engine_missing", "message": str(e)},
        ) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    cond = _resolve_profile_conditioning(row, engine_id=backend.id)
    if not cond["ref_audio_path"]:
        raise HTTPException(
            status_code=400,
            detail=(
                "This voice has no reference recording to convert into. Pick a "
                "cloned voice, or a designed voice with a saved sample."
            ),
        )
    compute_profile = await runtime_compute_profile_async(backend, detect_host_caps())

    async def _run(job, seconds: float):
        # Budgeted like a synthesis of that much speech.
        return await run_on_gpu_pool_guarded(
            job, what="Voice convert",
            timeout=_generate_timeout_s(
                "x" * max(1, int(seconds * CHARS_PER_SECOND)),
                engine=backend,
                execution_device=compute_profile["effective_device"],
                min_vram_gb=compute_profile["min_vram_gb"],
                hardware_family=compute_profile.get("runtime_hardware_family"),
                vram_gb=compute_profile.get("runtime_vram_gb"),
            ),
            min_vram_gb=compute_profile["min_vram_gb"],
        )

    used_seed = cond["seed"]
    if used_seed is None:
        import random
        used_seed = random.randint(0, 2**31 - 1)
    start_time = time.time()
    workdir = tempfile.mkdtemp(prefix="vs-swap-") if video else None
    try:
        if video:
            from services.video_voice_swap import swap_video_voice
            from services.watermark import mark_synthetic_async

            async def _mark(tensor, sr):
                return await mark_synthetic_async(tensor, sr, context="convert.finalize")

            swap = await swap_video_voice(
                backend, source_path, cond["ref_audio_path"], workdir,
                seed=used_seed, run_job=_run, mark=_mark,
            )
            return await asyncio.to_thread(_publish_video_swap, swap, backend.id, start_time)
        audio_tensor = await convert_recording(
            backend, source_path, cond["ref_audio_path"],
            seed=used_seed, run_job=_run,
        )
    except GpuPoolBusyError as e:
        raise HTTPException(
            status_code=503, detail=str(e),
            headers={"Retry-After": str(e.retry_after), "X-OmniVoice-Retryable": "true"},
        ) from e
    except GpuJobTimeoutError as e:
        raise HTTPException(
            status_code=503, detail=str(e),
            headers={"Retry-After": "30", "X-OmniVoice-Retryable": "true"},
        ) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    finally:
        if workdir:
            shutil.rmtree(workdir, ignore_errors=True)
    sample_rate = backend.sample_rate

    from services.watermark import mark_synthetic_async
    audio_tensor = await mark_synthetic_async(
        audio_tensor, sample_rate, context="convert.finalize",
    )
    if preview:
        from services.audio_io import pcm16_mono

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, sample_rate, 0, "NONE", ""))
            wav.writeframes(pcm16_mono(audio_tensor).numpy().astype("<i2").tobytes())
        return Response(buf.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})
    _, meta = await _finalize_generation(
        audio_tensor, sample_rate, text="", history_mode="convert",
        ref_audio_path=cond["ref_audio_path"], language=cond["language"],
        instruct=None, resolved_profile_id=profile_id,
        used_seed=used_seed, start_time=start_time,
        already_marked=True,
    )
    return {
        "id": meta["id"],
        "audio_url": f"/audio/{meta['filename']}",
        "text": "",
        "duration_s": meta["duration"],
        "gen_time_s": meta["gen_time"],
        "engine": backend.id,
    }


_SWAP_NOTE_MESSAGES = {
    "no_separation": (
        "No background separation was available, so the whole soundtrack was "
        "converted, background included."
    ),
    "no_background": (
        "The background could not be mixed back in, so the result has the "
        "converted voice only."
    ),
    "audio_only": (
        "The video could not be rebuilt with the new voice, so here is the "
        "converted audio instead. Your original file is untouched."
    ),
}


#: Newest video-swap takes kept in OUTPUTS_DIR; they have no History row, so
#: nothing else would ever delete them.
_KEEP_VIDEO_SWAPS = 10


def _prune_video_swaps(outputs_dir: str, keep: int = _KEEP_VIDEO_SWAPS) -> None:
    import glob

    takes: dict = {}
    for path in glob.glob(os.path.join(outputs_dir, "voiceswap-*")):
        try:
            takes.setdefault(os.path.splitext(path)[0], []).append((os.path.getmtime(path), path))
        except OSError:
            pass
    for _, files in sorted(takes.items(), key=lambda kv: max(m for m, _p in kv[1]), reverse=True)[keep:]:
        for _m, path in files:
            try:
                os.unlink(path)
            except OSError:
                pass


def _publish_video_swap(swap, engine_id: str, start_time: float) -> dict:
    """Move a finished swap from its scratch folder into OUTPUTS_DIR."""
    import soundfile as sf
    import uuid
    from core.config import OUTPUTS_DIR

    take = uuid.uuid4().hex[:12]
    audio_name = f"voiceswap-{take}.wav"
    shutil.copy2(swap.audio_path, os.path.join(OUTPUTS_DIR, audio_name))
    result = {
        "id": take,
        "audio_url": f"/audio/{audio_name}",
        "text": "",
        "duration_s": round(float(sf.info(swap.audio_path).duration), 2),
        "gen_time_s": round(time.time() - start_time, 2),
        "engine": engine_id,
        "video_url": None,
        "notes": list(swap.notes),
        "message": " ".join(_SWAP_NOTE_MESSAGES[n] for n in swap.notes if n in _SWAP_NOTE_MESSAGES),
    }
    if swap.video_path:
        video_name = f"voiceswap-{take}{os.path.splitext(swap.video_path)[1]}"
        shutil.copy2(swap.video_path, os.path.join(OUTPUTS_DIR, video_name))
        result["video_url"] = f"/audio/{video_name}"
    _prune_video_swaps(OUTPUTS_DIR)
    return result


@router.post("/convert/preview", response_class=Response,
             responses={200: {"content": {"audio/wav": {}}}})
@consumer_generation
async def preview_conversion(audio: UploadFile = File(...), profile_id: str = Form(...)):
    """Convert up to four seconds of 16 kHz mono PCM16LE without saving a take."""
    from core.db import db_conn

    limit = 4 * 16000 * 2
    pcm = await audio.read(limit + 1)
    if not pcm or len(pcm) > limit or len(pcm) % 2:
        raise HTTPException(422, "Invalid preview frame length")
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM voice_profiles WHERE id=?", (profile_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Voice profile unavailable")
    with tempfile.TemporaryDirectory(prefix="vs-mic-") as folder:
        path = os.path.join(folder, "source.wav")
        with wave.open(path, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(pcm)
        return await _convert_keeping_delivery(row, profile_id, path, preview=True)


@router.get("/convert/singing/status")
async def singing_conversion_status() -> dict[str, bool]:
    """Report whether the manually configured local RVC runtime is importable."""
    from services.rvc import singing_model_config

    try:
        await asyncio.to_thread(singing_model_config)
    except LookupError:
        return {"available": False}
    return {"available": True}


@router.post("/convert/singing")
@consumer_generation
async def singing_conversion(audio: UploadFile = File(...)) -> dict:
    """Convert an isolated vocal recording with the operator's installed RVC model."""
    import numpy as np
    from api.routers.generation import _finalize_generation, _generate_timeout_s
    from services.model_manager import GpuJobTimeoutError, GpuPoolBusyError, _rvc_pool, run_on_gpu_pool_guarded
    from services.rvc import convert_singing, singing_model_config
    from services.voice_conversion import CHARS_PER_SECOND, DECODE_SR, MAX_SOURCE_S, _write_wav, decode_mono
    from services.video_voice_swap import video_kind

    if video_kind(audio.filename) is not None:
        raise HTTPException(415, detail={
            "error": "singing_invalid_recording",
            "message": "Choose an audio recording of isolated singing vocals.",
        })

    try:
        cfg = await asyncio.to_thread(singing_model_config)
        start_time = time.time()
        with tempfile.TemporaryDirectory(prefix="vs-singing-upload-") as folder:
            path = os.path.join(folder, "source" + (upload_suffix(audio.filename, ".wav") or ".wav"))
            with open(path, "wb") as source:
                await _copy_source_upload(audio, source)
            try:
                samples = await decode_mono(path, DECODE_SR, max_s=MAX_SOURCE_S + 1)
            except ValueError as exc:
                raise HTTPException(422, detail={
                    "error": "singing_invalid_recording", "message": str(exc),
                }) from exc
        if samples.size > MAX_SOURCE_S * DECODE_SR:
            raise HTTPException(422, detail={
                "error": "singing_recording_too_long",
                "message": "The vocal recording is longer than 10 minutes. Convert it in parts.",
            })
        if samples.size == 0 or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 1e-4:
            raise HTTPException(422, detail={
                "error": "singing_invalid_recording",
                "message": "The vocal recording is silent or invalid.",
            })

        def _render():
            # The worker owns its files, even if the request is abandoned or times out.
            with tempfile.TemporaryDirectory(prefix="vs-singing-") as folder:
                source = os.path.join(folder, "vocals.wav")
                result = os.path.join(folder, "converted.wav")
                _write_wav(source, samples, DECODE_SR)
                return convert_singing(source, result, cfg)

        # RVC runs on CPU even on a host with a GPU.
        chars = max(1, int(samples.size / DECODE_SR * CHARS_PER_SECOND))
        waveform, sr = await run_on_gpu_pool_guarded(
            _render, what="Singing conversion", executor=_rvc_pool, queue_timeout=1.0,
            timeout=_generate_timeout_s("x" * chars, execution_device="cpu"),
        )
    except HTTPException as exc:
        if exc.status_code != 413:
            raise
        raise HTTPException(413, detail={
            "error": "singing_upload_too_large", "message": exc.detail,
        }) from exc
    except LookupError as exc:
        raise HTTPException(409, detail={
            "error": "singing_setup_unavailable", "message": str(exc),
        }) from exc
    except ValueError as exc:
        raise HTTPException(422, detail={
            "error": "singing_conversion_failed", "message": str(exc),
        }) from exc
    except GpuPoolBusyError as exc:
        raise HTTPException(
            503, detail={
                "error": "singing_rvc_busy",
                "message": "RVC is still processing another recording. Try again shortly.",
            },
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except GpuJobTimeoutError as exc:
        raise HTTPException(
            503, detail={
                "error": "singing_conversion_timeout",
                "message": "Singing conversion timed out. Wait before retrying or try a shorter recording.",
            },
            headers={"Retry-After": "30"},
        ) from exc

    _, meta = await _finalize_generation(
        waveform, sr, text="", history_mode="convert", ref_audio_path=None,
        language=None, instruct=None, resolved_profile_id=None,
        used_seed=None, start_time=start_time, engine_id="rvc",
    )
    return {"id": meta["id"], "audio_url": f"/audio/{meta['filename']}", "text": "",
            "duration_s": meta["duration"], "gen_time_s": meta["gen_time"], "engine": "rvc"}


@router.post("/convert")
@consumer_generation
async def convert_speech(
    audio: UploadFile = File(...),
    profile_id: str = Form(...),
    match_duration: bool = Form(True),
    language: str = Form(""),
    keep_delivery: bool = Form(False),
):
    """Convert a spoken clip into an existing voice profile's voice.

    Multipart form: ``audio`` (the source clip), ``profile_id`` (an existing
    voice profile), optional ``match_duration`` (default on — atempo the take
    toward the source clip's length, clamped to 0.5–2.0×), optional
    ``keep_delivery`` (default off — convert the recording itself so the
    speaker's timing, rhythm and intonation are kept, #3421; no transcript).
    An MP4/MOV/M4V/MKV upload (#3750) always runs that path on the video's
    soundtrack and returns ``video_url`` (picture stream-copied, background
    kept when Demucs is installed) plus ``notes``/``message`` for any fallback
    taken; other video containers get a 415.

    Returns JSON ``{audio_url, text, duration_s, id}`` — the take is saved to
    OUTPUTS_DIR and served from the ``/audio`` mount like every other take.
    """
    from core.db import db_conn
    from api.routers.generation import _resolve_profile_conditioning, _TempReferenceLease

    # ── Profile first: strict 404, unlike /generate's silent skip — Convert
    # has no meaning without a target voice.
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM voice_profiles WHERE id=?", (profile_id,)
        ).fetchone()
    if not row:
        raise HTTPException(
            status_code=404,
            detail="That voice profile doesn't exist. It may have been deleted from another tab.",
        )
    # Resolve conditioning after selecting the effective TTS engine so native
    # Voice Design recipes are interpreted consistently with /generate.

    # ── Save the upload before loading an engine. Every ASR backend (and
    # ffprobe) needs a file path; the bounded streaming copy rejects oversized
    # network-share requests without materializing them in process memory or
    # starting heavyweight model work.
    from services.video_voice_swap import unsupported_video_message, video_kind
    kind = video_kind(audio.filename)
    if kind == "unsupported":
        raise HTTPException(status_code=415, detail=unsupported_video_message(audio.filename))
    is_video = kind == "video"
    ext = upload_suffix(audio.filename, ".wav") or ".wav"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    source_lease = None
    try:
        try:
            await _copy_source_upload(audio, tmp, video=is_video)
        finally:
            tmp.close()
        source_lease = _TempReferenceLease(tmp.name)

        # A video is always a Keep my delivery swap: re-speaking its transcript
        # could not stay in sync with the picture (#3750).
        if keep_delivery or is_video:
            return await _convert_keeping_delivery(row, profile_id, tmp.name, video=is_video)

        # ── Engine gate before ASR/TTS work: the shared resolver refuses a
        # clone-less engine with the actionable switch-engine message (→ 400),
        # and a backend mid-shutdown raises ModelLoadInterruptedByShutdown out
        # of the model load → the global 503 [shutting_down] handler.
        from services.tts_backend import active_backend_id, resolve_generation_backend
        try:
            backend = await resolve_generation_backend(
                require_cloning=True, cloning_purpose="voice conversion",
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        cond = _resolve_profile_conditioning(row, engine_id=backend.id)
        # Spoken language of the SOURCE clip: the explicit pick, else (Auto) the
        # target profile's language (so Armenian speech isn't read as Russian).
        # A pick Whisper doesn't support keeps auto-detect rather than
        # silently switching to the profile's language.
        source_language = cond["language"] if _is_auto(language) else language
        result = await _transcribe_source(
            tmp.name, source_lease=source_lease, language=source_language,
        )

        segments = result.get("segments", [])
        text = result.get("text", "")
        if not text and segments:
            text = " ".join(s.get("text", "") for s in segments).strip()
        # Same final-text hygiene as /transcribe: strip Whisper hallucination
        # loops, then deterministic polish (leading capital + terminal
        # punctuation) so the TTS input reads as typed text.
        from services.refinement import collapse_repetitive_artifacts
        from services.text_polish import polish_text
        text = polish_text(collapse_repetitive_artifacts(text))
        if not text or not text.strip():
            raise HTTPException(
                status_code=422,
                detail=(
                    "No speech was recognized in the source clip, so there is "
                    "nothing to convert. Record or drop a clip with clear, "
                    "audible speech and try again."
                ),
            )

        # #308/#1032 parity with /generate: a clone profile saved without a
        # transcript conditions better when its reference clip is transcribed,
        # and that transcript is cached onto the row so it happens ONCE, not
        # per convert. Best-effort exactly like /generate — a timeout/failure
        # degrades to ref_text=None and the engine's own fallback. The ASR
        # model is already warm here (the source transcribe above just used it).
        if cond["ref_audio_path"] and not cond["ref_text"]:
            from api.routers.generation import (
                _generate_timeout_s,
                _persist_profile_ref_text,
            )
            from services.asr_backend import transcribe_reference
            from services.model_manager import run_on_gpu_pool_guarded
            try:
                cond["ref_text"] = await run_on_gpu_pool_guarded(
                    functools.partial(transcribe_reference, cond["ref_audio_path"]),
                    what="Reference transcribe",
                    timeout=_generate_timeout_s(""),
                )
            except TimeoutError as e:
                logger.warning(
                    "reference transcribe hung (%s); using engine ASR fallback", e,
                )
                cond["ref_text"] = None
            if cond["ref_text"] and cond["persist_ref_text"]:
                _persist_profile_ref_text(
                    profile_id, cond["ref_text"],
                    replace=cond.get("replace_ref_text"),
                    ref_audio_file=cond.get("ref_audio_file"),
                )

        # Source duration for the optional match: the container's own length
        # (ffprobe), falling back to the last ASR segment end. Best-effort —
        # None just skips the stretch.
        source_duration_s = None
        if match_duration:
            from services.ffmpeg_utils import probe_duration
            source_duration_s = await probe_duration(
                tmp.name, allowed_root=os.path.dirname(tmp.name),
            )
            if not source_duration_s and segments:
                source_duration_s = max((s.get("end", 0) or 0) for s in segments) or None

        # Use the shared speech-text ordering after ASR cleanup and language
        # resolution, scoped to the target saved voice.
        from services.pronunciation import prepare_speech_text, transcript_of
        language = cond["language"]
        prepared = await asyncio.to_thread(
            prepare_speech_text, text, language, profile_id=profile_id,
            engine=backend,
        )
        # The engine input may hold phoneme markup; history and the reply don't.
        text, transcript_text = str(prepared), transcript_of(prepared)

        used_seed = cond["seed"]
        if used_seed is None:
            import random
            used_seed = random.randint(0, 2**31 - 1)

        from api.routers.generation import (
            _finalize_generation,
            _generate_timeout_s,
            _run_backend_inference,
        )
        from services.model_manager import (
            GpuJobTimeoutError,
            GpuPoolBusyError,
            run_on_gpu_pool_guarded,
        )
        from core.device_caps import detect_host_caps
        from services.engine_routing import runtime_compute_profile_async
        compute_profile = await runtime_compute_profile_async(
            backend, detect_host_caps()
        )
        if compute_profile["routing_status"] == "unavailable":
            raise HTTPException(
                status_code=400,
                detail=compute_profile["routing_reason"],
            )

        start_time = time.time()
        from services.performance_profiles import tts_defaults
        # runner-agnostic on purpose: default step count only; no engine is loaded; generation routes map it with effective_engine_id().
        _profile_defaults = tts_defaults(active_backend_id())
        _render = functools.partial(
            _run_backend_inference,
            backend, text, language, cond["ref_audio_path"], cond["ref_text"],
            cond["instruct"],
            None,        # duration — the model picks; match_duration owns pacing
            _profile_defaults.get("num_step", 16), 2.0,
            1.0,         # speed
            True, _profile_defaults.get("postprocess_output", True),
            used_seed,
        )
        try:
            audio_tensor = await run_on_gpu_pool_guarded(
                _render,
                what="Voice convert",
                timeout=_generate_timeout_s(
                    text,
                    engine=backend,
                    execution_device=compute_profile["effective_device"],
                    min_vram_gb=compute_profile["min_vram_gb"],
                    hardware_family=compute_profile.get("runtime_hardware_family"),
                    vram_gb=compute_profile.get("runtime_vram_gb"),
                ),
                min_vram_gb=compute_profile["min_vram_gb"],
            )
        except GpuPoolBusyError as e:
            raise HTTPException(
                status_code=503, detail=str(e),
                headers={"Retry-After": str(e.retry_after),
                         "X-OmniVoice-Retryable": "true"},
            ) from e
        except GpuJobTimeoutError as e:
            raise HTTPException(
                status_code=503, detail=str(e),
                headers={"Retry-After": "30", "X-OmniVoice-Retryable": "true"},
            ) from e
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        sample_rate = backend.sample_rate

        if match_duration and source_duration_s:
            audio_tensor = await _match_source_duration(
                audio_tensor, sample_rate, source_duration_s,
            )

        # Provenance mark AFTER the stretch (one whole-take mark on the audio
        # the user actually keeps), then the shared finalize tail — WAV in
        # OUTPUTS_DIR, self-healing history row, retention prune, event emit.
        from services.watermark import mark_synthetic_async
        audio_tensor = await mark_synthetic_async(
            audio_tensor, sample_rate, context="convert.finalize",
        )
        _, meta = await _finalize_generation(
            audio_tensor, sample_rate, text=transcript_text, history_mode="convert",
            ref_audio_path=cond["ref_audio_path"], language=language,
            instruct=cond["instruct"], resolved_profile_id=profile_id,
            used_seed=used_seed, start_time=start_time,
            already_marked=True,
        )

        return {
            "id": meta["id"],
            "audio_url": f"/audio/{meta['filename']}",
            "text": transcript_text,
            "duration_s": meta["duration"],
            "gen_time_s": meta["gen_time"],
        }
    finally:
        if source_lease is not None:
            source_lease.finish_request()
        else:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
