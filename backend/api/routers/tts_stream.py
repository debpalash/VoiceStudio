"""
Streaming TTS via WebSocket — v1.0.x ultra-low-latency audio delivery.

Client sends a text request, server streams back audio chunks in real-time
as they're generated. This unlocks:
  • Real-time voice assistants (speak-back mode)
  • Dictation widget with live audio preview
  • Interactive dubbing preview without waiting for full generation

Protocol:
    → Client sends JSON: {"text": "...", "voice": "profile_id", ...}
    ← Server sends binary audio chunks (PCM16 @ 24kHz mono) as generated
    ← Server sends JSON: {"type": "done", "duration_s": 4.2,
      "gen_time_s": 1.1, "ttfa_ms": 180.0, "rtf": 0.262}
    ← Server sends JSON: {"type": "error", "detail": "..."}

The chunked delivery targets <100ms time-to-first-audio (TTFA) on warm models.
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, aclosing
import logging
import math
import os
import time
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from api.dependencies import require_ws_access
from services.reference_transcript import stored_reference_transcript
# The MLX engine waits on its batching broker; that wait must sit in the waiter
# pool, never in a shared GPU slot (same as generation.py and openai_compat.py).
from services.mlx_batch_broker import executor_for

router = APIRouter()
logger = logging.getLogger("omnivoice.tts_stream")

# Chunk size for streaming PCM audio (in samples). At 24kHz, 4800 samples = 200ms.
# Smaller chunks = lower latency but more WebSocket overhead.
CHUNK_SAMPLES = int(os.environ.get("OMNIVOICE_STREAM_CHUNK", "4800"))

# Module seam for deterministic latency-contract tests.  Keep every timing
# sample on the same monotonic clock.
_perf_counter = time.perf_counter


async def _resolve_stream_backend(engine_id: str | None):
    """Pick the engine instance for one streaming request.

    No ``engine_id`` means the configured engine. An explicit id is a
    per-request override and is served from the shared engine cache, so the
    configured engine keeps running and other sockets' engines are never
    unloaded or evicted from here.
    """
    from services import tts_backend

    from services.omnivoice_runner import effective_engine_id

    selected_id = effective_engine_id(engine_id or tts_backend.active_backend_id())
    cls = tts_backend.get_backend_class(selected_id)
    # Check the licence before choosing a branch: each one may hand back an
    # instance that was already built.
    tts_backend.ensure_engine_licence(cls)

    if cls is tts_backend.OmniVoiceBackend:
        if engine_id:
            # The backend loads the shared model lazily itself.
            return cls()
        from services.model_manager import get_model

        return tts_backend.get_active_tts_backend(model=await get_model())

    if not engine_id:
        return tts_backend.get_active_tts_backend()

    if tts_backend.shares_engine_instance(cls):
        # The cache decides: the active slot may still name a dropped instance.
        return tts_backend.get_engine_instance_for(selected_id)

    active = tts_backend._active_instance
    if tts_backend._active_instance_id == selected_id and isinstance(active, cls):
        if not tts_backend._built_for_other_model(cls, active):
            return active
        # The model preference changed: pick up the new build without
        # unloading the instance a running job may still hold.
        # runner-agnostic on purpose: compares preferences after the runner mapping above; generation routes map it with effective_engine_id().
        if tts_backend.active_backend_id() == selected_id:
            return tts_backend.get_active_tts_backend()
    return tts_backend.get_engine_instance_for(selected_id)


class StreamTTSRequest(BaseModel):
    """Client request for streaming TTS."""
    text: str
    voice: Optional[str] = None       # profile_id or preset name
    language: Optional[str] = None
    speed: float = 1.0
    # Relative pacing for engines with native duration control (IndexTTS 2.5:
    # <1 faster, >1 slower). Relative, so it holds for every streamed
    # sentence; an absolute ``duration`` would apply to each one and is not
    # accepted here. Takes precedence over ``speed`` (#3588).
    duration_factor: Optional[float] = None
    instruct: Optional[str] = None
    description: Optional[str] = None
    # Emotion control (IndexTTS2)
    emo_vector: Optional[list[float]] = None
    emo_text: Optional[str] = None
    emo_audio: Optional[str] = None
    emo_alpha: float = 1.0
    # Engine override
    engine: Optional[str] = None


EMO_AUDIO_DETAIL = (
    "emo_audio must name an audio clip stored in VoiceStudio's voices or "
    "outputs folder."
)


def resolve_emotion_clip(value: object) -> str:
    """Resolve an ``emo_audio`` reference to a file VoiceStudio owns.

    Accepts a bare filename in the voices folder, or a path inside the voices
    or outputs folders (voice-gallery imports live there). Anything else —
    including arbitrary absolute paths — is refused, so a socket client can
    never make the engine read an unrelated file from disk.
    """
    from core.config import OUTPUTS_DIR, VOICES_DIR
    from core.path_security import UnsafePath, resolve_within

    if not isinstance(value, str) or not value.strip():
        raise ValueError(EMO_AUDIO_DETAIL)
    for root in (VOICES_DIR, OUTPUTS_DIR):
        try:
            candidate = resolve_within(root, value.strip())
        except (OSError, UnsafePath):
            continue
        if candidate.is_file() and not candidate.is_symlink():
            return str(candidate)
    raise ValueError(EMO_AUDIO_DETAIL)


DURATION_FACTOR_DETAIL = "duration_factor must be a number from 0.5 to 2.0."


def _duration_factor(value: object) -> float:
    """A validated relative pacing factor; refuses rather than ignores (#3588)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(DURATION_FACTOR_DETAIL)
    factor = float(value)
    if not math.isfinite(factor) or not 0.5 <= factor <= 2.0:
        raise ValueError(DURATION_FACTOR_DETAIL)
    return factor


def _stream_kwargs_for(backend, data):
    if backend.id != "caramel-2" or not data.get("voice"):
        return build_stream_kwargs(data)
    if data["voice"] not in backend.PRESET_VOICES:
        raise ValueError("Caramel-2 requires a built-in preset voice.")
    return {**build_stream_kwargs({**data, "voice": None}), "voice": data["voice"]}


def build_stream_kwargs(data: dict) -> dict:
    """Generation kwargs for one streaming request, voice profile resolved.

    Shared by ``/ws/tts`` and the telephony media stream so both speak a saved
    voice the same way (locked clip preferred, profile instruct as fallback).
    """
    kw: dict = {"speed": data.get("speed", 1.0)}
    if data.get("duration_factor") is not None:
        kw["duration_factor"] = _duration_factor(data["duration_factor"])
    if data.get("language"):
        kw["language"] = data["language"]
    if data.get("instruct"):
        kw["instruct"] = data["instruct"]
    if data.get("description"):
        kw["description"] = data["description"]
    if data.get("emo_vector"):
        kw["emo_vector"] = data["emo_vector"]
    if data.get("emo_text"):
        kw["emo_text"] = data["emo_text"]
    if data.get("emo_audio"):
        kw["emo_audio"] = resolve_emotion_clip(data["emo_audio"])
    # Default 1.0 when absent: a missing key must not trip the
    # `!= 1.0` branch into a KeyError (any minimal request that
    # omitted emo_alpha got an error frame instead of audio).
    if data.get("emo_alpha", 1.0) != 1.0:
        kw["emo_alpha"] = data["emo_alpha"]

    # Resolve voice profile
    voice = data.get("voice")
    if voice:
        from api.routers.openai_compat import _name_is_reserved

        # "default" and OpenAI's names ("alloy") mean the engine's own voice, as
        # on /v1/audio/speech: engines with named voices reject them otherwise.
        preset = {} if _name_is_reserved(voice) else {"voice": voice}
        try:
            from core.db import db_conn
            from core.config import VOICES_DIR
            from core.path_security import contained_join
            with db_conn() as conn:
                row = conn.execute(
                    "SELECT * FROM voice_profiles WHERE id=?",
                    (voice,),
                ).fetchone()
            if row:
                if row["is_locked"] and row["locked_audio_path"]:
                    kw["ref_audio"] = contained_join(VOICES_DIR, row["locked_audio_path"])
                elif row["ref_audio_path"]:
                    kw["ref_audio"] = contained_join(VOICES_DIR, row["ref_audio_path"])
                stored_ref_text = stored_reference_transcript(row)
                if stored_ref_text:
                    kw["ref_text"] = stored_ref_text
                if row["instruct"] and not data.get("instruct"):
                    kw["instruct"] = row["instruct"]
            else:
                kw.update(preset)
        except Exception:
            kw.update(preset)
    return kw


def split_stream_sentences(
    text: str,
    language: str | None,
    profile_id: str | None = None,
    *,
    engine: str | None = None,
) -> list[str]:
    """Prepare spoken text once, then split for progressive delivery.

    Normalization, saved dictionary entries and inline overrides apply to the
    whole input before sentence splitting. Never prepare each chunk again:
    respellings can contain other dictionary terms, and abbreviations must be
    resolved before the splitter interprets punctuation.

    Wave 1.4: the first sentence's audio streams while later sentences are
    still synthesizing — the time-to-first-audio win. The chunker handles
    abbreviations/acronyms/decimals and CJK / non-Latin terminators; a
    single-sentence request behaves exactly like a single-shot render.
    """
    from services.pronunciation import prepare_speech_text
    return split_normalized_sentences(
        prepare_speech_text(text, language, profile_id=profile_id, engine=engine),
        language,
    )


def split_normalized_sentences(text: str, language: str | None) -> list[str]:
    """Split text that already passed through the shared normalization pass."""
    from services.sentence_chunker import SentenceChunker

    chunker = SentenceChunker(language=(language or "en"))
    sentences = chunker.push(text)
    sentences.extend(chunker.flush())
    return sentences or [text]


def render_stream_sentence(backend, kw: dict, sentence_text: str):
    """Synthesize one sentence: mastered, normalized and watermarked.

    Returns ``(wav_tensor, sample_rate, synth_seconds)``. Timed INSIDE the pool
    worker: the guarded dispatch can queue behind other jobs, and queue wait is
    not synthesis (review on #1620) — under contention it would inflate rtf
    without the engine slowing at all.
    """
    _synth_t0 = _perf_counter()
    from services.audio_dsp import apply_mastering, normalize_audio
    from services.watermark import mark_synthetic
    wav = backend.generate(sentence_text, **kw)
    sr_actual = backend.sample_rate
    # Like _run_tts in openai_compat: studio engines (VoxCPM2) opt out of the
    # broadcast mastering chain. Loudness normalisation still runs.
    if not getattr(backend, "applies_own_mastering", False):
        wav = apply_mastering(wav, sample_rate=sr_actual)
    wav = normalize_audio(wav, target_dBFS=-2.0)
    # Invisible provenance mark per sentence, at the tensor stage before PCM16
    # conversion (#1169) — streaming is a delivery channel, not a watermark
    # exemption. AudioSeal's 16-bit message repeats through the audio, so
    # per-sentence embedding keeps whole-stream detection working; embedding
    # strength does degrade on sub-second sentences (AudioSeal embeds poorly
    # on very short segments — see watermark._iter_chunks), which is inherent
    # to marking ultra-short clips, not a coverage gap.
    wav = mark_synthetic(wav, sr_actual, context="tts_stream.sentence")
    return wav, sr_actual, _perf_counter() - _synth_t0


class StreamUnavailableError(RuntimeError):
    """The selected engine cannot run on this host (routing gate)."""


async def synthesize_stream(
    text: str,
    *,
    voice: str | None = None,
    engine: str | None = None,
    language: str | None = None,
    _prepared_text: str | None = None,
):
    """Yield ``(wav_tensor, sample_rate)`` per sentence as each finishes.

    The non-WebSocket entry to the pipeline ``/ws/tts`` runs: engine
    resolution, the no-silent-CPU-fallback routing gate, profile kwargs,
    speech-text preparation + sentence chunking, and guarded GPU dispatch with
    a length-scaled timeout. Raises :class:`StreamUnavailableError` when the
    engine cannot run on this host.
    """
    import functools

    from services.tts_backend import engine_in_use
    from core.device_caps import detect_host_caps
    from core.scrub import scrub_text
    from services.engine_routing import runtime_compute_profile_async
    from services.model_manager import generate_timeout_s, run_on_gpu_pool_guarded

    backend = await _resolve_stream_backend(engine)

    kw = _stream_kwargs_for(backend, {"voice": voice, "language": language})
    # Hold the engine for the whole body (routing check, eviction of the
    # others, every sentence job) so the idle sweeper cannot unload it midway.
    with engine_in_use(backend):
        routing = await runtime_compute_profile_async(backend, detect_host_caps())
        if routing["routing_status"] == "unavailable":
            raise StreamUnavailableError(
                scrub_text(routing["routing_reason"]) or "engine cannot run on this host"
            )
        from services.engine_memory import evict_other_tts_engines
        await evict_other_tts_engines(backend.id)
        # Internal cache callers can supply the exact speech used by their key;
        # saved substitutions must never run again on that prepared string.
        sentences = (
            split_normalized_sentences(_prepared_text, language)
            if _prepared_text is not None
            else await asyncio.to_thread(
                functools.partial(split_stream_sentences, text, language, voice, engine=backend)
            )
        )
        for sentence in sentences:
            wav, sr, _synth_s = await run_on_gpu_pool_guarded(
                functools.partial(render_stream_sentence, backend, kw, sentence),
                what="TTS generate",
                timeout=generate_timeout_s(sentence, engine=backend),
                executor=executor_for(backend),
            )
            yield wav, sr


async def _ws_pcm_chunks(backend, kw, text, language, *, native, profile_id=None):
    if native:
        from api.routers.openai_compat import PCM_SAMPLE_RATE, _native_pcm_stream
        from services.pronunciation import prepare_speech_text

        normalized = await asyncio.to_thread(
            prepare_speech_text, text, language, profile_id=profile_id, engine=backend,
        )
        async with aclosing(_native_pcm_stream(backend, normalized, kw, sse=False, timed=True)) as stream:
            async for pcm, synth_seconds in stream:
                yield pcm, PCM_SAMPLE_RATE, synth_seconds
        return

    from functools import partial

    from services.audio_io import pcm16_mono
    from services.model_manager import generate_timeout_s, run_on_gpu_pool_guarded

    sentences = await asyncio.to_thread(
        partial(split_stream_sentences, text, language, profile_id, engine=backend)
    )
    for sentence in sentences:
        wav, rate, synth_seconds = await run_on_gpu_pool_guarded(
            partial(render_stream_sentence, backend, kw, sentence),
            what="TTS generate",
            timeout=generate_timeout_s(sentence, engine=backend),
            executor=executor_for(backend),
        )
        yield pcm16_mono(wav).numpy().tobytes(), rate, synth_seconds


@router.websocket("/ws/tts")
async def ws_tts(websocket: WebSocket):
    """Stream TTS audio chunks over WebSocket.

    The client sends a single JSON request, then receives binary PCM16 chunks
    followed by a JSON completion message. The connection stays open for
    subsequent requests (conversational mode).
    """
    if not await require_ws_access(websocket):
        return

    await websocket.accept()
    logger.info("TTS streaming WebSocket connected")

    try:
        while True:
            # Wait for a text request from the client
            try:
                data = await websocket.receive_json()
            except WebSocketDisconnect:
                break
            except Exception as e:
                logger.debug("WS receive ended: %s", e)
                break

            if not data or not data.get("text"):
                await websocket.send_json({
                    "type": "error",
                    "detail": "Missing 'text' field in request",
                })
                continue

            t0 = _perf_counter()
            text = data["text"]
            from core import diagnostic_reports
            diagnostic_epoch = diagnostic_reports.observe_grant()

            # Per-request lease on the engine, released on every exit path below.
            lease = ExitStack()
            try:
                # Resolve engine
                engine_id = data.get("engine")
                # #1224: leave a breadcrumb when memory is already tight before
                # a heavy load. /generate has done this since the 16 GB-Mac
                # reports, but the streaming path — which the desktop UI tries
                # FIRST — never did, so the load most likely to tip the machine
                # into an OS OOM kill was the one load with no trail. The
                # captured stderr tail is what a SIGKILL report has to go on.
                # Advisory only: the OS can reclaim cache, and refusing here
                # would brick loads that would actually have coped.
                try:
                    from services.memory_budget import log_if_low

                    log_if_low(f"TTS stream load ({engine_id or 'active engine'})")
                except Exception:
                    pass
                from services.tts_backend import engine_in_use

                backend = await diagnostic_reports.await_owned(_resolve_stream_backend(engine_id), diagnostic_epoch)
                lease.enter_context(engine_in_use(backend, yield_to_native=True))

                # ── Routing gate (#21 — no silent CPU fallback). WebSockets have
                # no response headers, so this uses frames: an error frame +
                # close on `unavailable`, a one-time `routing` frame on
                # cpu_fallback / accelerated-with-caveat (before any audio).
                from core.device_caps import detect_host_caps
                from services.engine_routing import (
                    routing_notice,
                    runtime_compute_profile_async,
                )
                from core.scrub import scrub_text
                _routing = await runtime_compute_profile_async(
                    backend, detect_host_caps()
                )
                if _routing["routing_status"] == "unavailable":
                    await websocket.send_json({
                        "type": "error",
                        "detail": scrub_text(_routing["routing_reason"])
                        or "engine cannot run on this host",
                    })
                    continue  # don't stream; wait for the next request
                _notice = routing_notice(_routing)
                if _notice:
                    await websocket.send_json({
                        "type": "routing",
                        "status": _notice[0],
                        "reason": scrub_text(_notice[1]) if _notice[1] else None,
                    })

                from services.engine_memory import evict_other_tts_engines
                try:
                    kw = _stream_kwargs_for(backend, data)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "detail": str(exc)})
                    continue
                can_stream = getattr(backend, "can_stream", None)
                native = (
                    can_stream is not None
                    and kw.get("duration_factor") is None
                    and can_stream(**kw)
                )
                await evict_other_tts_engines(backend.id)
                if native:
                    from services.model_manager import generate_timeout_s

                    # The shared native iterator acquires an exclusive lease.
                    send_timeout = generate_timeout_s(text, engine=backend)
                    lease.close()

                total_samples = 0
                sr = backend.sample_rate
                started = False
                first_audio_at: float | None = None
                # Synthesis time only. The wall clock below also carries socket
                # delivery and the per-chunk event-loop yields, so deriving RTF
                # from it reports "how slow was the client" as if it were engine
                # throughput — on a slow consumer that inflates RTF without the
                # engine having changed at all.
                synth_time = 0.0

                async with aclosing(_ws_pcm_chunks(
                    backend, kw, text, data.get("language"), native=native, profile_id=data.get("voice"),
                )) as chunks:
                    while True:
                        try:
                            pcm_bytes, sr, chunk_synth_s = await diagnostic_reports.await_owned(anext(chunks), diagnostic_epoch)
                        except StopAsyncIteration:
                            break
                        synth_time += chunk_synth_s
                        if not started:
                            # The rate is known only after lazy generation.
                            start_frame = {
                                "type": "start",
                                "sample_rate": sr,
                                "channels": 1,
                                "format": "pcm16",
                                "engine": backend.id,
                            }
                            if native:
                                await asyncio.wait_for(websocket.send_json(start_frame), timeout=send_timeout)
                            else:
                                await websocket.send_json(start_frame)
                            started = True

                        for offset in range(0, len(pcm_bytes), CHUNK_SAMPLES * 2):
                            chunk = pcm_bytes[offset:offset + CHUNK_SAMPLES * 2]
                            if native:
                                await asyncio.wait_for(websocket.send_bytes(chunk), timeout=send_timeout)
                            else:
                                await websocket.send_bytes(chunk)
                            if first_audio_at is None:
                                first_audio_at = _perf_counter()
                            await asyncio.sleep(0)
                        total_samples += len(pcm_bytes) // 2

                finished_at = _perf_counter()
                wall_time_raw = max(0.0, finished_at - t0)
                synth_time_raw = max(0.0, synth_time)
                gen_time = round(wall_time_raw, 3)
                duration = round(total_samples / sr, 3)
                ttfa_ms = (
                    round(max(0.0, first_audio_at - t0) * 1000.0, 1)
                    if first_audio_at is not None
                    else None
                )
                # RTF is a render metric: synthesis seconds per audio second.
                rtf = (
                    round(synth_time_raw / (total_samples / sr), 3)
                    if total_samples > 0
                    else None
                )

                await websocket.send_json({
                    "type": "done",
                    "duration_s": duration,
                    "gen_time_s": gen_time,
                    "ttfa_ms": ttfa_ms,
                    "rtf": rtf,
                    "samples": total_samples,
                    "sample_rate": sr,
                    "engine": backend.id,
                })
                logger.info(
                    "TTS stream: %.1fs audio in %.1fs (TTFA=%s, RTF=%s)",
                    duration,
                    gen_time,
                    f"{ttfa_ms:.0f}ms" if ttfa_ms is not None else "n/a",
                    f"{rtf:.3f}" if rtf is not None else "n/a",
                )

            except WebSocketDisconnect:
                break
            except Exception as e:
                from core.failure import licence_required_detail

                licence = licence_required_detail(e)
                if licence is None:
                    if diagnostic_epoch is not None:
                        diagnostic_reports.capture_failure("generation", error=e, expected_epoch=diagnostic_epoch)
                    logger.exception("TTS streaming failed: %s", e)
                else:
                    logger.info("TTS stream refused: model licence not accepted")
                try:
                    await websocket.send_json({
                        "type": "error",
                        "detail": str(e),
                        # code + models let the client open the acceptance dialog.
                        **({"code": licence["code"], "models": licence["models"]} if licence else {}),
                    })
                except Exception:
                    break
            finally:
                lease.close()

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("TTS WebSocket ended: %s", e)
    finally:
        logger.info("TTS streaming WebSocket disconnected")
