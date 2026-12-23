"""Advisory scoring for bounded spoken passages. Never persist speaker vectors."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

import numpy as np

from services.audiobook import ChapterRenderCancelled, _note_chunk_done, _stop_if_abandoned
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


def _reference_revision(path):
    try:
        info = os.stat(path)
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except OSError:
        return None


class SpeakerCheck:
    """One local encoder and reference per cast member, scoped to the render."""

    def __init__(self, reference: Callable[[str | None], str | None] | None,
                 *, peers: tuple[str, ...] = (), learn_without_reference=False):
        self.reference = reference
        self.model = None
        self.targets = {}
        self.target_files = {}
        self.peer_paths = peers
        self.peer_targets = {}
        self.peer_files = {}
        self.conflict = False
        self.offset = 0.
        self.unavailable = False
        self.learn_without_reference = learn_without_reference
        self.unenrolled = set()
        self.observations = {}

    def fork(self, reference, *, invalidated: frozenset[str] = frozenset()):
        """Keep unchanged chapter anchors, isolate an abandoned worker's writes."""
        checker = SpeakerCheck(reference, peers=self.peer_paths,
                               learn_without_reference=self.learn_without_reference)
        checker.model = self.model
        checker.targets = {voice: target for voice, target in self.targets.items()
                           if (voice or "") not in invalidated}
        checker.target_files = {voice: file for voice, file in self.target_files.items()
                                if (voice or "") not in invalidated}
        checker.peer_targets = self.peer_targets.copy()
        checker.peer_files = self.peer_files.copy()
        checker.unavailable = self.unavailable
        checker.unenrolled = {voice for voice in self.unenrolled if (voice or "") not in invalidated}
        checker.observations = {voice: values.copy() for voice, values in self.observations.items()
                                if (voice or "") not in invalidated}
        return checker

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

    def _target(self, path):
        import soundfile as sf

        if self.model is None:
            self.model = _load_speaker()
        try:
            with sf.SoundFile(path) as source:
                sr = source.samplerate
                if not 8000 <= sr <= 192000 or source.channels > 8:
                    return None
                ref = source.read(sr * 15, dtype="float32", always_2d=True)
        except RuntimeError:
            # Recorded WebM and uploaded M4A may be unreadable by libsndfile.
            # Decode only the same 15-second prefix, using installed tools.
            import subprocess
            from services.ffmpeg_utils import UPLOAD_FORMATS, find_ffmpeg, local_inputs_only

            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                return None
            sr = 16000
            try:
                result = subprocess.run(
                    local_inputs_only([
                        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                        "-format_whitelist", UPLOAD_FORMATS, "-i", str(path),
                        "-map", "0:a:0", "-t", "15", "-ac", "1", "-ar", str(sr),
                        "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1",
                    ], tool="ffmpeg"),
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    check=True, timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.SubprocessError):
                return None
            return self._encode(np.frombuffer(result.stdout, dtype="<f4"), sr)
        return self._encode(ref.mean(axis=1), sr)

    def _refresh_target(self, key, path, revision, targets, files):
        """Keep one vector per voice/path; discard it when its file changes."""
        identity = (path, revision)
        if files.get(key) == identity:
            return
        # Keep the path for retry, but do not mark an edited revision as
        # enrolled before loading succeeds.
        files[key] = (path, None)
        targets[key] = None
        if revision is not None:
            target = self._target(path)
            # A replacement during decoding must not enroll the old audio
            # under the new file's revision. Retry on the next comparison.
            if target is not None and _reference_revision(path) == revision:
                files[key] = identity
                targets[key] = target

    def _learn(self, voice, actual):
        """Enroll only three mutually similar, intelligible speech windows."""
        history = self.observations.setdefault(voice, [])
        if any(float(prior.dot(actual)) < .5 for prior in history):
            history.clear()
        history.append(actual)
        if len(history) == 3:
            anchor = sum(history)
            self.targets[voice] = anchor / anchor.norm()
            self.observations.pop(voice, None)
            self.unenrolled.discard(voice)

    def compare(self, voice, audio, rate, *, learn=False) -> float | None:
        """Return the weakest valid window, with an independent cast-conflict flag."""
        self.conflict = False
        self.offset = 0.
        if self.unavailable or self.reference is None or audio.shape[-1] < 2 * rate:
            return None
        try:
            revisions = {}
            if voice not in self.targets:
                self.targets[voice] = None
                path = self.reference(voice)
                if path:
                    self.target_files[voice] = (path, None)
                elif self.learn_without_reference:
                    self.unenrolled.add(voice)
            if voice in self.target_files:
                path, _ = self.target_files[voice]
                revision = revisions[path] = _reference_revision(path)
                self._refresh_target(voice, path, revision, self.targets, self.target_files)
            target = self.targets[voice]
            if target is None:
                if not learn or voice not in self.unenrolled:
                    return None
                if self.model is None:
                    self.model = _load_speaker()
            # A weak absolute score alone can miss a line whose voice
            # resembles another enrolled cast member.
            for path in self.peer_paths:
                _stop_if_abandoned()
                revision = _reference_revision(path)
                revisions.setdefault(path, revision)
                try:
                    self._refresh_target(path, path, revision, self.peer_targets, self.peer_files)
                except (ChapterRenderCancelled, InferenceCancelled):
                    raise
                except (OSError, RuntimeError, ValueError):
                    continue
            lowest = None
            for start in range(0, audio.shape[-1], 6 * rate):
                _stop_if_abandoned()
                clip = audio[..., start:start + 6 * rate].detach().float().cpu().numpy()
                if clip.shape[-1] < 2 * rate:
                    continue
                actual = self._encode(clip.reshape(-1, clip.shape[-1]).mean(axis=0), rate)
                _note_chunk_done()
                if actual is None:
                    continue
                if target is None:
                    self._learn(voice, actual)
                    target = self.targets[voice]
                    continue
                score = float(target.dot(actual))
                conflict = any(
                    (other_score := float(other.dot(actual))) >= .5 and other_score - score >= .2
                    for path in self.peer_paths
                    if (other := self.peer_targets.get(path)) is not None
                )
                if lowest is None or score < lowest:
                    lowest = score
                    if not self.conflict:
                        self.offset = start / rate
                if conflict and not self.conflict:
                    self.conflict = True
                    self.offset = start / rate
            # Encoding several speech windows can take seconds. A score
            # against a reference changed during that work cannot guide retakes.
            if any(_reference_revision(path) != revision for path, revision in revisions.items()):
                self.conflict = False
                self.offset = 0.
                return None
            return lowest
        except (ChapterRenderCancelled, InferenceCancelled):
            raise
        except Exception:
            # Missing optional bundle or unreadable reference. Don't keep
            # attempting to load an unavailable engine for every cast member.
            if self.model is None:
                self.unavailable = True
            self.conflict = False
            self.offset = 0.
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


def assess(audio, rate, drift, speaker, voice, *, learn=True):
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
    similarity = speaker.compare(voice, audio, rate, learn=learn and not (drift or issues))
    if similarity is not None and (similarity < .15 or speaker.conflict):
        issues["voice"] = speaker.offset
    return Assessment(drift, similarity, tuple(issues), min(issues.values(), default=0.))
