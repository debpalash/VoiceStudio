"""Select and report the native GGUF adapter independently of PyTorch."""
from __future__ import annotations

import os
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from core.device_caps import HostCaps
    from services.tts_backend import TTSBackend

    from .vulkan_auto import VulkanAdapter

from .compute_config import (
    BACKEND_ENV as BACKEND_ENV,
    DEVICE_ENV as DEVICE_ENV,
    ComputeConfigError as ComputeConfigError,
    apply_compute_env as apply_compute_env,
    binary_has_vulkan_module as binary_has_vulkan_module,
    cpu_selection_explicit as cpu_selection_explicit,
)


def selected_vulkan_adapter() -> Optional["VulkanAdapter"]:
    """The verified Vulkan adapter the native runtime will open, or None.

    None whenever the route is not a verified Vulkan one: an explicit CPU
    choice, an explicit CUDA backend (or an ambient non-Vulkan
    ``GGML_BACKEND``), a binary without the Vulkan module, or no working
    Vulkan driver. With ``OMNIVOICE_GGUF_BACKEND=vulkan`` the requested
    ``Vulkan<N>`` is used; otherwise GGML's own automatic pick (first
    discrete GPU, else first integrated).
    """
    from . import backend as _backend

    if _backend._GPU_CRASHED:  # pinned to the CPU for this session
        return None
    return _configured_vulkan_adapter()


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
    from .vulkan_auto import detect_vulkan_profile

    profile = detect_vulkan_profile()
    return profile.best() if index is None else profile.by_index(index)


def automatic_compute_class() -> str:
    """The quant tier for the automatic policy.

    A verified Vulkan adapter is sized on its effective memory (shared RAM for
    an APU); anything unverified keeps the smallest tier. BF16 (the high tier)
    needs native bfloat16 shaders: without them ggml-vulkan emulates it and
    runs ~1.8x slower than a quantized model (measured on an RX 6700 XT), so an
    adapter without confirmed support stops at Q8_0. Overrides are still
    validated first, and the parent's PyTorch GPU memory is never used as
    evidence about the native process's adapter.
    """
    # The hardware's tier, not the session's CPU pin: after a GPU crash the
    # renders move to the CPU but keep the same quant, so a job's voice does not
    # change between segments.
    adapter = _configured_vulkan_adapter()
    if adapter is None:
        return "cpu"
    from .hardware_probe import _bucket

    tier = _bucket(adapter.effective_vram_mb)
    if tier == "high-vram" and adapter.bf16 is not True:
        return "mid-vram"
    return tier


def runtime_profile(cls: type[TTSBackend], caps: HostCaps) -> dict:
    """Report the native device without inferring it from the parent's torch.

    A verified Vulkan adapter is reported as accelerated (so Compute device
    counts the engine as a GPU engine and generation gets the GPU budget).
    Otherwise the pinned runtime cannot say which device it opened, and the
    unverified route keeps the CPU timeout.
    """
    base = {
        "gpu_compat": cls.gpu_compat,
        "min_vram_gb": float(getattr(cls, "min_vram_gb", 0) or 0),
    }
    try:
        adapter = selected_vulkan_adapter()
    except ComputeConfigError:
        adapter = None
    if adapter is not None and _device_proven():
        return {
            **base,
            "effective_device": "vulkan",
            "routing_status": "accelerated",
            "routing_reason": None,
            "runtime_backend": "vulkan",
            "runtime_device_index": adapter.index,
            "runtime_device_name": adapter.name,
            "runtime_hardware_family": adapter.vendor,
            "runtime_vram_gb": adapter.effective_vram_gb,
            "runtime_device_verified": True,
        }
    return {
        **base,
        "effective_device": "cpu",
        "routing_status": "cpu_only",
        "routing_reason": "Native compute device unverified; using the CPU timeout budget",
        "runtime_backend": None,
        "runtime_device_index": None,
        "runtime_device_name": None,
        "runtime_hardware_family": None,
        "runtime_vram_gb": None,
        "runtime_device_verified": False,
    }


def _device_proven() -> bool:
    """OS inventory alone cannot prove a driver can open the adapter."""
    from .vulkan_auto import detect_vulkan_profile

    return detect_vulkan_profile().source in ("vulkaninfo", "ggml")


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
    from .backend import _make_backend_class
    from services.tts_backend import ensure_engine_licence

    try:
        ensure_engine_licence(_make_backend_class())
    except Exception:  # noqa: BLE001
        return False
    return True


def vulkan_eligible() -> bool:
    """Offer the verified Vulkan runtime on Auto when PyTorch cannot use the GPU."""
    from core.device_caps import requested_device_override
    from .quant_runtime import _runtime

    try:
        return (
            requested_device_override() == "auto"
            and _needs_native_gpu()
            and selected_vulkan_adapter() is not None
            and _device_proven()
            and _runtime()["ready"]
        )
    except Exception:  # noqa: BLE001 - a failed probe must not block engine selection
        return False


def _binary_identity() -> tuple:
    """Invalidate the positive integrity verdict after a runtime replacement."""
    from .backend import _binary_path, _file_identity

    path = _binary_path()
    return (str(path), _file_identity(path), _file_identity(path.parent / "checksums.sha256"),
            _file_identity(path.parent / "ggml-vulkan.dll"),
            _file_identity(path.parent / "libggml-vulkan.so"))
