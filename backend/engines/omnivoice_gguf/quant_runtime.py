"""Local GGUF runtime, hardware and installed weight checks for the model picker."""
from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger("omnivoice.gguf.quants")


def _in_use(revision: str) -> tuple[Optional[str], Optional[str]]:
    """``(base, problem)``: the pair generation would load right now without
    downloading, or why it cannot."""
    try:
        from .backend import _make_backend_class

        _base, _tok, entry = _make_backend_class()()._resolve_quant_paths(download=False)
        return entry.get("base"), None
    except Exception:  # noqa: BLE001 - reported as a code, not raised
        # The exception text can carry local paths; the API returns a fixed
        # code and the details stay in the log.
        logger.debug("OmniVoice GGUF weights not resolvable", exc_info=True)
        return None, "weights_unavailable"


def _cpu_env() -> str | None:
    """Identify a CPU override without disclosing any environment values."""
    from core.device_caps import requested_device_override
    from .compute import BACKEND_ENV

    if requested_device_override() == "cpu":
        return "OMNIVOICE_DEVICE" if os.environ.get("OMNIVOICE_DEVICE", "").strip().lower() == "cpu" else None
    return BACKEND_ENV if os.environ.get(BACKEND_ENV, "").strip().lower() == "cpu" else "GGML_BACKEND"


def _hardware() -> dict:
    """The adapter the engine will open, as the picker shows it. Never raises."""
    from .compute import cpu_selection_explicit, selected_vulkan_adapter
    from .vulkan_auto import detect_vulkan_profile

    try:
        adapter = selected_vulkan_adapter()
        cpu_pinned = cpu_selection_explicit()
    except Exception:  # noqa: BLE001 - an invalid override is reported by generate
        adapter, cpu_pinned = None, False
    profile = None if cpu_pinned else detect_vulkan_profile()
    if profile and profile.source == "os":
        # Inventory memory sizes the quant but does not confirm the driver.
        adapter = None
    return {
        "backend": "vulkan" if adapter else "cpu" if cpu_pinned else "unverified",
        "cpu_pinned": cpu_pinned,
        "cpu_env": _cpu_env() if cpu_pinned else None,
        "device": adapter.ggml_name if adapter else None,
        "gpu_name": adapter.name if adapter else None,
        "vendor": adapter.vendor if adapter else None,
        "device_type": adapter.device_type if adapter else None,
        "dedicated_vram_gb": adapter.dedicated_vram_gb if adapter else None,
        "effective_vram_gb": adapter.effective_vram_gb if adapter else None,
        "shared_memory": adapter.shared_memory if adapter else False,
        "native_bf16": adapter.bf16 if adapter else None,
        "system_ram_gb": profile.system_ram_gb if profile else 0.0,
        "probe_source": profile.source if profile else "none",
    }


_RUNTIME_CACHE: dict[tuple, dict] = {}


def _runtime() -> dict:
    """Is the native binary usable — kept apart from the weights so the UI
    can say which of the two files is missing.

    ``_binary_status`` hashes the binary against its manifest, and the picker
    polls this every 1.5 s during a download, so the answer is cached per
    binary (path, size, mtime): replacing the binary invalidates it.
    """
    from .compute import _binary_identity

    try:
        key = _binary_identity()
    except Exception:  # noqa: BLE001 - an unresolvable path is not cached
        key = None
    cached = _RUNTIME_CACHE.get(key) if key else None
    if cached:
        return dict(cached)
    result = _runtime_uncached()
    # Only a ready runtime is cached: the fixes a problem asks for (allowing a
    # quarantined file, repairing a library) do not change the binary's
    # identity, so a cached failure would outlive them.
    if key is not None and result["ready"]:
        _RUNTIME_CACHE.clear()
        _RUNTIME_CACHE[key] = result
    return dict(result)


def _runtime_uncached() -> dict:
    """Classify ``_binary_status`` into a problem code the UI can translate."""
    from .backend import _make_backend_class
    from .compute import binary_has_vulkan_module

    ok, reason = _make_backend_class()._binary_status()
    text = (reason or "").lower()
    if ok:
        problem = None
    elif "binary missing" in text:
        problem = "missing"
    elif "not a usable executable" in text:
        problem = "placeholder"
    elif "checksum" in text or "could not be verified" in text:
        problem = "integrity"
    elif "quarantined" in text:
        problem = "quarantined"
    else:
        problem = "other"
    return {"ready": ok, "problem": problem, "vulkan_module": binary_has_vulkan_module()}
