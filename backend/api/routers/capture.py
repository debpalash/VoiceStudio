"""
Standalone transcription endpoint for the Capture / Dictation feature.

Unlike /dub/transcribe/{job_id}, this endpoint is job-free — callers POST
raw audio bytes and get back transcribed text immediately.  Used by:

    • The frontend "Capture" (global hotkey dictation) mode
    • The MCP server's future `transcribe_audio` tool
    • CLI consumers that just want speech-to-text

The ASR engine is whatever `load_active_asr_backend()` returns — WhisperX
by default, or MLX Whisper on Apple Silicon when configured. The *loader*,
not the bare selector: it also runs `ensure_loaded()` and falls through to
the next healthy engine when the selected one has a broken deep import chain
(#1185), which the shallow `is_available()` probe cannot see.
"""
from __future__ import annotations

import logging
import os
import tempfile
import time

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from api.dependencies import (
    consumer_generation, has_direct_desktop_authority, require_consumer_reads_admin_writes,
)
from typing import Optional
from core.upload_copy import copy_upload
from core.path_security import upload_suffix

router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])
logger = logging.getLogger("omnivoice.capture")


def _timing(value):
    """A segment timing, or ``None`` when the engine could not determine one.

    ``dict.get(key, 0)`` hands back a stored ``None`` rather than the default,
    because the key is present — so rounding it raised and took a transcript
    that was otherwise fine down with it (#1904). Pass the null through instead:
    the segment list renders whichever half of the range is known.
    """
    return round(value, 2) if isinstance(value, (int, float)) else None


def _truthy(value: Optional[str]) -> bool:
    """Parse a multipart form flag. Treats '1'/'true'/'yes'/'on'/'auto'
    (any case) as on; everything else — including None, and the ``Form``
    default a direct (non-HTTP) call leaves in place — as off."""
    if not isinstance(value, str):
        return False
    return value.strip().lower() in {"1", "true", "yes", "on", "auto"}


@router.post("/transcribe")
@consumer_generation
async def transcribe_audio(
    audio: UploadFile = File(...),
    language: Optional[str] = Form(None),
    model: Optional[str] = Form(None),
    mode: Optional[str] = Form(None),
    refine: Optional[str] = Form(None),
    dictation: Optional[str] = Form(None),
    diarize: Optional[str] = Form(None),
    num_speakers: Optional[str] = Form(None),
    request: Request = None,
):
    """Transcribe an audio file to text.

    Args:
        audio: The audio or video file to transcribe (a video's audio track is used).
        language: Optional language hint (not currently used; auto-detected).
        model: Whisper model size (legacy; ignored in dual-mode architecture).
        mode: 'fast' (default) uses MLX Turbo for speed; 'accurate' uses
              the selected ASR engine with word-level timing. 'reference' uses
              the selected ASR engine without word-level timing.
        refine: Opt-in local-LLM cleanup of the final text (disfluencies,
              self-corrections, punctuation) — same pipeline the live
              dictation socket uses. Off by default so MCP/CLI callers don't
              pay LLM latency unless they ask; honours the user's
              Settings → Dictation-refinement config and silently passes
              through when no LLM backend is configured. The raw ``text``
              is always returned; ``refined_text`` is added only when the
              LLM actually changed something.
        dictation: Opt-in flag for hotkey-dictation callers. When true, the
              saved vocabulary hint is passed to engines that accept a
              prompt. This additional dictation-only hint is off by default
              and ignored in 'reference' mode. The shared ASR vocabulary is
              separate and only applies to direct desktop requests.

        diarize: Opt-in speaker identification ('accurate' mode only, which
              is the mode with segment timings). Each segment gains a
              ``speaker`` label and the response a ``speakers`` list. If the
              diarization model is missing or fails, the transcript is still
              returned with a ``diarization_error`` code and no labels.
        num_speakers: Optional exact speaker count hint for diarization.

    Returns:
        {
            "text": "full transcription",
            "refined_text": "cleaned text",   # only when refine=true changed it
            "segments": [ {"start": 0.0, "end": 1.5, "text": "..."}, ... ],
            "language": "en",
            "duration_s": 4.2,
            "transcription_time_s": 0.8,
            "engine": "mlx-whisper"
        }
    """
    import asyncio

    # Save upload to a temp file (all backends need a file path)
    ext = upload_suffix(audio.filename, ".wav") or ".wav"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)

    def _cleanup_tmp() -> None:
        # Close first: a copy that failed part-way leaves the handle open, and
        # Windows cannot delete an open file.
        try:
            tmp.close()
        except OSError:
            pass
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    # Set while a worker that reads the upload may outlive this request.
    defer_tmp_cleanup = False
    try:
        # Closed even when the copy fails: Windows cannot delete an open file.
        try:
            await copy_upload(audio, tmp)
        finally:
            tmp.close()

        requested_mode = (mode or "").strip().lower()
        use_accurate = requested_mode == "accurate"
        use_active_asr = requested_mode in {"accurate", "reference"}

        # TTS-only install: no ASR model on disk → typed 409 with a download
        # CTA, BEFORE any backend is constructed (the whisper backends
        # auto-download multi-GB weights from HF on first load).
        from services.asr_backend import asr_model_missing_detail, asr_model_missing_error

        async def _probe_asr(purpose: str, *, installed_only: bool):
            return await asyncio.to_thread(
                asr_model_missing_error,
                purpose=purpose,
                require_installed=installed_only,
            )

        initial_purpose = "transcribe" if use_active_asr else "dictation"
        missing = await _probe_asr(
            initial_purpose,
            installed_only=requested_mode == "reference",
        )
        if missing is not None and initial_purpose == "dictation":
            installed_transcriber_missing = await _probe_asr(
                "transcribe", installed_only=True
            )
            use_active_asr = installed_transcriber_missing is None
            if use_active_asr:
                missing = None
        # The selected offline engine's weights are absent, but a reference
        # transcript does not need that engine: generate transcribes through
        # any installed recognizer, so the preview must too (#2929/#2678).
        reference_fallback = False
        if missing is not None and requested_mode == "reference":
            from services.asr_backend import reference_asr_installed
            reference_fallback = await asyncio.to_thread(reference_asr_installed)
            if reference_fallback:
                missing = None
        if missing is not None:
            raise HTTPException(
                status_code=409,
                detail={**missing, "message": asr_model_missing_detail(missing)},
            )

        from services.asr_backend import saved_vocabulary
        from services.asr_vocabulary import Vocabulary, local_prompt
        desktop = has_direct_desktop_authority(request)
        vocabulary = await asyncio.to_thread(saved_vocabulary) if desktop else Vocabulary()
        apply_hint = desktop and _truthy(dictation) and requested_mode != "reference"

        def _hint_kwargs(backend) -> dict:
            if apply_hint:
                from api.routers.dictation import dictation_transcribe_kwargs
                return dictation_transcribe_kwargs(backend, vocabulary=vocabulary)
            from services.asr_backend import transcribe_request_kwargs
            return transcribe_request_kwargs(
                backend, {"initial_prompt": local_prompt(backend, vocabulary) or None},
            )

        def _run():
            if reference_fallback:
                from services.asr_backend import transcribe_reference
                return {"text": transcribe_reference(tmp.name, vocabulary=vocabulary) or ""}, "reference", None
            if use_active_asr:
                # Accurate mode: full WhisperX with forced alignment —
                # for when the user explicitly wants word-level timing.
                # `load_*`, not `get_*`: the selector alone hands back an
                # engine whose shallow probe passed but whose deep import
                # chain is broken, which then 500s at `.transcribe()`. The
                # loader degrades to the next healthy engine (#1185).
                from services.asr_backend import load_active_asr_backend
                backend = load_active_asr_backend(
                    require_installed=requested_mode == "reference", warm=True,
                )
                result = backend.transcribe(
                    tmp.name, word_timestamps=use_accurate, **_hint_kwargs(backend)
                )
            else:
                # Fast mode (default): use the fastest available engine
                # (MLX Turbo on Apple Silicon). Skip word_timestamps for
                # ~30% latency reduction — dictation doesn't need them.
                from services.asr_backend import get_capture_asr_backend
                backend = get_capture_asr_backend()
                result = backend.transcribe(
                    tmp.name, word_timestamps=False, **_hint_kwargs(backend)
                )
            sherpa_model_id = getattr(getattr(backend, "spec", None), "id", None)
            return result, backend.id, sherpa_model_id

        from services.model_manager import _gpu_pool
        from services.asr_backend import (
            ASRModelMissingError,
            ASRTimeoutError,
            run_transcribe_guarded,
        )
        from services.model_acceptance import ModelLicenceNotAccepted
        from services.asr_backend import probe_transcribe_deadline
        try:
            deadline = await probe_transcribe_deadline(tmp.name, on_abandon=_cleanup_tmp)
        except asyncio.CancelledError:
            defer_tmp_cleanup = True
            raise
        except ASRTimeoutError as exc:
            defer_tmp_cleanup = True
            raise HTTPException(status_code=504, detail=str(exc))
        t0 = time.perf_counter()
        try:
            result, engine_id, sherpa_model_id = await run_transcribe_guarded(
                _gpu_pool, _run, what="Dictation", deadline=deadline,
                on_abandon=_cleanup_tmp,
            )
        except ASRTimeoutError as e:
            defer_tmp_cleanup = True
            # Backend is alive — ASR couldn't finish. 504 with guidance, not a
            # silent hang the UI reads as "can't reach the local backend".
            logger.warning("Capture transcription timed out: %s", e)
            raise HTTPException(status_code=504, detail=str(e))
        except asyncio.CancelledError:
            defer_tmp_cleanup = True
            raise
        except ASRModelMissingError as e:
            # Degraded past the broken engine onto one with no weights on
            # disk — same typed 409 (+ download CTA) as the preflight above,
            # never a 500 and never a silent multi-GB auto-download.
            raise HTTPException(
                status_code=409,
                detail={**e.payload, "message": asr_model_missing_detail(e.payload)},
            )
        except ModelLicenceNotAccepted:
            raise  # typed 403 via the app handler (#2689)
        except Exception as e:
            # Each ASR engine decodes the upload its own way (ffmpeg, PyAV,
            # libsndfile), so a video with no audio stream fails with a
            # different engine-specific error in each. Name the cause once
            # here; the global handler turns NoAudioTrackError into a 422.
            from services.ffmpeg_utils import raise_for_audio_extract_failure
            await asyncio.to_thread(raise_for_audio_extract_failure, str(e), tmp.name)
            raise

        # Some sherpa-onnx NeMo-TDT builds load successfully but decode an
        # entire spoken clip to no tokens. Live dictation already recovers
        # from that failure; the shared file endpoint must do the same because
        # it also powers uploaded transcription and automatic profile text.
        # Retry only through an already-installed fallback, and demote the
        # silent model only when the second recognizer actually heard words.
        initial_text = str(result.get("text") or "").strip()
        if not initial_text and result.get("segments"):
            initial_text = " ".join(
                str(segment.get("text") or "")
                for segment in result["segments"]
                if isinstance(segment, dict)
            ).strip()
        recovered_from = None
        if not use_active_asr and sherpa_model_id and not initial_text:
            fallback_missing = await asyncio.to_thread(
                asr_model_missing_error,
                purpose="dictation",
                skip_sherpa=True,
                require_installed=True,
            )
            if fallback_missing is None:
                def _run_fallback():
                    from services.asr_backend import get_capture_asr_backend

                    # No hint here: this text decides whether a sherpa model is
                    # demoted, and a prompted Whisper can echo the hint on noise.
                    fallback = get_capture_asr_backend(skip_sherpa=True)
                    return (
                        fallback.transcribe(tmp.name, word_timestamps=False),
                        fallback.id,
                    )

                try:
                    fallback_result, fallback_engine_id = await run_transcribe_guarded(
                        _gpu_pool,
                        _run_fallback,
                        what="Dictation fallback",
                        deadline=deadline,
                        on_abandon=_cleanup_tmp,
                    )
                    fallback_text = str(fallback_result.get("text") or "").strip()
                    if not fallback_text and fallback_result.get("segments"):
                        fallback_text = " ".join(
                            str(segment.get("text") or "")
                            for segment in fallback_result["segments"]
                            if isinstance(segment, dict)
                        ).strip()
                    if fallback_text:
                        from services.sherpa_dictation import demote_model

                        await asyncio.to_thread(demote_model, sherpa_model_id)
                        result = fallback_result
                        engine_id = fallback_engine_id
                        recovered_from = sherpa_model_id
                        logger.warning(
                            "File transcription recovered from silent dictation model %s "
                            "through installed engine %s",
                            sherpa_model_id,
                            fallback_engine_id,
                        )
                except ASRTimeoutError as exc:
                    defer_tmp_cleanup = True
                    raise HTTPException(status_code=504, detail=str(exc))
                except asyncio.CancelledError:
                    defer_tmp_cleanup = True
                    raise
                except Exception:
                    logger.exception(
                        "Installed fallback failed after dictation model %s returned no text",
                        sherpa_model_id,
                    )
        elapsed = round(time.perf_counter() - t0, 2)

        # Normalize result shape
        segments = result.get("segments", [])
        full_text = result.get("text", "")
        if not full_text and segments:
            full_text = " ".join(s.get("text", "") for s in segments).strip()

        # Wave 1.1: strip Whisper hallucination loops from the final text.
        # Correcting displayed text does not change the recognized timings.
        from services.refinement import collapse_repetitive_artifacts
        full_text = collapse_repetitive_artifacts(full_text)

        # Cross-transport parity: deterministically polish the final text
        # (leading capital + terminal punctuation) exactly like the live
        # dictation socket (capture_ws) does, so the widget's POST fallback and
        # MCP/CLI callers get the same typed-looking result the WS returns —
        # not the raw "...test" the REST path used to leak. Segment timestamps
        # stay unchanged. Hotkey
        # dictation callers (dictation=true) also get the dictation cleanup
        # (hesitations, stutters, spacing, optional spoken punctuation) the
        # socket applies. Saved literal corrections also apply to file and
        # reference transcription, separately from optional LLM refinement.
        from services.text_polish import polish_text
        from services.word_replacements import apply_replacements, replace_segments, transcript_entries

        entries = transcript_entries() if desktop else []
        if _truthy(dictation) and requested_mode != "reference":
            from services.dictation_cleanup import clean_dictation
            original = await asyncio.to_thread(
                clean_dictation, full_text, result.get("language") or language, vocabulary=vocabulary,
            )
        else:
            original = polish_text(full_text if reference_fallback else vocabulary.correct(full_text))
        full_text = apply_replacements(original, entries)

        # Calculate audio duration from segments if available. A segment whose
        # timing the engine could not determine carries end=None (sherpa's
        # _sherpa_result when the sample rate yields no duration, and every
        # plain-text OpenAI-compatible response), so measure only the ones that
        # have a number and keep 0.0 when none do.
        duration = 0.0
        if segments:
            ends = [e for e in (s.get("end") for s in segments) if isinstance(e, (int, float))]
            duration = max(ends) if ends else 0.0

        detected_lang = result.get("language", language or "unknown")

        # Opt-in Wave 2.1 refinement, mirroring the live-dictation socket
        # (capture_ws). Off-thread (it's a network call, not GPU); never
        # raises — maybe_refine swallows failures and a missing LLM into a
        # None pass-through, so the raw text always stands.
        refined_text = None
        if _truthy(refine) and full_text:
            from services.refinement import maybe_refine
            refined = await asyncio.to_thread(maybe_refine, original)
            if refined:
                # Polish the refined text too, so both surfaced strings read as
                # typed text (mirrors the raw-vs-refined contract of the WS).
                refined = apply_replacements(polish_text(refined), entries)
                if refined != full_text:
                    refined_text = refined

        logger.info(
            "Capture transcription done: engine=%s, elapsed=%.2fs, duration=%.1fs, mode=%s, refined=%s",
            engine_id, elapsed, duration, "accurate" if use_accurate else "reference" if use_active_asr else "fast",
            refined_text is not None,
        )

        # Segments get the same word replacements as the text (#4751), so an
        # exported subtitle spells a name the way the transcript does. Timings
        # are untouched.
        cue_texts = replace_segments([vocabulary.correct(s.get("text", "").strip()) for s in segments], entries)
        out_segments = [
            {
                "start": _timing(s.get("start", 0)),
                "end": _timing(s.get("end", 0)),
                "text": cue_texts[i],
                # Native word boundaries belong to the original transcript.
                # Replacements can change the number and content of words.
                **({"words": s["words"]} if engine_id == "sherpa-onnx-asr"
                   and s.get("words") and cue_texts[i] == s.get("text", "").strip() else {}),
            }
            for i, s in enumerate(segments)
        ]
        speakers: list[str] = []
        diarization_error = None
        if _truthy(diarize) and use_accurate:
            from services.transcript_diarization import diarize_segments, parse_speaker_hint

            try:
                labels, diarization_error = await run_transcribe_guarded(
                    _gpu_pool,
                    lambda: diarize_segments(tmp.name, out_segments, parse_speaker_hint(num_speakers)),
                    what="Speaker identification",
                    deadline=deadline,
                    # A timed-out or cancelled worker may still be reading the
                    # upload: the guard deletes it once the worker has exited.
                    on_abandon=_cleanup_tmp,
                )
            except ASRTimeoutError as exc:
                defer_tmp_cleanup = True
                logger.warning("Speaker identification timed out: %s", exc)
                labels, diarization_error = [None] * len(out_segments), "DIARIZATION_TIMEOUT"
            except asyncio.CancelledError:
                defer_tmp_cleanup = True
                raise
            for segment, label in zip(out_segments, labels):
                if label:
                    segment["speaker"] = label
                    if label not in speakers:
                        speakers.append(label)

        response = {
            "text": full_text,
            "segments": out_segments,
            "language": detected_lang,
            "duration_s": round(duration, 2),
            "transcription_time_s": elapsed,
            "engine": engine_id,
        }
        from services.asr_backend import has_recognition_timestamps
        response["timestamps_available"] = has_recognition_timestamps(result, segments=out_segments)
        try:
            # Which speech-to-text engine people use. Metadata only; the
            # allowlist drops anything that is not an engine key.
            from core.analytics import capture as _capture_analytics

            _capture_analytics("transcription_completed", {
                "feature": "transcription",
                "action": "transcribe",
                "outcome": "complete",
                "engine_id": str(engine_id or ""),
                "language": str(detected_lang or "auto")[:16],
                "duration_seconds": round(duration, 2),
                "gen_time_seconds": elapsed,
            })
        except Exception:  # noqa: BLE001 — analytics may never break a transcription
            logger.warning("analytics: transcription_completed capture failed", exc_info=True)
        if speakers:
            response["speakers"] = speakers
        if diarization_error:
            response["diarization_error"] = diarization_error
        if refined_text is not None:
            response["refined_text"] = refined_text
        if recovered_from is not None:
            response["model_silent"] = recovered_from
        return response
    finally:
        if not defer_tmp_cleanup:
            _cleanup_tmp()
