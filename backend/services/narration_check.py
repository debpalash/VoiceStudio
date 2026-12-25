"""Compare completed speech spans with the actual input to synthesis, inside the chapter worker."""

from __future__ import annotations

import hashlib
import re
import tempfile
import uuid
from collections import deque
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from torch import Tensor
    from services.longform_render import CacheLease

from services.audiobook import (
    ChapterRenderCancelled,
    StaleReview,
    _note_chunk_done,
    _stop_if_abandoned,
)
from services.inference_cancellation import InferenceCancelled
from services.speech_quality import SpeakerCheck, assess
from services.dub_qc import _TOKEN_RE, word_error_rate
from services.cmu_arpabet import CMU_TAG_RE
from services.expression import OMNIVOICE_INLINE_TAGS, COSYVOICE_INLINE_TAGS, DRAMA3_INLINE_TAGS
from services.reference_transcript import strip_script_markup

# Recognition measures words, not a request for a nonverbal reaction or
# direction. Preserve ordinary bracketed prose such as [see appendix].
_REACTIONS = re.compile(
    "|".join(re.escape(tag) for tag in sorted(set(
        OMNIVOICE_INLINE_TAGS + COSYVOICE_INLINE_TAGS + DRAMA3_INLINE_TAGS + ("[laughs]", "[sighs]")
    ))),
    re.IGNORECASE,
)


def _review_words(text: str) -> str:
    return strip_script_markup(_REACTIONS.sub(" ", text))


def _excerpts(expected: str, heard: str) -> tuple[str, str]:
    """Keep the first different word visible even in a long paragraph."""
    if max(len(expected), len(heard)) <= 240:
        return expected, heard
    left, right = list(_TOKEN_RE.finditer(expected)), list(_TOKEN_RE.finditer(heard))
    index = 0
    for a, b in zip(left, right):
        if a.group().lower() != b.group().lower():
            break
        index += 1

    def excerpt(text, tokens):
        position = tokens[index].start() if index < len(tokens) else len(text)
        start = max(0, min(position - 80, len(text) - 238))
        end = start + 238
        return (
            ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
        )

    return excerpt(expected, left), excerpt(heard, right)


class ReviewTakes:
    """Short-lived audition clips share the chapter cache's eviction policy."""

    def __init__(self, directory: str, chapter_key: str, chapter_index: int,
                 rate: int, lease: CacheLease | None) -> None:
        self.directory = Path(directory)
        self.key = f"{chapter_key}:{chapter_index}"
        self.rate = rate
        self.lease = lease

    def _prefix(self, index: int) -> str:
        return hashlib.sha256(f"{self.key}:{index}".encode()).hexdigest()[:32]

    def _path(self, token: str) -> str:
        path = str(self.directory / (token + ".wav"))
        if self.lease is not None:
            self.lease.hold(path)
        return path

    def save(self, index: int, audio: Tensor) -> str:
        from services.audio_io import atomic_save_wav
        from services.watermark import mark_synthetic

        token = self._prefix(index) + uuid.uuid4().hex
        marked = mark_synthetic(audio, self.rate, context="longform.chapter")
        atomic_save_wav(self._path(token), marked, self.rate)
        return token

    def load(self, index: int, token: str) -> Tensor:
        from services.audio_io import load_audio
        from services.longform_render import wav_is_complete

        if not re.fullmatch(self._prefix(index) + "[0-9a-f]{32}", token):
            raise StaleReview("The script or voice changed. Review the narration again.")
        path = self._path(token)
        if not wav_is_complete(path):
            raise StaleReview("The retake expired. Review the narration again.")
        audio, rate = load_audio(path)
        if rate != self.rate or not 0 < audio.shape[-1] <= 120 * rate:
            raise StaleReview("Invalid retake audio")
        return audio


Delivery = tuple[str | None, float | None, str | None]


class NarrationCheck:
    def __init__(self, sample_rate: int, *, retake: bool, takes: ReviewTakes | None = None,
                 selected: dict[int, str] | None = None,
                 reference: Callable[[str | None], str | None] | None = None,
                 previous: NarrationCheck | None = None, learn_without_reference=False,
                 voice_signatures: dict[str, tuple[str, str | None, str]] | None = None) -> None:
        # Voice id alone is only a cast label. Resolve conditioning once per
        # chapter, and retain measurements only for unchanged voices, even
        # when a profile is re-locked or remapped during a book render.
        earlier = previous.voice_signatures if previous else {}
        current = voice_signatures or {}
        invalidated = frozenset(voice for voice, signature in current.items()
                                if voice in earlier and earlier[voice] != signature)
        self.voice_signatures = {**earlier, **current}
        self.speaker = (previous.speaker.fork(reference, invalidated=invalidated) if previous else
                        SpeakerCheck(reference, learn_without_reference=learn_without_reference))
        self.score_sum = 0
        self.scored = 0
        self.takes = takes
        self.selected = dict(selected or {})
        self.applying = selected is not None
        self.index = -1
        self.source = hashlib.sha256(takes.key.encode()) if takes else None
        self.sample_rate = sample_rate
        self.retake = retake
        self.unavailable = False
        self.pitches: dict[Delivery, list[float]] = (
            {key: values.copy() for key, values in previous.pitches.items()
             if (key[0] or "") not in invalidated} if previous else {}
        )
        self.report = {
            "checked": 0,
            "flagged": 0,
            "replaced": 0,
            "skipped": 0,
            "examples": [],
        }

    @property
    def needs_stored_audio(self) -> bool:
        return self.source is not None

    def disable_approval(self) -> None:
        self.source = None
        self.takes = None

    def _listen(self, audio: Tensor) -> str:
        from services import asr_backend
        from services.audio_io import atomic_save_wav

        if asr_backend.active_backend_id() == "openai-compat-asr":
            raise ValueError("Narration checks need local recognition")
        with asr_backend.local_sources_only():
            engine = asr_backend.load_active_asr_backend(require_installed=True, warm=True)
            if engine.id == "openai-compat-asr":
                raise ValueError("Remote recognition is disabled for narration checks")
            with tempfile.TemporaryDirectory() as directory:
                path = str(Path(directory) / "passage.wav")
                atomic_save_wav(path, audio, self.sample_rate)
                result = engine.transcribe(path, word_timestamps=False)
        _note_chunk_done()
        text = result.get("text")
        if not isinstance(text, str):
            text = " ".join(segment["text"] for segment in result["segments"])
        if len(text) > 4096:
            raise ValueError("Recognition result too large")
        return text.strip()

    def _pitch_change(self, audio: Tensor, delivery: Delivery) -> list[int] | None:
        """Compare sustained speech to the first three stable readings per delivery."""
        if audio.shape[-1] < self.sample_rate or self.sample_rate < 8000:
            return None
        try:
            from services.prosody_mirror import extract_features

            samples = audio.detach().cpu().float().numpy().reshape(-1, audio.shape[-1])
            features = extract_features(samples.mean(axis=0), self.sample_rate)
        except (ChapterRenderCancelled, InferenceCancelled):
            raise
        except (ArithmeticError, ImportError, RuntimeError, ValueError):
            # An advisory acoustic measurement must never lose a chapter.
            return None
        if (
            features is None
            or features.pitch_st is None
            or features.active_s * features.voiced_ratio < 0.6
        ):
            return None
        pitch = features.pitch_st
        voice, speed, emotion = delivery
        history = self.pitches.setdefault((voice, speed if speed is not None else 1.0, emotion), [])
        if len(history) < 3:
            history.append(pitch)
            return None
        baseline = median(history)
        # Require two close baseline readings. An expressive or erratic voice
        # does not provide enough evidence for an automatic warning.
        if median(abs(x - baseline) for x in history) > 2:
            history[:] = [*history[1:], pitch]
            return None
        if abs(pitch - baseline) >= 6:
            return [round(100 * 2 ** (st / 12)) for st in (baseline, pitch)]
        return None

    def _pitch_scan(self, audio: Tensor, delivery: Delivery) -> tuple[list[int] | None, float]:
        """Keep one review and one retake per span. Seek to its first pitch shift."""
        if self.sample_rate < 8000:
            return None, 0.0
        step = 2 * self.sample_rate
        for start in range(0, audio.shape[-1], step):
            _stop_if_abandoned()
            pitch = self._pitch_change(audio[..., start:start + step], delivery)
            _note_chunk_done()
            if pitch:
                return pitch, start / self.sample_rate
        return None, 0.0

    def _acoustic_only(self, audio, delivery, start_s):
        """Retain timestamped acoustic warnings when text cannot be checked."""
        if self.sample_rate < 8000:
            return audio
        # A single manuscript span may cover an entire chapter. Bound every
        # signal array and encoder input while checking the full duration.
        voice_checked = False
        issues = ()
        pitch = None
        offset = 0.0
        step = 30 * self.sample_rate
        for start in range(0, audio.shape[-1], step):
            _stop_if_abandoned()
            result = assess(audio[..., start:start + step], self.sample_rate, 0.,
                            self.speaker, delivery[0], learn=False)
            _note_chunk_done()
            voice_checked |= result.similarity is not None
            if result.issues and not issues:
                issues = result.issues
                offset = start / self.sample_rate + result.offset
        if not issues:
            pitch, offset = self._pitch_scan(audio, delivery)
        if not (voice_checked or issues or pitch):
            return audio
        self.report["checked"] += 1
        self.report["voice_checked"] = self.report.get("voice_checked", 0) + int(voice_checked)
        if issues or pitch:
            self.report["flagged"] += 1
            if len(self.report["examples"]) < 8:
                example = {"start_s": round(start_s + offset, 3)}
                if issues:
                    example["issues"] = list(issues)
                if pitch:
                    example["pitch_hz"] = pitch
                self.report["examples"].append(example)
        return audio

    def review(self, expected: str | None, audio: Tensor, retry: Callable[[], Tensor | None],
               *, start_s: float = 0, delivery: Delivery = (None, None, None)) -> Tensor:
        _stop_if_abandoned()
        report = self.report
        self.index += 1
        if self.source is not None:
            samples = audio.detach().cpu().float().contiguous()
            self.source.update(samples.numel().to_bytes(8, "little"))
            self.source.update(samples.numpy().tobytes())
        if self.applying:
            if self.index in self.selected:
                replacement = self.takes.load(self.index, self.selected.pop(self.index))
                audio = replacement.reshape(*audio.shape[:-1], -1).to(audio)
                report["replaced"] += 1
            return audio
        if expected is not None:
            expected = _review_words(expected)
        if not expected or CMU_TAG_RE.search(expected):
            report["skipped"] += 1
            return self._acoustic_only(audio, delivery, start_s)
        # Oversized spans cannot be transcribed or offered as a single retake.
        # Still provide an acoustic timestamp without inferring any words.
        if len(expected) > 2048 or audio.shape[-1] > 120 * self.sample_rate:
            report["skipped"] += 1
            return self._acoustic_only(audio, delivery, start_s)
        if self.unavailable:
            report["skipped"] += 1
            return self._acoustic_only(audio, delivery, start_s)
        try:
            heard = _review_words(self._listen(audio))
        except (ChapterRenderCancelled, InferenceCancelled):
            raise
        except Exception:
            # An unavailable recognizer must not disable local voice checks.
            self.unavailable = True
            report["skipped"] += 1
            return self._acoustic_only(audio, delivery, start_s)
        report["checked"] += 1
        drift = word_error_rate(expected, heard)
        result = assess(audio, self.sample_rate, drift, self.speaker, delivery[0])
        pitch, offset = (None, result.offset) if drift or result.issues else self._pitch_scan(audio, delivery)
        extra = {}
        auto = self.retake and (drift or result.issues)
        manual = self.takes and (drift or result.issues or pitch) and len(report["examples"]) < 8
        if auto or manual:
            _stop_if_abandoned()
            try:
                candidate = retry()
                _stop_if_abandoned()
                if (
                    candidate is not None
                    and 0 < candidate.shape[-1] <= 120 * self.sample_rate
                ):
                    revised = _review_words(self._listen(candidate))
                    score = word_error_rate(expected, revised)
                    if self.takes:
                        extra = {
                            "take": self.takes.save(self.index, candidate),
                            "span": self.index,
                            "revised": _excerpts(expected, revised)[1],
                        }
                    elif revised:
                        alternative = assess(candidate, self.sample_rate, score, self.speaker, delivery[0], learn=False)
                        if alternative.improves(result):
                            # A rejected candidate must never become the baseline.
                            history = {key: values.copy() for key, values in self.pitches.items()}
                            try:
                                shifted, _ = self._pitch_scan(candidate, delivery)
                            except Exception:
                                self.pitches = history
                                raise
                            if shifted or score:
                                self.pitches = history
                            if not shifted:
                                audio, heard, result = candidate, revised, alternative
                                report["replaced"] += 1
                                offset = 0.0
            except (ChapterRenderCancelled, InferenceCancelled):
                raise
            except Exception:
                # A failed second take is never grounds to lose a usable first one.
                pass
        self.scored += 1
        self.score_sum += result.score(pitch)
        report["quality"] = round(self.score_sum / self.scored)
        report["voice_checked"] = report.get("voice_checked", 0) + int(result.similarity is not None)
        if not (result.drift or pitch or result.issues):
            return audio
        if result.issues:
            extra["issues"] = list(result.issues)
        if pitch:
            extra["pitch_hz"] = pitch
        report["flagged"] += 1
        if len(report["examples"]) < 8:
            expected, heard = _excerpts(expected, heard)
            report["examples"].append(
                {
                    **extra,
                    "expected": expected,
                    "heard": heard,
                    "start_s": round(start_s + offset, 3),
                }
            )
        return audio


class GenerationReview:
    """Check fresh engine calls before mastering. Never reseed a designed voice."""

    def __init__(self, prepared_text: str | None = None):
        self.check = None
        self.phoneme_words = deque(getattr(prepared_text, "phoneme_words", ()))

    def _expected(self, text: str) -> str | None:
        # Chunk and pause planning can move the boundaries when phoneme markup
        # is longer than its graphemes, but tags are atomic and keep their order.
        # Resolve each occurrence once, even when a mismatch gets a retry.
        unresolved = False

        def replace(match):
            nonlocal unresolved
            if self.phoneme_words and self.phoneme_words[0][0] == match.group():
                _, word = self.phoneme_words.popleft()
                if word is not None:
                    return word
            else:
                # If a caller ever changes the tag sequence, avoid assigning
                # the wrong word to a later occurrence with identical sounds.
                self.phoneme_words.clear()
            unresolved = True
            return match.group()

        expected = CMU_TAG_RE.sub(replace, text)
        return None if unresolved else expected

    def render(self, text, rate, reference, seed, speed, generate, *, slot=None,
               target_reference=None, peers=(), retry_generate=None):
        expected = self._expected(text)
        first = generate(seed)
        if first is None or not first.shape[-1]:
            return first
        _note_chunk_done()  # the first synthesis completed before review starts
        if self.check is None:
            self.check = NarrationCheck(rate, retake=True, reference=lambda path: path)
        if self.check.sample_rate != rate:
            self.check.report["skipped"] += 1
            return first

        self.check.speaker.peer_paths = peers

        def retry():
            if not reference and not target_reference:
                return None
            candidate = (retry_generate or generate)((seed + 1) % (2 ** 31) if seed is not None else None)
            _note_chunk_done()
            # A dub retry must not introduce or worsen timing overflow.
            if slot and candidate is not None and candidate.shape[-1] > max(first.shape[-1], round(rate * slot)):
                return None
            return candidate

        return self.check.review(expected, first, retry, delivery=(target_reference or reference, speed, None))

    def summary(self):
        if self.check is None:
            return {}
        return {k: v for k, v in self.check.report.items() if k != "examples"}
