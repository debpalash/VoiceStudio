"""The sidecar install button names the torch the installer actually pins.

On a Windows ROCm host, ``_rocm_index_url`` is None and CosyVoice / VoxCPM2
pin ``+cpu``. The button must not say AMD ROCm. Linux still pins the ROCm
wheel and keeps that label (#4827).
"""
from __future__ import annotations

import pytest

import services.sidecar_install as si


def _host(monkeypatch, platform: str, family: str, *, variant: str | None = None):
    monkeypatch.setattr(si.sys, "platform", platform)
    monkeypatch.setattr(si, "_host_family", lambda: family)
    if variant is None:
        monkeypatch.delenv("OMNIVOICE_TORCH_VARIANT", raising=False)
    else:
        monkeypatch.setenv("OMNIVOICE_TORCH_VARIANT", variant)


def _pinned_cpu(spec) -> bool:
    return any(arg.startswith(("torch==", "torchaudio==")) and arg.endswith("+cpu")
               for arg in si._torch_pin_args(spec))


@pytest.mark.parametrize("engine_id", ["voxcpm2", "cosyvoice"])
def test_windows_rocm_install_is_cpu_while_linux_stays_rocm(monkeypatch, engine_id):
    """Fail-before/pass-after: Windows said AMD ROCm for a CPU pin."""
    _host(monkeypatch, "win32", "rocm", variant="rocm")
    spec = si.get_spec(engine_id)
    assert si._rocm_index_url() is None
    assert _pinned_cpu(spec)
    assert si.install_compute_device(engine_id) == "cpu"

    _host(monkeypatch, "linux", "rocm")
    assert si._spec_rocm_torch_args(spec)
    assert si.install_compute_device(engine_id) == "rocm"


def test_windows_cuda_install_stays_cuda(monkeypatch):
    _host(monkeypatch, "win32", "cuda")
    assert si.install_compute_device("voxcpm2") == "cuda"
    assert si.install_compute_device("cosyvoice") == "cuda"


def test_macos_install_does_not_force_a_cpu_label(monkeypatch):
    _host(monkeypatch, "darwin", "mps")
    assert si.install_compute_device("voxcpm2") is None


def test_windows_rocm_cuda_index_engine_without_a_gpu_index_is_cpu(monkeypatch):
    """MOSS-TTS-Nano takes ROCm on Linux and the CPU wheel when that index is absent."""
    _host(monkeypatch, "win32", "rocm", variant="rocm")
    assert si._spec_rocm_torch_args(si.get_spec("moss-tts-nano")) is None
    assert si.install_compute_device("moss-tts-nano") == "cpu"
    _host(monkeypatch, "linux", "rocm")
    assert si.install_compute_device("moss-tts-nano") == "rocm"


def test_windows_rocm_does_not_relabel_an_engine_that_keeps_upstream_pins(monkeypatch):
    """IndexTTS still follows upstream's own index on Windows, so it is not called CPU."""
    _host(monkeypatch, "win32", "rocm", variant="rocm")
    assert si.install_compute_device("indextts2") is None
    _host(monkeypatch, "linux", "rocm")
    assert si.install_compute_device("indextts2") == "rocm"


def test_list_backends_publishes_the_install_device(monkeypatch):
    from services import tts_backend

    monkeypatch.setattr(si, "install_compute_device", lambda engine_id: "cpu" if engine_id == "voxcpm2" else None)
    rows = {row["id"]: row for row in tts_backend.list_backends()}
    assert rows["voxcpm2"]["install_device"] == "cpu"
    assert rows["omnivoice"]["install_device"] is None
    assert "install_device" in rows["cosyvoice"]
