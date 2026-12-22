"""GPU diagnostics: join OS hardware, installed Torch and engine routing.

The renderer localizes each verdict. Keep live probes in collect_gpu_report
so callers can also build a report from an explicit snapshot.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from core.device_caps import HostCaps
from core.gpu_inventory import HostGPU, detect_host_gpus
from core.gpu_report_rules import HOST_OPTIONS as _OPTIONS, UNUSABLE_GPU_STATES, _engine_entry, classify_host
from core.scrub import scrub_text


def torch_build() -> dict[str, Any]:
    """``{"kind": "cuda"|"rocm"|"cpu"|"unknown", "version": ...}`` — metadata only."""
    try:
        import torch

        hip = getattr(torch.version, "hip", None)
        cuda = getattr(torch.version, "cuda", None)
        kind = "rocm" if hip else ("cuda" if cuda else "cpu")
        return {
            "kind": kind,
            "version": str(getattr(torch, "__version__", "") or "") or None,
            "runtime": hip or cuda or None,
        }
    except Exception:  # noqa: BLE001 - diagnostics never raise
        return {"kind": "unknown", "version": None, "runtime": None}


def build_gpu_report(
    caps: HostCaps,
    gpus: tuple[HostGPU, ...],
    build: dict[str, Any],
    tts_rows: list[dict],
    asr_rows: list[dict],
    *,
    platform: str | None = None,
    rocm_failed: bool = False,
) -> dict[str, Any]:
    """Assemble the report. Pure — every input is explicit."""
    plat = platform or sys.platform
    host_code, host_params = classify_host(caps, gpus, build, rocm_failed=rocm_failed)
    plat_key = "win32" if plat == "win32" else ("linux" if plat.startswith("linux") else plat)
    options = (
        _OPTIONS.get(f"{host_code}:{plat_key}")
        or _OPTIONS.get(host_code)
        or ()
    )
    if host_code.startswith("amd_") or host_code == "kernels_missing":
        for row in tts_rows:
            if row.get("gguf_device"):
                options = ("vulkan_omnivoice", *options)
                host_params.update(gguf_engine=row["display_name"], gguf_device=row["gguf_device"])
                break
    if host_code == "kernels_missing_legacy":
        # Named from what each engine declares, never a hardcoded list.
        vulkan = sorted({
            str(r.get("display_name") or r.get("id"))
            for r in (*tts_rows, *asr_rows)
            if "vulkan" in (r.get("gpu_compat") or ())
        })
        if vulkan:
            host_params = {**host_params, "vulkan_engines": ", ".join(vulkan)}
        else:
            options = ()
    engines = [
        *(_engine_entry(r, "tts", host_code, self_test_failed=rocm_failed) for r in tts_rows),
        *(_engine_entry(r, "asr", host_code, self_test_failed=rocm_failed) for r in asr_rows),
    ]
    return {
        "platform": plat_key,
        "family": caps.family,
        "device_name": caps.device_name,
        "vram_gb": caps.vram_gb,
        "gpus": [
            {"vendor": g.vendor, "name": g.name, "vram_gb": g.vram_gb}
            for g in gpus
        ],
        "torch": build,
        "state": host_code,
        "params": host_params,
        "options": list(options),
        "engines": engines,
    }


# Written by the desktop runtime setup (electron/src/main/runtime-project.ts) when
# the CUDA 12.6 build it installed for a pre-Volta NVIDIA card could not drive
# it and setup fell back to the CPU build (#4242). Lives beside the venv.
LEGACY_CUDA_FALLBACK_MARKER = ".runtime-torch-fallback"


def legacy_cuda_fallback_reason(prefix: str | None = None) -> str | None:
    """Why the legacy-CUDA install fell back to CPU, or ``None`` (never raises)."""
    try:
        marker = Path(prefix or sys.prefix).parent / LEGACY_CUDA_FALLBACK_MARKER
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text[:300] or None


def _gguf_route(row: dict) -> None:
    """Offer the self-test on a candidate adapter, without claiming GPU use."""
    if row.get("id") != "omnivoice-gguf" or not row.get("available"):
        return
    try:
        from engines.omnivoice_gguf import backend, compute

        if backend._GPU_CRASHED or compute.cpu_selection_explicit():
            row["gguf_cpu_pinned"] = True
        elif row.get("routing_status") in ("cpu_only", "accelerated"):
            adapter = compute.selected_vulkan_adapter()
            if adapter is None:
                return
            name = scrub_text(adapter.name)
            if adapter.vendor == "amd":
                row["gguf_device"] = name
            if row["routing_status"] == "accelerated" and row.get("effective_device") == "vulkan":
                source = compute.vulkan_detection_source()
                if source:
                    row["gguf_vulkan"] = {"name": name, "source": source}
    except Exception:  # noqa: BLE001 - optional metadata must not hide the registry
        pass


def collect_gpu_report() -> dict[str, Any]:
    """Gather live inputs and build the report. Never raises."""
    from core.device_caps import detect_host_caps

    def rows(loader) -> list[dict]:
        try:
            return list(loader())
        except Exception:  # noqa: BLE001 - one broken registry must not blank the report
            return []

    def own_torch_build(rows_: list[dict], registry) -> list[dict]:
        """Mark subprocess engines whose interpreter is not this process's.

        Such an engine imports its own PyTorch build, so the host verdict
        (which describes the parent's build) must not override its routing.
        Asks the cheap ``shares_parent_torch()`` and never ``venv_python()``,
        which for some engines (IndexTTS) probes imports or bootstraps a venv:
        opening Settings must not start an engine setup.

        Also mark the engines whose loader never reads the parent's GPU
        self-test: its failure does not move them to the CPU.
        """
        from services.engine_routing import parent_self_test_policy

        for row in rows_:
            try:
                row["ignores_self_test"] = parent_self_test_policy(registry[row["id"]]) == "independent"
            except Exception:  # noqa: BLE001 - unknown policy: keep the host verdict
                row["ignores_self_test"] = False
            if row.get("isolation_mode") != "subprocess":
                continue
            try:
                shares = bool(registry[row["id"]].shares_parent_torch())
            except Exception:  # noqa: BLE001 - unknown interpreter: assume separate
                shares = False
            row["own_torch_build"] = not shares
        return rows_

    def tts():
        from services.tts_backend import _REGISTRY, list_backends

        entries = own_torch_build(list(list_backends()), _REGISTRY)
        for row in entries:
            _gguf_route(row)
        return entries

    def asr():
        from services.asr_backend import _REGISTRY, list_backends

        return own_torch_build(list(list_backends()), _REGISTRY)

    from core.gpu_self_test import failure_reason

    caps = detect_host_caps()
    report = build_gpu_report(
        caps, detect_host_gpus(), torch_build(), rows(tts), rows(asr),
        rocm_failed=caps.family == "rocm" and failure_reason() is not None,
    )
    for e in report["engines"]:
        if e["reason"]:
            e["reason"] = scrub_text(e["reason"])
    for g in report["gpus"]:
        g["name"] = scrub_text(g["name"])
    fallback = legacy_cuda_fallback_reason()
    if fallback:
        report["torch_fallback"] = scrub_text(fallback)
    return report


__all__ = [
    "UNUSABLE_GPU_STATES", "build_gpu_report", "classify_host",
    "collect_gpu_report", "torch_build",
]
