"""Linked-channel speech levelling after FFmpeg denoising and de-clicking."""

from pathlib import Path
from time import monotonic

import numpy as np
import soundfile as sf


def finish_cleanup(source: Path, destination: Path) -> None:
    """Keep internal pauses and soften low-level sounds between phrases."""
    deadline = monotonic() + 300

    def check_deadline():
        if monotonic() > deadline:
            raise TimeoutError("Speech cleanup timed out")

    with sf.SoundFile(source) as audio:
        step = max(1, audio.samplerate // 50)
        batch = max(1, min(100, 1_000_000 // (step * audio.channels)))
        # Measure in 20 ms windows. A fixed histogram keeps memory independent
        # of recording length, even for long uploads through Tools.
        histogram = np.zeros(121, dtype=np.int64)
        first, last = len(audio), 0
        peak = 0.0
        for block in audio.blocks(
            blocksize=step * batch, dtype="float32", always_2d=True
        ):
            check_deadline()
            offset = audio.tell() - len(block)
            peak = max(peak, float(np.max(np.abs(block))))
            padded = np.pad(block, ((0, -len(block) % step), (0, 0)))
            levels = np.sqrt(
                np.mean(padded.reshape(-1, step, audio.channels) ** 2, axis=(1, 2))
            )
            db = np.clip(-20 * np.log10(levels + 1e-8), 0, 120).astype(int)
            histogram += np.bincount(db, minlength=121)
            active = np.flatnonzero(db < 56)
            if active.size:
                first = min(first, offset + int(active[0]) * step)
                last = offset + (int(active[-1]) + 1) * step

        if last:
            first = max(0, first - 6 * step)
            last = min(len(audio), last + 6 * step)
        else:
            first, last = 0, len(audio)
        # Target -20 dBFS RMS for stronger speech, ignoring silent frames.
        counts = histogram[:56].cumsum()
        reference = (
            10 ** (-np.searchsorted(counts, counts[-1] * 0.2) / 20) if counts[-1] else 0
        )
        gain = min(4, 0.1 / reference, 0.96 / max(peak, 1e-8)) if reference else 1
        audio.seek(first)
        previous = 1.0
        with sf.SoundFile(
            destination, "w", audio.samplerate, audio.channels, subtype="PCM_16"
        ) as out:
            while audio.tell() < last:
                check_deadline()
                frame = audio.read(
                    min(step, last - audio.tell()), dtype="float32", always_2d=True
                )
                level = float(np.sqrt(np.mean(frame**2)))
                # Soft downward expansion reduces quiet breaths and room tails.
                # Ramp back quickly on attacks, never hard-mute a consonant.
                target = (
                    min(1.0, max(0.25, level / (0.25 * reference))) if reference else 1
                )
                ramp = max(1, len(frame) // 5) if target > previous else len(frame)
                frame[:ramp] *= np.linspace(previous, target, ramp)[:, None]
                frame[ramp:] *= target
                out.write(frame * gain)
                previous = target
