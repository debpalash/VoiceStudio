"""Compare completed speech spans with the actual input to synthesis, inside the chapter worker."""

from __future__ import annotations

import tempfile
from pathlib import Path

from services.audiobook import (
    ChapterRenderCancelled,
    _note_chunk_done,
    _stop_if_abandoned,
)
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


class NarrationCheck:
    def __init__(self, sample_rate: int, *, retake: bool):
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

    def _listen(self, audio) -> str:
        from services import asr_backend
        from services.audio_io import atomic_save_wav

        if asr_backend.active_backend_id() == "openai-compat-asr":
            raise ValueError("Narration checks need local recognition")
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

    def review(self, expected, audio, retry, *, start_s=0):
        _stop_if_abandoned()
        report = self.report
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
        except ChapterRenderCancelled:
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
        if self.retake:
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
                    if revised and score < drift:
                        audio, heard = candidate, revised
                        report["replaced"] += 1
                        if not score:
                            return audio
            except ChapterRenderCancelled:
                raise
            except Exception:
                # A failed second take is never grounds to lose a usable first one.
                pass
        report["flagged"] += 1
        if len(report["examples"]) < 8:
            expected, heard = _excerpts(expected, heard)
            report["examples"].append(
                {
                    "expected": expected,
                    "heard": heard,
                    "start_s": round(start_s, 3),
                }
            )
        return audio
