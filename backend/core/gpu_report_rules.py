"""Host and per-engine routing verdicts for the GPU acceleration report."""
from __future__ import annotations

import re
from typing import Any

from core.device_caps import (
    ACCELERATOR_PRIORITY, KERNEL_RISK_MARKER, HostCaps, cuda_forced, is_legacy_nvidia_arch,
)
from core.gpu_inventory import HostGPU, pick_for_build

_PYTORCH_FAMILIES = frozenset(ACCELERATOR_PRIORITY)


# Host states in which a physical GPU exists that PyTorch cannot drive.
UNUSABLE_GPU_STATES = frozenset({
    "amd_cuda_build",
    "amd_cpu_build",
    "amd_rocm_no_device",
    "nvidia_cpu_build",
    "nvidia_cuda_unavailable",
    "nvidia_rocm_build",
    "intel_unsupported",
    "kernels_missing",
    "kernels_missing_legacy",
})

#: What the user can honestly do about each host state, most useful first. Each
#: is an i18n suffix (``settings.gpu_report_option_<code>``).
HOST_OPTIONS: dict[str, tuple[str, ...]] = {
    # Windows: only these two exist. DirectML is not offered: torch-directml
    # needs torch 2.4.x, which the engines here no longer support.
    "amd_cuda_build:win32": ("vulkan_engines", "rocm_windows_manual"),
    "amd_cpu_build:win32": ("vulkan_engines", "rocm_windows_manual"),
    "amd_rocm_no_device:win32": ("rocm_windows_manual",),
    "amd_cuda_build:linux": ("rocm_variant_linux", "vulkan_engines"),
    "amd_cpu_build:linux": ("rocm_variant_linux", "vulkan_engines"),
    "amd_rocm_no_device:linux": ("rocm_device_access",),
    "nvidia_cpu_build": ("reinstall_cuda_torch",),
    "nvidia_cuda_unavailable": ("update_nvidia_driver",),
    # The wheel is right, the card's architecture is not in it: a driver
    # update cannot add the missing kernels, so it is not offered (#3067).
    "kernels_missing": ("install_matching_torch",),
    # Pre-Volta (Maxwell/Pascal): no CUDA build of this PyTorch covers the card,
    # so only the engines with their own Vulkan runtime can use it.
    "kernels_missing_legacy": ("vulkan_engines_any",),
}

_KERNEL_RISK_ARCH = re.compile(r"\((sm_\d+[a-z]?)\)")


def _legacy_nvidia_card(caps: HostCaps) -> bool:
    """True when the kernel-risk note names a pre-Volta ``sm_`` architecture."""
    for note in caps.notes:
        if KERNEL_RISK_MARKER in note:
            m = _KERNEL_RISK_ARCH.search(note)
            if m and is_legacy_nvidia_arch(m.group(1)):
                return True
    return False


def classify_host(
    caps: HostCaps,
    gpus: tuple[HostGPU, ...],
    build: dict[str, Any],
    *,
    rocm_failed: bool = False,
) -> tuple[str, dict[str, Any]]:
    """``(state_code, params)`` — why this host is, or is not, GPU-accelerated."""
    if not caps.probe_ok:
        return "probe_failed", {}
    if caps.requested_family == "cpu" and (
        len(caps.available_families) > 1 or getattr(caps, "gpu_probe_skipped", False)
    ):
        # The user pinned the compute device to the CPU, so the GPU is not
        # used at all - whatever the wheel can or cannot do with the card.
        # A pinned host is no longer probed (#4006), so its accelerators are
        # unknown rather than absent: still the user's choice, not a failure.
        return "pinned_cpu", {}

    kind = build.get("kind")
    # Diagnose the card this build was meant to drive: on a Radeon + GeForce
    # host a CUDA build that finds nothing is an NVIDIA problem, not an AMD one.
    card = pick_for_build(gpus, str(kind))
    params = {"build": kind, "torch": build.get("version")}
    if caps.family == "rocm" and rocm_failed:
        if cuda_forced():
            return "accelerated_caveat", {"family": caps.family, "device": caps.device_name}
        name = caps.device_name or (card.name if card else "")
        return "amd_rocm_no_device", {"gpu": name, **params}

    # Missing kernels rule out this build, even if the driver saw the card.
    # An unrelated working accelerator (XPU, MPS) is still fine.
    if (
        any(KERNEL_RISK_MARKER in n for n in caps.notes)
        and not cuda_forced()
        and caps.family in ("cuda", "rocm", "cpu")
    ):
        return ("kernels_missing_legacy" if _legacy_nvidia_card(caps) else "kernels_missing"), {
            # The probed device is the one the kernel check tested. The
            # inventory only knows the cards the OS lists, and on a multi-GPU
            # host its first card of this vendor is not necessarily device 0.
            "gpu": caps.device_name or (card.name if card is not None else ""),
            **params,
        }

    if caps.family != "cpu":
        if any(KERNEL_RISK_MARKER in n for n in caps.notes):
            # The user forced CUDA (OMNIVOICE_FORCE_CUDA), so the engine runs
            # on the GPU and may fail at kernel launch: a caveat, not a host
            # that cannot use its card.
            return "accelerated_caveat", {"family": caps.family, "device": caps.device_name}
        return "accelerated", {"family": caps.family, "device": caps.device_name}

    if card is not None and card.vendor == "amd":
        code = {
            "cuda": "amd_cuda_build",
            "rocm": "amd_rocm_no_device",
        }.get(str(kind), "amd_cpu_build")
        return code, {"gpu": card.name, **params}
    if card is not None and card.vendor == "nvidia":
        code = {
            "cpu": "nvidia_cpu_build",
            "unknown": "nvidia_cpu_build",
            "rocm": "nvidia_rocm_build",
        }.get(str(kind), "nvidia_cuda_unavailable")
        return code, {"gpu": card.name, **params}
    if card is not None:
        return "intel_unsupported", {"gpu": card.name}
    return "no_gpu", {}


def _torch_unusable(host_code: str, compat: tuple) -> str:
    if host_code.startswith("amd_"):
        return "host_gpu_unusable_rocm" if "rocm" in compat else "host_gpu_unusable_no_amd_path"
    return "host_gpu_unusable"


def _engine_entry(
    row: dict, kind: str, host_code: str, *, self_test_failed: bool = False,
) -> dict[str, Any]:
    compat = tuple(row.get("gpu_compat") or ())
    status = row.get("routing_status")
    device = row.get("effective_device") or "cpu"
    params: dict[str, Any] = {}
    if not row.get("available"):
        code, params = "not_installed", {"needs": ", ".join(compat)}
    elif status == "accelerated":
        # Native and sidecar builds can use a GPU that parent Torch cannot.
        targets = {t for t in compat if t != "cpu"}
        rides_on_pytorch = bool(targets) and targets <= _PYTORCH_FAMILIES
        if (
            host_code in UNUSABLE_GPU_STATES
            and rides_on_pytorch
            and not row.get("runtime_backend")
            # A sidecar in its own venv (IndexTTS) has its own PyTorch build,
            # so the parent's missing kernels say nothing about its device.
            and not row.get("own_torch_build")
            # The self-test verdict moves only engines whose loader reads it.
            and not (self_test_failed and row.get("ignores_self_test"))
        ):
            device, code = "cpu", _torch_unusable(host_code, compat)
        else:
            code = "gpu_caveat" if row.get("routing_reason") else "gpu"
            params = {"device": device}
    elif status == "unknown":
        code = "unknown"
    elif status == "unavailable":
        code, params = "needs_accelerator", {"needs": ", ".join(compat)}
    elif compat == ("cpu",):
        code = "cpu_by_design"
    elif row.get("gguf_cpu_pinned"):
        code = "pinned_cpu"
    elif status == "cpu_fallback" and row.get("id") == "audiocpp-drama3":
        # Drama 3 can choose CPU for low VRAM even on a supported GPU.
        code = "cpu"
    elif host_code.startswith("amd_") and "vulkan" in compat:
        # A CPU timeout budget for unverified native execution proves neither
        # CPU execution nor a missing AMD path. Keep a real fallback distinct.
        if status == "cpu_fallback" or row.get("runtime_backend"):
            code = "cpu"
        else:
            code = device = "unknown"
    elif host_code in UNUSABLE_GPU_STATES:
        code = _torch_unusable(host_code, compat)
    elif host_code == "pinned_cpu":
        code = "pinned_cpu"
    elif status == "cpu_fallback":
        code = "no_family_path"
    else:
        code = "no_gpu"
    return {
        "id": row.get("id"),
        "name": row.get("display_name") or row.get("id"),
        "kind": kind,
        "available": bool(row.get("available")),
        "gpu_compat": list(compat),
        "device": device,
        "status": status,
        "code": code,
        "params": params,
        "reason": row.get("routing_reason"),
        **({"vulkan": row["gguf_vulkan"]} if "gguf_vulkan" in row else {}),
    }
