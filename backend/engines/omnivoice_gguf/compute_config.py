"""GGUF compute overrides and runtime module discovery."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

BACKEND_ENV = "OMNIVOICE_GGUF_BACKEND"
DEVICE_ENV = "OMNIVOICE_GGUF_DEVICE"


class ComputeConfigError(RuntimeError, ValueError):
    """An invalid GGUF device override.

    A ``RuntimeError`` so generation, the load probe and default-engine
    selection report it the way they report every other engine failure,
    and still a ``ValueError`` for callers that validate input.
    """

    def __init__(self, problem: str):
        """Append how to fix the backend / device variables to ``problem``."""
        super().__init__(
            f"{problem}. Fix or clear {BACKEND_ENV} / {DEVICE_ENV} "
            "(for example OMNIVOICE_GGUF_BACKEND=vulkan OMNIVOICE_GGUF_DEVICE=0) "
            "and restart the backend."
        )


def apply_compute_env(env: dict[str, str]) -> dict[str, str]:
    """Translate app overrides into GGML's native device-name environment."""
    from core.device_caps import requested_device_override

    if requested_device_override() == "cpu":
        env["GGML_BACKEND"] = "CPU"
        return env
    backend = env.get(BACKEND_ENV, "").strip().lower()
    index = env.get(DEVICE_ENV, "").strip()
    if not backend or backend == "auto":
        if index:
            raise ComputeConfigError(f"{DEVICE_ENV} requires {BACKEND_ENV}=cuda or vulkan")
        return env
    if backend not in {"cpu", "cuda", "vulkan"}:
        raise ComputeConfigError(f"{BACKEND_ENV} must be auto, cpu, cuda, or vulkan")
    if index and (not index.isascii() or not index.isdecimal()):
        raise ComputeConfigError(f"{DEVICE_ENV} must be a non-negative device index")
    if backend == "cpu" and index:
        raise ComputeConfigError(f"{DEVICE_ENV} is only supported with cuda or vulkan")
    env["GGML_BACKEND"] = (
        "CPU" if backend == "cpu" else
        ("CUDA" if backend == "cuda" else "Vulkan") + str(int(index or "0"))
    )
    return env


def binary_has_vulkan_module(bin_dir: Optional[Path] = None) -> bool:
    """Whether the bundled runtime ships GGML's Vulkan module.

    Vulkan builds use ``GGML_BACKEND_DL`` (``scripts/lib/omnivoice-vulkan.sh``),
    so the GPU backend is a ``ggml-vulkan`` shared library beside the binary;
    its integrity is checked with the rest of the runtime (``bin/checksums``).
    """
    try:
        if bin_dir is None:
            from .backend import _binary_path

            bin_dir = _binary_path().parent
        return any(
            "ggml-vulkan" in p.name.lower() and p.is_file() and p.stat().st_size > 0
            for p in bin_dir.iterdir()
        )
    except OSError:
        return False


def cpu_selection_explicit() -> bool:
    """True when the compute policy explicitly pins the CPU.

    :func:`apply_compute_env` already folds the Settings choice, the
    global ``OMNIVOICE_DEVICE`` pin, the engine-level
    ``OMNIVOICE_GGUF_BACKEND`` override and an ambient native
    ``GGML_BACKEND`` into one effective device, so the question is
    simply "did that resolve to CPU?".

    Deliberately not :func:`automatic_compute_class`: that reports the
    conservative ``cpu`` *tier* for an unverified native GPU too, which
    is a sizing guess rather than a user decision.
    """
    effective = apply_compute_env(os.environ.copy())
    return effective.get("GGML_BACKEND", "").strip().upper() == "CPU"
