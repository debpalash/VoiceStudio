"""Adaptive mains-hum removal and linked-channel speech levelling."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
import soundfile as sf


def _mains_hum_frequencies(audio: sf.SoundFile) -> list[float]:
    """Find persistent narrow mains-frequency peaks across distributed windows.

    A moving speech fundamental is unlikely to occupy the same 1 Hz bin in
    three quarters of the recording. Require a strongly isolated line before
    filtering, so general bass and voice fundamentals remain intact.
    """
    rate = audio.samplerate
    if len(audio) < 3 * rate or rate * audio.channels > 1_000_000 or rate < 1000:
        return []
    frequencies = sorted(set(range(50, 301, 50)) | set(range(60, 301, 60)))
    starts = np.linspace(0, len(audio) - rate, min(12, len(audio) // rate), dtype=int)
    hits = {freq: 0 for freq in frequencies}
    window = np.hanning(rate)[:, None]
    for start in starts:
        audio.seek(int(start))
        block = audio.read(rate, dtype="float32", always_2d=True)
        power = np.max(np.abs(np.fft.rfft(block * window, axis=0)) ** 2, axis=1)
        for freq in frequencies:
            peak = float(np.max(power[freq - 1:freq + 2]))
            surrounding = np.concatenate((power[freq - 9:freq - 3], power[freq + 4:freq + 10]))
            if peak > max(25 * float(np.mean(surrounding)), (rate * 1e-4) ** 2):
                hits[freq] += 1
    persistent = {freq for freq, hit in hits.items() if hit >= 0.75 * len(starts)}
    # Require the mains fundamental as well as any higher lines we suppress.
    # Some recordings contain both frequencies from separate electrical gear.
    return [freq for freq in frequencies if freq in persistent and any(
        base in persistent and freq % base == 0 for base in (50, 60)
    )]


def remove_mains_hum(source: Path, destination: Path) -> bool:
    """Suppress detected 50/60 Hz hum and associated harmonics in bounded blocks."""
    with sf.SoundFile(source) as audio:
        frequencies = _mains_hum_frequencies(audio)
        if not frequencies:
            return False
        from scipy.signal import iirnotch, sosfilt, tf2sos

        # Approximately 3 Hz bandwidth per notch. Leave neighbouring pitches.
        filters = np.vstack([
            tf2sos(*iirnotch(freq, freq / 3, fs=audio.samplerate))
            for freq in frequencies
        ])
        state = np.zeros((len(filters), 2, audio.channels))
        audio.seek(0)
        deadline = monotonic() + 300
        with sf.SoundFile(destination, "w", audio.samplerate, audio.channels, subtype="FLOAT") as output:
            for block in audio.blocks(blocksize=max(1, 65536 // audio.channels), dtype="float32", always_2d=True):
                if monotonic() > deadline:
                    raise TimeoutError("Speech hum removal timed out")
                filtered, state = sosfilt(filters, block, axis=0, zi=state)
                output.write(filtered)
    return True


def finish_cleanup(source: Path, destination: Path, *, remove_hum: bool = False) -> None:
    """Apply the optional mains filter before the usual speech levelling."""
    if not remove_hum:
        _level_cleanup(source, destination)
        return
    with TemporaryDirectory(prefix="vs-dehum-", dir=destination.parent) as folder:
        dehummed = Path(folder) / "dehummed.wav"
        if remove_mains_hum(source, dehummed):
            _level_cleanup(dehummed, destination)
        else:
            _level_cleanup(source, destination)


def _level_cleanup(source: Path, destination: Path) -> None:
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
