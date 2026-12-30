"""Select and report the native GGUF adapter independently of PyTorch."""
from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from types import ModuleType

    from core.device_caps import HostCaps
    from services.tts_backend import TTSBackend

    from .vulkan_auto import VulkanAdapter, VulkanProfile

from .compute_config import (
    BACKEND_ENV, DEVICE_ENV, ComputeConfigError, apply_compute_env,
    cpu_selection_explicit, runtime_problem,
)

__all__ = [
    "BACKEND_ENV", "DEVICE_ENV", "ComputeConfigError", "apply_compute_env",
    "binary_has_vulkan_module", "cpu_selection_explicit", "selected_vulkan_adapter",
    "automatic_compute_class", "runtime_profile", "vulkan_eligible", "native_profile",
    "runtime_status", "vulkan_detection_source", "bind_runtime",
]


_runtime: ModuleType


def bind_runtime(backend: ModuleType) -> None:
    """Share the live crash flag and binary checks without importing the backend here."""
    global _runtime
    _runtime = backend


def binary_has_vulkan_module(bin_dir: Path | None = None) -> bool:
    """GGML loads the native Vulkan module from beside the executable."""
    try:
        directory = bin_dir or _runtime._binary_path().parent
        return any(
            "ggml-vulkan" in p.name.lower() and p.is_file() and p.stat().st_size > 0
            for p in directory.iterdir()
        )
    except OSError:
        return False


def _bundled_devices() -> list[dict]:
    from .ggml_probe import bundled_devices

    return bundled_devices(_runtime)


def native_profile() -> VulkanProfile:
    """Share one cached, bundle-aware probe across routing, offers and the picker."""
    from .vulkan_auto import detect_vulkan_profile

    # The probe trusts only an intact bundle, so repairing it must ask again.
    # Failed checks are never cached, which also catches a repaired library
    # that leaves the executable itself unchanged.
    try:
        bundle = (_binary_identity(), runtime_status()["ready"])
    except Exception:  # noqa: BLE001 - an unresolvable bundle has no native probe
        bundle = None
    return detect_vulkan_profile(_bundled_devices, bundle)


def selected_vulkan_adapter() -> Optional["VulkanAdapter"]:
    """The configured adapter unless the runtime switched to CPU after a crash."""
    return None if _runtime._GPU_CRASHED else _configured_vulkan_adapter()


def _configured_vulkan_adapter() -> Optional["VulkanAdapter"]:
    """:func:`selected_vulkan_adapter` without the session's GPU-crash pin."""
    effective = apply_compute_env(os.environ.copy())
    ggml = effective.get("GGML_BACKEND", "").strip()
    index: Optional[int] = None
    if ggml:
        if not ggml.lower().startswith("vulkan") or not ggml[6:].isdecimal():
            return None
        index = int(ggml[6:])
    if not binary_has_vulkan_module():
        return None
    profile = native_profile()
    return profile.best() if index is None else profile.by_index(index)


def automatic_compute_class() -> str:
    """Size by adapter memory, retaining the same weights across a CPU retry.

    GGML emulates BF16 slowly without native shaders, so cap that case at Q8_0.
    """
    adapter = _configured_vulkan_adapter()
    if adapter is None:
        return "cpu"
    from .hardware_probe import _bucket

    tier = _bucket(adapter.effective_vram_mb)
    if tier == "high-vram" and adapter.bf16 is not True:
        return "mid-vram"
    return tier


def runtime_profile(cls: type[TTSBackend], caps: HostCaps) -> dict:
    """Keep the CPU timeout until native enumeration confirms the adapter."""
    try:
        adapter = selected_vulkan_adapter()
    except ComputeConfigError:
        adapter = None
    if adapter and not vulkan_detection_source():
        adapter = None
    return {
        "gpu_compat": cls.gpu_compat,
        "min_vram_gb": float(getattr(cls, "min_vram_gb", 0) or 0),
        "effective_device": "vulkan" if adapter else "cpu",
        "routing_status": "accelerated" if adapter else "cpu_only",
        "routing_reason": None if adapter else "Native compute device unverified; using the CPU timeout budget",
        "runtime_backend": "vulkan" if adapter else None,
        "runtime_device_index": adapter.index if adapter else None,
        "runtime_device_name": adapter.name if adapter else None,
        "runtime_hardware_family": adapter.vendor if adapter else None,
        "runtime_vram_gb": adapter.effective_vram_gb if adapter else None,
        "runtime_device_verified": adapter is not None,
    }


def vulkan_detection_source() -> str | None:
    """OS inventory alone cannot prove a driver can open the adapter."""
    source = native_profile().source
    return source if source in ("vulkaninfo", "ggml") else None


def _needs_native_gpu() -> bool:
    """Use only the completed PyTorch verdict, without waiting on the self-test."""
    from core.device_caps import cuda_forced, detect_host_caps
    from core.gpu_self_test import failure_reason

    family = detect_host_caps().family
    return family == "cpu" or (
        family == "rocm" and not cuda_forced() and failure_reason() is not None
    )


def _licence_accepted() -> bool:
    """Whether the GGUF model licence is accepted. Uncached: it can change at any time."""
    from services.tts_backend import ensure_engine_licence

    try:
        ensure_engine_licence(_runtime._make_backend_class())
    except Exception:  # noqa: BLE001
        return False
    return True


def vulkan_eligible() -> bool:
    """Offer the verified Vulkan runtime on Auto when PyTorch cannot use the GPU."""
    from core.device_caps import requested_device_override

    try:
        return (
            requested_device_override() == "auto"
            and _needs_native_gpu()
            and selected_vulkan_adapter() is not None
            and vulkan_detection_source() is not None
            and runtime_status()["ready"]
        )
    except Exception:  # noqa: BLE001 - a failed probe must not block engine selection
        return False


def _binary_identity() -> tuple:
    """Invalidate the positive integrity verdict after a runtime replacement."""
    path = _runtime._binary_path()
    files = (path, path.parent / "checksums.sha256", path.parent / "ggml-vulkan.dll",
             path.parent / "libggml-vulkan.so")
    return (str(path), *(_runtime._file_identity(p) for p in files))


def _start_failed() -> bool:
    """A start that failed after the check overrides it, although no file changed."""
    path = str(_runtime._binary_path())
    return path in _runtime._CPU_INCOMPATIBLE or path in _runtime._LIBRARIES_MISSING


_RUNTIME_CACHE: dict[tuple, dict] = {}


def runtime_status() -> dict:
    """Share successful binary verification across the picker and GPU offer.

    Polling during downloads must not hash the bundle every 1.5 s. Repairing
    a library can leave the binary unchanged, so always recheck failures.
    """
    try:
        key = None if _start_failed() else _binary_identity()
    except Exception:  # noqa: BLE001 - an unresolvable path is not cached
        key = None
    cached = _RUNTIME_CACHE.get(key) if key else None
    if cached:
        return dict(cached)
    ok, reason = _runtime._make_backend_class()._binary_status()
    result = {
        "ready": ok,
        "problem": None if ok else runtime_problem(reason),
        "vulkan_module": binary_has_vulkan_module(),
    }
    if key and ok:
        _RUNTIME_CACHE.clear()
        _RUNTIME_CACHE[key] = result
    return dict(result)
