"""Compare completed speech spans with the actual input to synthesis, inside the chapter worker."""

from __future__ import annotations

import hashlib
import re
import tempfile
import uuid
from pathlib import Path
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
from services.dub_qc import _TOKEN_RE, word_error_rate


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


class NarrationCheck:
    def __init__(self, sample_rate: int, *, retake: bool, takes: ReviewTakes | None = None,
                 selected: dict[int, str] | None = None) -> None:
        self.takes = takes
        self.selected = dict(selected or {})
        self.applying = selected is not None
        self.index = -1
        self.source = hashlib.sha256(takes.key.encode()) if takes else None
        self.sample_rate = sample_rate
        self.retake = retake
        self.unavailable = False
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

    def review(self, expected: str, audio: Tensor, retry: Callable[[], Tensor | None],
               *, start_s: float = 0) -> Tensor:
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
        # Bound ASR input and quadratic edit distance on unsegmented manuscripts.
        if (
            self.unavailable
            or not expected.strip()
            or len(expected) > 2048
            or audio.shape[-1] > 120 * self.sample_rate
        ):
            report["skipped"] += 1
            return audio
        try:
            heard = self._listen(audio)
        except (ChapterRenderCancelled, InferenceCancelled):
            raise
        except Exception:
            # Avoid reloading an unavailable engine for every line in a chapter.
            self.unavailable = True
            report["skipped"] += 1
            return audio
        report["checked"] += 1
        drift = word_error_rate(expected, heard)
        if not drift:
            return audio
        extra = {}
        if self.retake or (self.takes and len(report["examples"]) < 8):
            _stop_if_abandoned()
            try:
                candidate = retry()
                _stop_if_abandoned()
                if (
                    candidate is not None
                    and 0 < candidate.shape[-1] <= 120 * self.sample_rate
                ):
                    revised = self._listen(candidate)
                    score = word_error_rate(expected, revised)
                    if self.takes:
                        extra = {
                            "take": self.takes.save(self.index, candidate),
                            "span": self.index,
                            "revised": _excerpts(expected, revised)[1],
                        }
                    elif revised and score < drift:
                        audio, heard = candidate, revised
                        report["replaced"] += 1
                        if not score:
                            return audio
            except (ChapterRenderCancelled, InferenceCancelled):
                raise
            except Exception:
                # A failed second take is never grounds to lose a usable first one.
                pass
        report["flagged"] += 1
        if len(report["examples"]) < 8:
            expected, heard = _excerpts(expected, heard)
            report["examples"].append(
                {
                    **extra,
                    "expected": expected,
                    "heard": heard,
                    "start_s": round(start_s, 3),
                }
            )
        return audio
