"""Choose a Drama 3 package and its audio.cpp execution settings together."""
from __future__ import annotations

import logging
import math
import os
from dataclasses import replace

from core import gpu_inventory
from engines.audiocpp import bootstrap as b
from engines.audiocpp.drama3_files import FILES, LFS_SHA256, package_for

logger = logging.getLogger("omnivoice.audiocpp")


def _capacity(gb: float) -> float:
    # Drivers can reserve a few MiB of the advertised capacity.
    if not math.isfinite(gb) or gb <= 0:
        return 0.0
    return math.ceil(gb) if math.ceil(gb) - gb <= 0.125 else gb


def _inventory_gb() -> float:
    gpus = gpu_inventory.detect_host_gpus()
    return _capacity(gpus[0].vram_gb) if len(gpus) == 1 and gpus[0].discrete else 0.0


def _dedicated_gb(selection: b.AudioCPPSelection) -> float:
    device = selection.device
    if device.kind != "GPU" or device.target not in {"vulkan", "cuda", "rocm"}:
        return 0.0
    if selection.verified_vram_gb:
        return _capacity(selection.verified_vram_gb)

    # A CPU-only Torch wheel knows nothing about Vulkan. Only attach OS
    # inventory to an unambiguous native device, never to a registry index.
    def key(name: str) -> str:
        return " ".join(name.casefold().split())

    name = key(device.name)
    peers = [d for d in b.probe_devices() if d.backend == device.backend and key(d.name) == name]
    matches = [gpu for gpu in gpu_inventory.detect_host_gpus() if key(gpu.name) == name]
    if name and len(peers) == len(matches) == 1 and matches[0].discrete:
        return _capacity(matches[0].vram_gb)
    return 0.0


def _options(gb: float, backend: str) -> dict:
    cpu = backend == "cpu"
    small = gb < 12 or cpu
    slots = ((32, 128), (24, 64), (16, 32), (12, 12))
    options = {
        "moe_disk_experts": True,
        "moe_expert_cache_size": next((n for minimum, n in slots if gb >= minimum), 8),
        "moe_cpu_expert_layers": 40 if gb < 8 or cpu else 0,
        "moe_disk_expert_read_threads": 4,
        "fish_drama3.codec_encoder_chunk_samples": 65536,
        "fish_drama3.backbone_prefill_cache_mb": 0 if small else 64,
        "fish_drama3.tower_prefill_cache_mb": 0 if small else 64,
    }
    if small and not cpu:
        options["fish_drama3.codec_backend"] = "cpu"
    elif backend == "vulkan":
        # Avoid incomplete reference encodes on Vulkan (audio.cpp v0.9.7).
        options["fish_drama3.codec_encoder_f32_accumulation"] = True
    return options


def runtime(caps=None):
    """Match the catalogue, routing report and managed server to one device."""
    if caps is None:
        from core.device_caps import detect_host_caps

        caps = detect_host_caps()
    selected = b.resolve_compute_selection(caps, family=b.DRAMA3.family)
    legacy = b.legacy_runtime_version(b.resolve_server_binary())
    if legacy:
        return package_for(0.0, staged=False), selected, {}
    gb = _dedicated_gb(selected)
    selected = replace(selected, verified_vram_gb=gb)
    automatic = getattr(caps, "requested_family", "auto") == "auto" and not os.getenv(b.BACKEND_ENV, "").strip()
    # A name mismatch after installation must not strand the downloaded file.
    # The inventory hint never authorizes staging or a higher-tier download.
    hint = _inventory_gb() if not gb and automatic and selected.device.kind == "GPU" else 0.0
    package = package_for(gb, staged=bool(gb), cache_hint_gb=hint, cpu=selected.device.backend == "cpu")
    if not gb or package.default_package not in FILES:
        return package, selected, {}
    if gb < 8 and automatic:
        cpu = next((d for d in b.probe_devices() if d.backend == "cpu"), None)
        if cpu:
            selected = b.AudioCPPSelection(
                cpu, f"Drama 3 recommends 8 GB for GPU staging. Detected {gb:g} GB, using CPU."
            )
    return package, selected, _options(gb, selected.device.backend)


def current_package() -> b.ModelPackage:
    """The weights catalogue is available before the optional binary is installed."""
    if not b.is_installed():
        from core.device_caps import requested_device_override

        backend = os.getenv(b.BACKEND_ENV, "").strip().lower()
        requested = requested_device_override()
        if (backend or requested) == "cpu":
            return package_for(0.0, staged=False, cpu=True)
        if requested == "auto" and not backend:
            return package_for(_inventory_gb(), staged=False)
    else:
        try:
            return runtime()[0]
        except RuntimeError as exc:
            logger.debug("Drama 3 device unavailable, keeping default package: %s", exc)
    return package_for(0.0, staged=False)


def catalogue_model(model: dict) -> dict:
    """Project the selected package onto the existing licence and install identity."""
    filename = current_package().default_package
    if filename not in FILES:
        filename = b.DRAMA3.default_package
    label, size = FILES[filename]
    return {
        **model,
        "label": f"{model['label']} ({label})",
        "size_gb": round(size / 1024**3, 2),
        "allow_patterns": [filename],
        "required_files": [filename],
        "package_revision": b.DRAMA3.revision,
        "package_sha256": LFS_SHA256[filename],
        "package_bytes": size,
    }
