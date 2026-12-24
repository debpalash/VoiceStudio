"""Local ACE Music v1 Flash. The VoiceStudio backend owns the entire worker tree."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

ENGINE = "ace-music-flash"
REPO = "ACE-Music/ACE-Music-V1-Flash"
MLX = sys.platform == "darwin" and platform.machine().lower() == "arm64"
LM = "lm-mlx-4bit" if MLX else "lm"
RATE = 48000
# The files a pre-INT4 install already holds; kept as a valid legacy
# manifest so an existing engine stays usable until its repair/upgrade.
CORE_WEIGHTS = [
    ("LICENSE", 14145),
    ("LICENSE-APACHE-2.0.txt", 11358),
    ("config.json", 1304),
    ("decoder/config.json", 144),
    ("decoder/weights.safetensors", 724341928),
    ("dit/config.json", 2580),
    ("dit/tokenizer/merges.txt", 3353259),
    ("dit/tokenizer/tokenizer.json", 12807982),
    ("dit/tokenizer/tokenizer_config.json", 16709),
    ("dit/tokenizer/vocab.json", 6722759),
    ("dit/weights.safetensors", 5875962576),
    (f"{LM}/chat_template.jinja", 7755),
    (f"{LM}/config.json", 3094 if MLX else 2671),
    (f"{LM}/loop/config.json", 105),
    (f"{LM}/loop/weights.safetensors", 8397032),
    (f"{LM}/model.safetensors", 1096873622 if MLX else 3896914424),
    (f"{LM}/preprocessor_config.json", 390),
    (f"{LM}/processor_config.json", 1192),
    (f"{LM}/tokenizer.json", 26084173),
    (f"{LM}/tokenizer_config.json", 1167),
]
# The published INT4 package the captured-graph language model loads directly
# on a GPU. Without it that runtime packs the BF16 checkpoint as it loads,
# which peaks near an 8 GB card's whole memory. worker.py repeats this list
# (as INT4_WEIGHTS) to refuse a truncated download; a test keeps them equal.
INT4_WEIGHTS = [
    ("chat_template.jinja", 7755),
    ("config.json", 3745),
    ("loop/config.json", 105),
    ("loop/weights.safetensors", 8397032),
    ("model.safetensors", 1945159008),
    ("preprocessor_config.json", 390),
    ("processor_config.json", 1192),
    ("tokenizer.json", 26084173),
    ("tokenizer_config.json", 1167),
]
WEIGHTS = list(CORE_WEIGHTS)
if not MLX:
    WEIGHTS += [(f"lm-int4/{name}", size) for name, size in INT4_WEIGHTS]


def installed() -> bool:
    from services.sidecar_install import get_status

    return get_status(ENGINE)["installed"]


def validate_source(wav, extra_seconds: int) -> None:
    if wav.samplerate != RATE or wav.channels != 2 or len(wav) <= 0:
        raise ValueError("The source must be a stereo 48 kHz music track.")
    if len(wav) + extra_seconds * RATE > 600 * RATE:
        raise ValueError("Keep the extended track within 600 seconds.")


def check_source(path: Path, extra_seconds: int) -> None:
    import soundfile as sf

    with sf.SoundFile(path) as wav:
        validate_source(wav, extra_seconds)


def read_source(path: Path, extra_seconds: int):
    import numpy as np
    import soundfile as sf
    import torch

    with sf.SoundFile(path) as wav:
        validate_source(wav, extra_seconds)
        audio = wav.read(dtype="float32", always_2d=True)
    if not np.isfinite(audio).all():
        raise ValueError("Invalid samples in source track.")
    # Joining accepts a channel-first view and allocates its own output.
    return torch.from_numpy(audio.T)


def extend_track(path: Path, extra_seconds: int, section):
    """Decode and join in one worker so its future never owns the source tensor."""
    return join_sections(read_source(path, extra_seconds), section)


def join_sections(source, section):
    """Preserve the original track and smoothly crossfade into a new section."""
    import torch

    section = section[:, : max(0, 600 * RATE - source.shape[-1])]
    overlap = min(RATE // 2, source.shape[-1] // 2, section.shape[-1] // 2)
    if overlap:
        fade = torch.linspace(0, 1, overlap, dtype=source.dtype, device=source.device)
        transition = source[:, -overlap:] * (1 - fade) + section[:, :overlap] * fade
        pieces = (source[:, :-overlap], transition, section[:, overlap:])
    else:
        pieces = (source, section)
    # Store samples interleaved, as the WAV writer expects, while exposing the
    # channel-first waveform shape used by generation.
    return torch.cat([piece.T for piece in pieces], dim=0).T


def render(**options):
    from services import engine_removal

    # The worker is not a SubprocessBackend, so a delete cannot see it otherwise.
    with engine_removal.using(ENGINE):
        return _render(**options)


def _render(**options):
    import numpy as np
    import soundfile as sf
    import torch
    from core.contained_subprocess import spawn_owned
    from services.inference_cancellation import current_cancellation
    from services.sidecar_install import SPECS, managed_checkout, _venv_python

    root = managed_checkout(SPECS[ENGINE])
    python = _venv_python(root / ".venv")
    scope = current_cancellation()
    env = dict(
        os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONNOUSERSITE="1"
    )
    env.pop("PYTHONPATH", None)
    with tempfile.TemporaryDirectory(prefix="vs-music-") as tmp:
        work = Path(tmp)
        # Keep prompts and lyrics out of command lines, crash reports and shared logs.
        (work / "input.json").write_text(json.dumps(options), encoding="utf-8")
        cmd = [
            str(python),
            str(Path(__file__).with_name("worker.py")),
            str(root / "checkpoints"),
            "mlx" if MLX else "pytorch",
        ]
        proc = spawn_owned(
            cmd,
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while proc.poll() is None:
                if scope and scope.cancelled.is_set():
                    raise RuntimeError("Music generation cancelled")
                try:
                    proc.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    continue
            with contextlib.suppress(OSError, UnicodeError):
                reason = (work / "fallback.txt").read_text(encoding="utf-8")
                logger.warning("ACE Music's INT4 runtime failed (%s); "
                               "used the Transformers language model instead", reason)
            if proc.returncode:
                raise RuntimeError("ACE Music worker failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        (path,) = work.glob("*/music.wav")
        with sf.SoundFile(path) as wav:
            if (
                wav.samplerate != RATE
                or wav.channels != 2
                or not 0 < len(wav) <= 610 * RATE
            ):
                raise ValueError("Invalid music output")
            audio = wav.read(dtype="float32", always_2d=True)
        if not np.isfinite(audio).all():
            raise ValueError("Invalid samples")
        result = torch.from_numpy(audio.T.copy())
        if options.get("capture_score"):
            try:
                score = (work / "score.abc").read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                score = ""
            return result, score
        return result
