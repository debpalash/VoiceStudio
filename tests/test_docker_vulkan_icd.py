"""#4697: the audio.cpp Linux prebuilt segfaults when no Vulkan ICD exists.

It crashes before it can fall back to CPU, even with ``--backend cpu``, so the
runtime image must ship an ICD (Mesa's lavapipe works without a GPU) and let
the NVIDIA toolkit mount the host's Vulkan ICD.
"""
from pathlib import Path
import re

DOCKERFILE = Path(__file__).resolve().parents[1] / "deploy" / "Dockerfile"


def _runtime_stage() -> str:
    text = DOCKERFILE.read_text(encoding="utf-8")
    start = text.index("FROM ${BASE_IMAGE} AS runtime")
    nxt = re.search(r"^FROM ", text[start + 1:], re.M)
    return text[start: start + 1 + nxt.start()] if nxt else text[start:]


def test_runtime_image_ships_a_vulkan_icd():
    stage = _runtime_stage()
    logical = stage.replace("\\\n", " ")  # join continuation lines
    installs = [line for line in logical.splitlines() if "apt-get install" in line]
    assert any("mesa-vulkan-drivers" in block for block in installs)


def test_nvidia_toolkit_mounts_the_vulkan_icd():
    stage = _runtime_stage()
    caps = re.search(r"^ENV NVIDIA_DRIVER_CAPABILITIES=(\S+)", stage, re.M)
    assert caps, "runtime stage must set NVIDIA_DRIVER_CAPABILITIES"
    assert {"compute", "utility", "graphics"} <= set(caps.group(1).split(","))
