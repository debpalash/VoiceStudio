"""Shared runtime profile and timeout memory floor for audio.cpp engines."""
from __future__ import annotations


def _device_min_vram_gb(device, floor_gb: float = 6.0) -> float:
    """Dedicated-memory comfort floor for one discovered native device."""
    return floor_gb if (
        device
        and device.kind == "GPU"
        and (
            device.backend == "vulkan"
            or device.hardware_family in {"cuda", "rocm"}
        )
    ) else 0.0


def compute_profile(cls, caps) -> dict:
    from dataclasses import replace

    from engines.audiocpp import bootstrap
    from services.engine_routing import low_vram_caveat

    try:
        package, selection, _ = cls._runtime(caps)
        targets = bootstrap.runtime_targets()
    except RuntimeError as exc:
        return {
            "gpu_compat": cls.gpu_compat,
            "min_vram_gb": 0.0,
            "effective_device": "cpu",
            "routing_status": "unavailable",
            "routing_reason": str(exc),
            "runtime_backend": None,
            "runtime_device_index": None,
            "runtime_device_name": None,
            "runtime_hardware_family": None,
            "runtime_vram_gb": None,
            "runtime_device_verified": False,
        }
    selected = selection.device
    accelerated = selected.target != "cpu"
    min_vram_gb = _device_min_vram_gb(selected, floor_gb=package.min_vram_gb)
    dedicated = min_vram_gb > 0
    reason = selection.fallback_reason
    if accelerated and dedicated and reason is None:
        selected_caps = replace(
            caps,
            device_name=selected.name,
            vram_gb=selection.verified_vram_gb,
        )
        reason = low_vram_caveat(
            selected_caps,
            min_vram_gb,
            family=selected.hardware_family,
            vram_gb=selection.verified_vram_gb,
        )
    status = "accelerated" if accelerated else (
        "cpu_fallback" if selection.fallback_reason else "cpu_only"
    )
    return {
        "gpu_compat": targets,
        "min_vram_gb": min_vram_gb,
        "effective_device": selected.target,
        "routing_status": status,
        "routing_reason": reason,
        "runtime_backend": selected.backend,
        "runtime_device_index": selected.index,
        "runtime_device_name": selected.name,
        "runtime_hardware_family": selected.hardware_family,
        "runtime_vram_gb": selection.verified_vram_gb,
        "runtime_device_verified": selection.verified_vram_gb > 0,
    }
