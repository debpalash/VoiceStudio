"""Vulkan can be available even without Vulkan Tools or a usable PyTorch GPU."""
import importlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

RX = "AMD Radeon RX 6600 XT"
LINE = f"ggml_vulkan: 0 = {RX} (AMD proprietary driver) | uma: 0 | fp16: 1"


def test_public_backend_exports_the_same_device_overrides_as_compute():
    from engines.omnivoice_gguf import OmniVoiceGGUFBackend, backend, compute

    assert OmniVoiceGGUFBackend is backend.OmniVoiceGGUFBackend
    assert {"BACKEND_ENV", "DEVICE_ENV"} <= set(backend.__all__)
    assert backend.BACKEND_ENV == compute.BACKEND_ENV == "OMNIVOICE_GGUF_BACKEND"
    assert backend.DEVICE_ENV == compute.DEVICE_ENV == "OMNIVOICE_GGUF_DEVICE"


@pytest.fixture(params=["win32", "linux"])
def host(monkeypatch, tmp_path, request):
    gguf = "engines.omnivoice_gguf."
    auto = importlib.import_module(gguf + "vulkan_auto")
    compute = importlib.import_module(gguf + "compute")
    backend = importlib.import_module(gguf + "backend")
    probe = importlib.import_module(gguf + "ggml_probe")
    monkeypatch.setattr(probe, "sys", SimpleNamespace(platform=request.param, executable=sys.executable))
    caps = importlib.import_module("core.device_caps")
    inventory = importlib.import_module("core.gpu_inventory")
    for key in ("GGML_BACKEND", "OMNIVOICE_GGUF_BACKEND", "OMNIVOICE_GGUF_DEVICE",
                "OMNIVOICE_FORCE_CUDA", "OMNIVOICE_TTS_BACKEND"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OMNIVOICE_DEVICE", "auto")
    monkeypatch.setenv("OMNIVOICE_GGUF_BIN_DIR", str(tmp_path))
    name = "ggml-vulkan.dll" if request.param == "win32" else "libggml-vulkan.so"
    (tmp_path / name).write_bytes(b"fixture")
    state = SimpleNamespace(family="cpu", compute=compute, backend=backend,
                            calls=[], output=LINE, count="1", code=0, valid=True)
    monkeypatch.setattr(backend, "_load_checksum_manifest",
                        lambda: {p.name: "digest" for p in tmp_path.iterdir()})
    monkeypatch.setattr(backend._make_backend_class(), "_binary_status",
                        classmethod(lambda cls: (state.valid, "")))
    monkeypatch.setattr(backend, "_GPU_CRASHED", False)
    monkeypatch.setattr(caps, "detect_host_caps", lambda: state)
    monkeypatch.setattr(auto, "_run_vulkaninfo", lambda: None)
    monkeypatch.setattr(auto, "has_vulkan_loader", lambda: True)
    monkeypatch.setattr(auto, "system_ram_gb", lambda: 32)
    monkeypatch.setattr(inventory, "detect_host_gpus", lambda: (
        inventory.HostGPU(vendor="amd", name=RX, vram_gb=8.0, discrete=True),))

    def run(args, **kw):
        state.calls.append((args, kw))
        if state.code is None:
            raise subprocess.TimeoutExpired(args, 1)
        return subprocess.CompletedProcess(args, state.code, state.count, state.output)

    monkeypatch.setattr(subprocess, "run", run)
    auto.detect_vulkan_profile.cache_clear()
    compute._RUNTIME_CACHE.clear()
    yield state
    auto.detect_vulkan_profile.cache_clear()
    compute._RUNTIME_CACHE.clear()


def test_native_enumeration_qualifies_for_offer_without_vulkan_tools(host):
    assert host.compute.vulkan_eligible()
    route = host.compute.runtime_profile(host.backend._make_backend_class(), None)
    assert route["runtime_device_name"] == RX
    assert route["effective_device"] == "vulkan"
    assert route["runtime_vram_gb"] == 8
    assert host.compute.automatic_compute_class() == "mid-vram"
    assert len(host.calls) == 1
    args, kw = host.calls[0]
    assert "-I" in args and 0 < kw["timeout"] <= 5


def test_native_probe_preserves_ggml_indices_with_an_integrated_gpu_first(host, monkeypatch):
    host.count = "2"
    host.output = "ggml_vulkan: 0 = Intel Graphics (Intel) | uma: 1\n" + LINE.replace("0 =", "1 =")
    assert host.compute.selected_vulkan_adapter().ggml_name == "Vulkan1"
    assert host.compute.selected_vulkan_adapter().name == RX
    monkeypatch.setenv("GGML_BACKEND", "Vulkan0")
    assert host.compute.selected_vulkan_adapter().name == "Intel Graphics"


@pytest.mark.parametrize("changes", [
    {"code": 1}, {"code": None}, {"count": "2"}, {"output": "no devices"},
    {"output": LINE.replace(RX, "llvmpipe")}, {"count": "bad"}, {"valid": False},
])
def test_incomplete_or_failed_native_probe_cannot_promote(host, changes):
    vars(host).update(changes)
    assert not host.compute.vulkan_eligible()
    assert host.compute.native_profile().source == "os"
    if not host.valid:
        assert not host.calls


def test_repairing_the_bundle_probes_the_gpu_again(host):
    host.valid = False
    assert host.compute.native_profile().source == "os"
    host.valid = True  # e.g. a damaged library was replaced; the executable is unchanged
    assert host.compute.native_profile().source == "ggml"
    host.compute.native_profile()
    assert len(host.calls) == 1  # an unchanged bundle stays cached


def test_never_load_unlisted_module(host, monkeypatch):
    monkeypatch.setattr(host.backend, "_load_checksum_manifest", lambda: {})
    assert not host.compute.vulkan_eligible()
    assert not host.calls


@pytest.mark.parametrize("env", ["OMNIVOICE_DEVICE", "OMNIVOICE_GGUF_BACKEND", "GGML_BACKEND", None])
def test_cpu_choice_explains_the_pin_without_initializing_the_driver(host, monkeypatch, env):
    quants = importlib.import_module("engines.omnivoice_gguf.quants")
    if env:
        monkeypatch.setenv(env, "cpu")
    else:
        caps = importlib.import_module("core.device_caps")
        monkeypatch.setattr(caps, "requested_device_override", lambda: "cpu")
    hardware = quants._hardware()
    assert not host.calls
    assert hardware["backend"] == "cpu"
    assert hardware["cpu_env"] == env
    assert not host.compute.vulkan_eligible()


def test_cached_offer_respects_gpu_crash(host):
    assert host.compute.vulkan_eligible()
    host.backend._GPU_CRASHED = True
    assert not host.compute.vulkan_eligible()


def test_cpu_preference_beats_native_environment(host, monkeypatch):
    caps = importlib.import_module("core.device_caps")
    quants = importlib.import_module("engines.omnivoice_gguf.quants")
    monkeypatch.setattr(caps, "requested_device_override", lambda: "cpu")
    monkeypatch.setenv("OMNIVOICE_GGUF_BACKEND", "vulkan")
    monkeypatch.setenv("GGML_BACKEND", "CPU")
    assert quants._hardware()["cpu_env"] is None


def test_failed_rocm_selftest_offers_native_but_healthy_or_forced_rocm_does_not(host, monkeypatch):
    test = importlib.import_module("core.gpu_self_test")
    host.family = "rocm"
    monkeypatch.setattr(test, "failure_reason", lambda: None)
    assert not host.compute.vulkan_eligible()
    monkeypatch.setattr(test, "failure_reason", lambda: "failed")
    assert host.compute.vulkan_eligible()
    monkeypatch.setenv("OMNIVOICE_FORCE_CUDA", "1")
    assert not host.compute.vulkan_eligible()
