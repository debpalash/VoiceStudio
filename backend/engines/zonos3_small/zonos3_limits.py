"""Pins and memory limits of ZONOS3-Small, shared by the app and its sidecar.

Standard library only: the sidecar imports this from its own environment.
"""
from __future__ import annotations

#: Hugging Face weights, pinned (also in config/model_licenses.json).
REPO_ID = "mlx-community/ZONOS3-Small-nvfp4"
REVISION = "e6c2dd6044cc5b5419e3d71c2edeb87c72d4ed96"
#: Every file the runtime opens. A snapshot missing one is not installed.
REQUIRED_FILES = (
    "config.json",
    "tokenizer.json",
    *(f"model-{i:05d}-of-00008.safetensors" for i in range(1, 9)),
    "codec/config.json",
    "codec/model.safetensors",
)
#: The runtime is not in any mlx-audio release: upstream PR
#: Neywa-Labs/mlx-audio#1360, at the reviewed commit.
RUNTIME_REVISION = "c302cc23438b1d43b7c1b492f33b5b85ce422bee"
SAMPLE_RATE = 44100

_GIB = 1024 ** 3
# The model card (the author's numbers on a 64 GB M4 Pro; not measured by us):
# about 41 GB peak, 44 GB with very long inputs. A 48 GB Mac cannot hold that
# under macOS's default GPU wired limit (about three quarters of RAM), and 64 GB
# is the only Mac size the card reports working.
MIN_TOTAL_BYTES = 64 * _GIB
# Free memory needed right before loading: the 41 GB peak plus 1 GB. Less means
# the Mac swaps (or the process is killed) while the 38 GB of weights load.
MIN_AVAILABLE_BYTES = 42 * 10 ** 9

TOO_SMALL = (
    "ZONOS3-Small needs a Mac with 64 GB of memory or more: it uses about 41 GB "
    "while running. Pick another engine on this Mac."
)


def memory_error(total: int, available: int | None = None) -> str | None:
    """A plain refusal when this Mac cannot hold the model, else None."""
    if total < MIN_TOTAL_BYTES:
        return TOO_SMALL
    if available is not None and available < MIN_AVAILABLE_BYTES:
        return (
            f"ZONOS3-Small needs about {MIN_AVAILABLE_BYTES / 1e9:.0f} GB of free "
            f"memory and only {available / 1e9:.0f} GB is free. Close other large "
            "apps, then try again (it needs a 64 GB Mac)."
        )
    return None
