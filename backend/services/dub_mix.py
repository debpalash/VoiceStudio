"""The disk-backed mix of a dub track, and its bounded-memory PCM encoding."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

_RESERVE_CHUNK_BYTES = 4 * 1024 * 1024


def reserve_mix(path: str, samples: int, cancelled: Callable[[], bool] = lambda: False) -> None:
    """Fill ``path`` with a silent float32 mix of ``samples``, ready to be mapped.

    The zeros are written, not implied by the file's size. A sparse file gets its
    space while the mix is written through the map, where a full disk cannot raise:
    Linux kills the process (SIGBUS) and macOS drops the sound without a word.
    Here it is an ``OSError`` like any other. ``cancelled`` is asked between chunks:
    a slow drive must not hold up a shutdown for a file nobody will use.
    """
    size = samples * np.dtype(np.float32).itemsize
    zeros = bytes(min(size, _RESERVE_CHUNK_BYTES))
    with open(path, "r+b") as handle:
        for start in range(0, size, _RESERVE_CHUNK_BYTES):
            if cancelled():
                return
            handle.write(zeros[: size - start])


def pcm16_chunks(samples, chunk_samples: int, *, prevent_clipping: bool = False):
    """Encode mono samples in bounded chunks, optionally preserving mix peaks.

    A single attenuation factor for the whole track preserves waveform shape
    and avoids volume jumps between chunks. Safe mixes are never amplified.
    The extra read pass keeps working memory bounded for disk-backed tracks.
    """
    if chunk_samples <= 0:
        raise ValueError("chunk_samples must be positive")

    def blocks():
        for start in range(0, len(samples), chunk_samples):
            block = np.array(samples[start:start + chunk_samples], dtype=np.float32)
            yield np.nan_to_num(block, nan=0.0, posinf=1.0, neginf=-1.0)

    gain = 1.0
    if prevent_clipping:
        loudest = max((float(np.abs(block).max()) for block in blocks() if block.size), default=0.0)
        if loudest > 1.0:
            gain = 1.0 / loudest
    for block in blocks():
        yield (np.clip(block * gain, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
