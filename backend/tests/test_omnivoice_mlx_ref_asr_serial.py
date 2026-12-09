"""Cold concurrent requests must not run the reference recognizer in parallel."""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("mlx_audio")

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402
from services import tts_backend  # noqa: E402


def test_reference_recognizer_runs_one_at_a_time(monkeypatch, tmp_path):
    ref = tmp_path / "r.wav"
    ref.write_bytes(b"RIFF")
    active, peak, lock = [0], [0], threading.Lock()

    def inline(path, text):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return path, "words", None

    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference", inline)
    be = OmniVoiceMLXBackend()
    threads = [
        threading.Thread(target=be._prepare_ref, args=(str(ref), None)) for _ in range(4)
    ]
    [t.start() for t in threads]
    [t.join(5) for t in threads]
    assert peak[0] == 1
