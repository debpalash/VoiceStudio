"""The Drama 3 download, routing advice and managed server agree (#4841)."""
from __future__ import annotations

from dataclasses import replace

import pytest


@pytest.fixture
def host(monkeypatch, tmp_path):
    from huggingface_hub import constants
    from core import gpu_inventory
    from core.device_caps import HostCaps
    from engines.audiocpp import bootstrap as b

    for name in (b.BACKEND_ENV, b.DEVICE_ENV, b.DRAMA3.package_env, b.DRAMA3.model_env):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    gpu = b.AudioCPPDevice("Vulkan", "vulkan", 0, "Test GPU", "GPU", "vulkan", "rocm")
    cpu = b.AudioCPPDevice("CPU", "cpu", 0, "Processor", "CPU", "cpu", "cpu")
    monkeypatch.setattr(b, "resolve_server_binary", lambda: tmp_path / "audiocpp_server")
    monkeypatch.setattr(b, "probe_devices", lambda: (gpu, cpu))
    monkeypatch.setattr(gpu_inventory, "detect_host_gpus", lambda: ())
    return HostCaps(family="rocm", available_families=("rocm", "cpu"), device_name=gpu.name, vram_gb=12)


@pytest.mark.parametrize("gb, suffix, slots", [
    (4, "experts-Q2_K", 8),
    (8, "experts-Q2_K", 8),
    (12, "experts-Q2_K", 12),
    (15, "experts-Q2_K", 12),
    (16, "experts-Q3_K_S", 32),
    (23, "experts-Q3_K_S", 32),
    (24, "experts-Q4_K_S", 64),
    (31, "experts-Q4_K_S", 64),
    (32, "F32-routers-BF16-embed-head-experts-Q4_K_S", 128),
    (48, "F32-routers-BF16-embed-head-experts-Q4_K_S", 128),
])
def test_profiles(host, gb, suffix, slots):
    from engines.audiocpp import AudioCPPDrama3Backend as engine

    caps = replace(host, vram_gb=gb)
    package, selected, options = engine._runtime(caps)
    info = engine.runtime_compute_profile(caps)
    assert package.default_package == f"drama-3-backbone-8bit-{suffix}.gguf"
    assert options["moe_disk_experts"] is True
    assert options["moe_expert_cache_size"] == slots
    assert "fish_drama3.context_length" not in options
    assert info["runtime_backend"] == selected.device.backend
    if gb < 8:
        assert selected.device.backend == "cpu"
        assert info["routing_status"] == "cpu_fallback"
        assert "4 GB" in info["routing_reason"]
        assert info["min_vram_gb"] == 0
        assert options["moe_cpu_expert_layers"] == 40
    else:
        assert info["runtime_vram_gb"] == gb
        assert info["runtime_backend"] == "vulkan"
        assert info["min_vram_gb"] == 8
        assert options.get("fish_drama3.codec_backend", "same") == ("cpu" if gb < 12 else "same")


@pytest.mark.parametrize("family", ["rocm", "cuda"])
def test_memory_fallback_does_not_claim_missing_gpu_support(host, family):
    from core.gpu_report import build_gpu_report
    from engines.audiocpp import AudioCPPDrama3Backend as engine

    caps = replace(host, family=family, available_families=(family, "cpu"), vram_gb=4)
    profile = engine.runtime_compute_profile(caps)
    row = {k: profile[k] for k in ("gpu_compat", "routing_status", "routing_reason", "effective_device")}
    row.update(id=engine.id, available=True)
    report = build_gpu_report(caps, (), {"kind": family}, [row], [])
    entry = report["engines"][0]
    assert entry["code"] == entry["device"] == "cpu"
    assert "4 GB" in entry["reason"]


def test_cpu_torch_build_matches_one_discrete_native_gpu(host, monkeypatch):
    from core import gpu_inventory as inv
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b

    caps = replace(host, family="cpu", device_name="", vram_gb=0)
    peer = inv.HostGPU(vendor="amd", name=" TEST  GPU ", vram_gb=12, discrete=True)
    monkeypatch.setattr(inv, "detect_host_gpus", lambda: (peer,))
    assert engine.runtime_compute_profile(caps)["runtime_vram_gb"] == 12
    gpu, cpu = b.probe_devices()
    for inventory in ((peer, peer), (replace(peer, discrete=False),), (replace(peer, name="Other"),)):
        monkeypatch.setattr(inv, "detect_host_gpus", lambda: inventory)
        assert not engine.runtime_compute_profile(caps)["runtime_device_verified"]
    monkeypatch.setattr(inv, "detect_host_gpus", lambda: (peer,))
    monkeypatch.setattr(b, "probe_devices", lambda: (gpu, replace(gpu, index=1), cpu))
    assert not engine.runtime_compute_profile(caps)["runtime_device_verified"]


@pytest.mark.parametrize("kind", ["IGPU", "META", "ACCEL"])
def test_no_staging_decision_from_shared_or_ambiguous_capacity(host, kind, monkeypatch):
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b

    gpu, cpu = b.probe_devices()
    monkeypatch.setattr(b, "probe_devices", lambda: (replace(gpu, kind=kind), cpu))
    package, _, options = engine._runtime(host)
    assert package.default_package == b.DRAMA3.default_package
    assert package.min_vram_gb == b.DRAMA3.min_vram_gb
    assert not engine.runtime_compute_profile(host)["runtime_device_verified"]
    assert not options


def test_known_legacy_runtime_preserves_previous_configuration(host, monkeypatch):
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b

    monkeypatch.setattr(b, "legacy_runtime_version", lambda binary: "v0.9.4")
    package, _, options = engine._runtime(host)
    assert package.default_package == b.DRAMA3.default_package and not options


def test_explicit_device_is_never_replaced(host, monkeypatch):
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b
    from engines.audiocpp.drama3 import catalogue_model
    from engines.audiocpp.drama3_files import Q4_COMPACT

    caps = replace(host, vram_gb=4)
    assert engine._runtime(replace(caps, requested_family="rocm"))[1].device.backend == "vulkan"
    monkeypatch.setenv(b.BACKEND_ENV, "vulkan")
    monkeypatch.setenv(b.DEVICE_ENV, "0")
    monkeypatch.setenv(b.DRAMA3.package_env, Q4_COMPACT)
    package, selected, options = engine._runtime(caps)
    assert package.default_package == Q4_COMPACT
    assert package.expected_bytes == 23_371_670_016
    assert catalogue_model({"label": "Drama 3"})["allow_patterns"] == [Q4_COMPACT]
    assert selected.device.backend == "vulkan"
    assert options["moe_cpu_expert_layers"] == 40
    assert options["fish_drama3.codec_backend"] == "cpu"
    assert engine.runtime_compute_profile(caps)["routing_status"] == "accelerated"


def test_drama3_reports_inline_reactions_only():
    from engines.audiocpp import AudioCPPDrama3Backend as engine
    from services.expression import expression_caps, native_reaction_tags_by_engine

    caps = expression_caps(engine)
    assert caps["emotion"] == "none"
    assert {"[laughing]", "[surprised]", "[excited]", "[crying]"} <= set(caps["tags"])
    assert caps["tags"] == native_reaction_tags_by_engine()[engine.id]


@pytest.mark.parametrize("measured,expected", [(7.99, 8), (11.94, 12), (15.8, 15.8), (float("nan"), 0)])
def test_capacity_accounts_for_driver_reservations(measured, expected):
    from engines.audiocpp.drama3 import _capacity

    assert _capacity(measured) == expected


@pytest.mark.parametrize("registry,name,backend,family", [
    ("CUDA", "NVIDIA GeForce", "cuda", "cuda"),
    ("HIP", "AMD Radeon", "hip", "rocm"),
    ("ROCm", "AMD Radeon", "hip", "rocm"),
    ("Vulkan", "Intel Arc", "vulkan", "xpu"),
])
def test_native_profiles_are_backend_agnostic(host, monkeypatch, registry, name, backend, family):
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b

    devices = b.parse_device_list(f'{registry}:0 "{name}" [GPU]\nCPU:0 "Processor" [CPU]')
    monkeypatch.setattr(b, "probe_devices", lambda: devices)
    caps = replace(host, family=family, device_name=name, available_families=(family, "cpu"))
    package, selected, options = engine._runtime(caps)
    info = engine.runtime_compute_profile(caps)
    assert "Q2_K" in package.default_package
    assert selected.device.backend == info["runtime_backend"] == backend
    assert info["runtime_hardware_family"] == family
    assert info["runtime_vram_gb"] == 12
    assert options.get("fish_drama3.codec_encoder_f32_accumulation", False) == (backend == "vulkan")


@pytest.mark.parametrize("gb,variant", [(24, "Q4"), (32, "Q4_HIGH")])
@pytest.mark.parametrize("requested", ["auto", "cpu"])
def test_catalogue_before_binary_installation(host, monkeypatch, tmp_path, gb, variant, requested):
    from core import device_caps, gpu_inventory as inv
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b, drama3_files as files

    monkeypatch.setattr(device_caps, "requested_device_override", lambda: "auto")
    card = inv.HostGPU(vendor="intel", name="Arc", vram_gb=gb, discrete=True)
    monkeypatch.setattr(inv, "detect_host_gpus", lambda: (card,))
    with monkeypatch.context() as before:
        before.setattr(b, "is_installed", lambda: False)
        name = engine._package().default_package
        assert name == getattr(files, variant)
    caps = replace(host, family="cpu", device_name="", vram_gb=0, requested_family=requested)
    monkeypatch.setattr(device_caps, "detect_host_caps", lambda: caps)
    snap = tmp_path / "models--Jmica--Drama-3-GGUF" / "snapshots" / b.DRAMA3.revision
    snap.mkdir(parents=True)
    monkeypatch.setitem(files.FILES, name, (variant, 12))
    (snap / name).write_bytes(b"partial")
    assert engine._package().default_package == files.Q3
    (snap / name).write_bytes(b"x" * 12)
    package, selected, options = engine._runtime()
    assert engine.is_available()[0] and package.default_package == name
    assert selected.verified_vram_gb == 0 and not options
    assert package.min_vram_gb == b.DRAMA3.min_vram_gb
    monkeypatch.setattr(inv, "detect_host_gpus", lambda: (card, card))
    assert engine._package().default_package == (name if requested == "cpu" else files.Q3)
