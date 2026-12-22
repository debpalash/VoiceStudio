"""Advisory scoring for bounded spoken passages. Never persist speaker vectors."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from services.audiobook import ChapterRenderCancelled
from services.inference_cancellation import InferenceCancelled


def _load_speaker():
    import torch
    from services.diarization_local import cached

    from services.model_acceptance import ensure_accepted

    repo = "pyannote/wespeaker-voxceleb-resnet34-LM"
    path = cached(repo, "pytorch_model.bin")
    ensure_accepted([repo])
    from core.windows_rocm.pipelines import prepare_audio_imports
    from services.asr_backend import WhisperXBackend

    prepare_audio_imports()
    WhisperXBackend._allow_vad_pickle_globals()
    from pyannote.audio import Model

    return Model.from_pretrained(path, map_location=torch.device("cpu")).eval()


class SpeakerCheck:
    """One local encoder and reference per cast member, scoped to the render."""

    def __init__(self, reference: Callable[[str | None], str | None] | None):
        self.reference = reference
        self.model = None
        self.targets = {}

    def _encode(self, samples, rate):
        import torch
        from scipy.signal import resample_poly
        from math import gcd

        # Limit cost and avoid comparing padding or very short interjections.
        frames = samples[:rate * 15]
        size = rate // 10
        frames = frames[:len(frames) // size * size].reshape(-1, size)
        active = frames[np.mean(frames ** 2, axis=1) > 1e-5]
        if len(active) < 20:
            return None
        samples = active[:60].flatten()
        if rate != 16000:
            factor = gcd(rate, 16000)
            samples = resample_poly(samples, 16000 // factor, rate // factor)
        with torch.inference_mode():
            vector = self.model(torch.from_numpy(samples)[None, None]).flatten()
            norm = vector.norm()
            if norm.isfinite() and norm > 1e-6:
                return vector / norm
        return None

    def compare(self, voice, audio, rate) -> float | None:
        if self.reference is None or audio.shape[-1] < 2 * rate:
            return None
        try:
            if voice not in self.targets:
                import soundfile as sf

                self.targets[voice] = None
                path = self.reference(voice)
                if not path:
                    return None
                if self.model is None:
                    self.model = _load_speaker()
                with sf.SoundFile(path) as source:
                    sr = source.samplerate
                    if not 8000 <= sr <= 192000 or source.channels > 8:
                        return None
                    ref = source.read(sr * 15, dtype="float32", always_2d=True)
                self.targets[voice] = self._encode(ref.mean(axis=1), sr)
            target = self.targets[voice]
            if target is not None:
                clip = audio[..., :rate * 15].detach().float().cpu().numpy()
                actual = self._encode(clip.reshape(-1, clip.shape[-1]).mean(axis=0), rate)
                if actual is not None:
                    return float(target.dot(actual))
        except (ChapterRenderCancelled, InferenceCancelled):
            raise
        except Exception:
            # Missing optional bundle or unreadable reference. Don't keep
            # attempting to load an unavailable engine for every cast member.
            if self.model is None:
                self.reference = None
        return None


@dataclass(frozen=True)
class Assessment:
    drift: float
    similarity: float | None
    issues: tuple[str, ...]
    offset: float

    def score(self, pitch=False):
        penalties = {"voice": 35, "clipping": 30, "silence": 20, "invalid": 100}
        return max(0, 100 - round(60 * min(1, self.drift))
                   - sum(penalties[k] for k in self.issues) - 10 * bool(pitch))

    def improves(self, original: Assessment) -> bool:
        if original.similarity is not None and (
            self.similarity is None or self.similarity < original.similarity - 0.05
        ):
            return False
        return (self.drift <= original.drift and not self.issues
                and (self.drift < original.drift or bool(original.issues)))


def assess(audio, rate, drift, speaker, voice):
    if rate < 8000 or not audio.shape[-1]:
        return Assessment(drift, None, (), 0.)
    data = audio.detach().float().cpu().numpy().reshape(-1, audio.shape[-1])
    size = rate // 10
    issues = {}
    invalid = np.flatnonzero(~np.isfinite(data).all(axis=0))
    if invalid.size:
        return Assessment(drift, None, ("invalid",), float(invalid[0]) / rate)
    # Require repeated saturation in one window. An isolated peak is normal.
    peaks = np.abs(data).max(axis=0)
    clips = np.add.reduceat(peaks >= .999, np.arange(0, len(peaks), size))
    if np.any(clips >= 12):
        issues["clipping"] = int(np.argmax(clips >= 12)) * size / rate
    # Only count silence bounded by speech within this passage. Paragraph
    # gaps and explicit editor pauses are added outside the spoken spans.
    frames = peaks[:len(peaks) // size * size].reshape(-1, size)
    active = np.flatnonzero(np.mean(frames ** 2, axis=1) > 1e-5)
    gaps = np.flatnonzero(np.diff(active) >= 21)
    if gaps.size:
        issues["silence"] = int(active[gaps[0]] + 1) * size / rate
    similarity = speaker.compare(voice, audio, rate)
    if similarity is not None and similarity < .15:
        issues["voice"] = 0.
    return Assessment(drift, similarity, tuple(issues), min(issues.values(), default=0.))
