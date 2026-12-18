"""Optional output smoothing — HarmoChrono "Voice Clean" on generated speech.

Opt-in (Settings → Performance). The HarmoChrono *weights* are CC BY-NC-SA 4.0
(non-commercial), so they are never bundled: they are downloaded from Hugging
Face only after the user turns the feature on and accepts the licence note.
Runs on CPU through onnxruntime (same behaviour on every OS). Every failure
path returns the input untouched — smoothing must never break a generation.

    pref ``output_smoothing`` (bool) / env ``OMNIVOICE_OUTPUT_SMOOTHING``
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

logger = logging.getLogger("omnivoice.output_smoothing")

PREF_KEY = "output_smoothing"
ENV_KEY = "OMNIVOICE_OUTPUT_SMOOTHING"
PRESET = "se_base_48k"
WEIGHTS_REPO = "https://huggingface.co/VoVanPhuc/HarmoChrono"
LICENSE_NAME = "CC BY-NC-SA 4.0"
# CPU inference runs ~1.5x slower than real time; longer clips would eat the
# generation time budget, so they pass through untouched.
MAX_SECONDS = 120

_TRUE = {"1", "true", "yes", "on"}

_lock = threading.Lock()  # the streaming model is stateful: one clip at a time
_iso = None
_load_failed = False


def is_enabled() -> bool:
    from core import prefs

    raw = prefs.resolve(PREF_KEY, env=ENV_KEY, default=False)
    return raw is True or str(raw).strip().lower() in _TRUE


def is_available() -> bool:
    try:
        import harmochrono  # noqa: F401
    except Exception:
        return False
    return True


def _load(*, download: bool):
    """Return the cached isolator, loading it first if needed. With
    ``download=False`` it only uses weights already in the HF cache."""
    global _iso, _load_failed
    if _iso is not None:
        return _iso
    from harmochrono import VoiceIsolator

    if not download:
        import os

        prev = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            _iso = VoiceIsolator.from_pretrained(preset=PRESET, threads=2)
        finally:
            if prev is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = prev
    else:
        _iso = VoiceIsolator.from_pretrained(preset=PRESET, threads=2)
    _load_failed = False
    return _iso


def download_model() -> None:
    """Fetch + load the weights (user-initiated). Raises on failure."""
    with _lock:
        _load(download=True)


def is_downloaded() -> bool:
    if _iso is not None:
        return True
    try:
        with _lock:
            _load(download=False)
        return True
    except Exception:
        return False


def smooth(audio, sample_rate: int):
    """Denoise a generated clip (torch tensor, ``(T,)`` or ``(C, T)``).

    Returns the same shape/rate/dtype/device; the input unchanged when the
    feature is off, the weights are absent, or anything goes wrong."""
    global _load_failed
    if not is_enabled() or _load_failed:
        return audio
    try:
        import numpy as np
        import torch

        if not torch.is_tensor(audio) or audio.numel() == 0:
            return audio
        if audio.shape[-1] > MAX_SECONDS * sample_rate:
            logger.info("Output smoothing skipped: clip longer than %ds", MAX_SECONDS)
            return audio
        with _lock:
            try:
                iso = _load(download=False)
            except Exception as exc:
                _load_failed = True  # don't retry (and re-log) per generation
                logger.warning(
                    "Output smoothing is on but the model isn't available (%s); "
                    "re-enable it in Settings → Performance to download it.", exc,
                )
                return audio
            native = 48000
            x = audio.detach().to("cpu", torch.float32)
            was_1d = x.ndim == 1
            if was_1d:
                x = x.unsqueeze(0)
            if sample_rate != native:
                import torchaudio.functional as AF

                x = AF.resample(x, sample_rate, native)
            rows = []
            for ch in x.numpy():
                iso.reset()
                out = iso.process_array(np.ascontiguousarray(ch, dtype=np.float32), native)
                rows.append(np.asarray(out, dtype=np.float32).reshape(-1))
            n = min(len(r) for r in rows)
            y = torch.from_numpy(np.stack([r[:n] for r in rows]))
            if sample_rate != native:
                y = AF.resample(y, native, sample_rate)
            # Keep the clip length: the model's delay compensation can be off
            # by a hop, and callers trim/crossfade by sample count.
            T = audio.shape[-1]
            y = y[..., :T] if y.shape[-1] >= T else torch.nn.functional.pad(y, (0, T - y.shape[-1]))
            if not bool(torch.isfinite(y).all()):
                return audio
            if was_1d:
                y = y.squeeze(0)
            return y.to(device=audio.device, dtype=audio.dtype)
    except Exception:
        logger.warning("Output smoothing failed; using the unsmoothed audio", exc_info=True)
        return audio
