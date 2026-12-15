"""Radeon guidance for the bundled voice-cloning engine, independent of Torch."""
from types import SimpleNamespace

import pytest


@pytest.fixture
def report(monkeypatch):
    from core import device_caps, gpu_inventory, gpu_report
    from engines.omnivoice_gguf import backend, compute
    from services import asr_backend, tts_backend

    name = "AMD Radeon RX 6600 XT"
    card = gpu_inventory.HostGPU(vendor="amd", name=name, vram_gb=8, discrete=True)
    adapter = SimpleNamespace(vendor="amd", name=name)
    row = {
        "id": "omnivoice-gguf", "display_name": "OmniVoice (GGUF)", "available": True,
        "gpu_compat": ["cuda", "vulkan", "mps", "cpu"],
        "routing_status": "cpu_only", "effective_device": "cpu",
    }
    monkeypatch.setattr(backend, "_GPU_CRASHED", False)
    monkeypatch.setattr(gpu_report, "detect_host_gpus", lambda: (card,))
    monkeypatch.setattr(tts_backend, "list_backends", lambda: [dict(row)])
    monkeypatch.setattr(asr_backend, "list_backends", lambda: [])
    monkeypatch.setattr(gpu_report, "legacy_cuda_fallback_reason", lambda: None)
    monkeypatch.setattr(compute, "cpu_selection_explicit", lambda: False)
    monkeypatch.setattr(compute, "selected_vulkan_adapter", lambda: adapter)
    monkeypatch.setattr(compute, "native_profile", lambda: SimpleNamespace(source="ggml"))

    def collect(platform="win32", kind="cpu", *, pinned=False, family="cpu"):
        caps = device_caps.HostCaps(
            family=family, available_families=(family, "cpu") if family != "cpu" else ("cpu",),
            requested_family="cpu" if pinned else "auto", gpu_probe_skipped=pinned,
        )
        monkeypatch.setattr(device_caps, "detect_host_caps", lambda: caps)
        monkeypatch.setattr(gpu_report, "torch_build", lambda: {"kind": kind})
        monkeypatch.setattr(gpu_report, "sys", SimpleNamespace(platform=platform))
        return gpu_report.collect_gpu_report()

    return SimpleNamespace(collect=collect, row=row, adapter=adapter, compute=compute, backend=backend)


@pytest.mark.parametrize("platform", ["win32", "linux"])
@pytest.mark.parametrize("kind", ["cpu", "cuda", "rocm"])
def test_amd_suggests_testing_bundled_vulkan_without_claiming_acceleration(report, platform, kind):
    result = report.collect(platform, kind)
    assert result["options"][0] == "vulkan_omnivoice"
    assert result["params"]["gguf_engine"] == report.row["display_name"]
    assert result["params"]["gguf_device"] == report.adapter.name
    assert result["engines"][0]["code"] == "unknown"
    assert result["engines"][0]["device"] == "unknown"
    assert "vulkan" not in result["engines"][0]
    assert any(option.startswith("rocm_") for option in result["options"])


@pytest.mark.parametrize("source", ["ggml", "vulkaninfo"])
@pytest.mark.parametrize("family", ["cpu", "rocm"])
def test_vulkan_detection_has_its_own_adapter_and_source(report, monkeypatch, source, family):
    from core import gpu_self_test

    monkeypatch.setattr(gpu_self_test, "failure_reason", lambda: None)
    monkeypatch.setattr(report.compute, "native_profile", lambda: SimpleNamespace(source=source))
    report.row.update(routing_status="accelerated", effective_device="vulkan")
    report.adapter.name = "AMD Radeon RX 6700 XT"
    result = report.collect("linux", family, family=family)
    assert result["torch"]["kind"] == family
    assert result["gpus"][0]["name"] == "AMD Radeon RX 6600 XT"
    assert result["engines"][0]["vulkan"] == {"source": source, "name": report.adapter.name}


@pytest.mark.parametrize("source", ["os", "none"])
def test_inventory_alone_cannot_report_vulkan_detection(report, monkeypatch, source):
    monkeypatch.setattr(report.compute, "native_profile", lambda: SimpleNamespace(source=source))
    assert "vulkan" not in report.collect()["engines"][0]


def test_native_vulkan_keeps_its_gpu_verdict_when_torch_cannot_open_rocm(report):
    report.row.update(routing_status="accelerated", effective_device="vulkan")
    result = report.collect("linux", "rocm")
    assert result["options"] == ["vulkan_omnivoice", "rocm_device_access"]
    assert result["engines"][0]["code"] == "gpu"


def test_rocm_enumeration_is_not_enough_after_failed_self_test(report, monkeypatch):
    from core import gpu_self_test

    monkeypatch.delenv("OMNIVOICE_FORCE_CUDA", raising=False)
    monkeypatch.setattr(gpu_self_test, "failure_reason", lambda: "failed kernel")
    result = report.collect("linux", "rocm", family="rocm")
    assert result["state"] == "amd_rocm_no_device"
    assert result["options"][0] == "vulkan_omnivoice"
    monkeypatch.setenv("OMNIVOICE_FORCE_CUDA", "1")
    assert "vulkan_omnivoice" not in report.collect("linux", "rocm", family="rocm")["options"]


def test_no_adapter_is_not_evidence_of_an_unsupported_amd_engine(report, monkeypatch):
    monkeypatch.setattr(report.compute, "selected_vulkan_adapter", lambda: None)
    result = report.collect()
    assert "vulkan_omnivoice" not in result["options"]
    assert result["engines"][0]["code"] == "unknown"


def test_vulkan_offer_depends_on_detected_backend_on_macos(report, monkeypatch):
    # A capable custom build and an installed Radeon must both be present.
    assert "vulkan_omnivoice" in report.collect("darwin")["options"]
    monkeypatch.setattr(report.compute, "selected_vulkan_adapter", lambda: None)
    assert "vulkan_omnivoice" not in report.collect("darwin")["options"]


@pytest.mark.parametrize("condition", ["missing", "other_vendor", "other_engine", "fallback"])
def test_suggest_only_an_available_radeon_gguf_route(report, condition):
    if condition == "missing":
        report.row["available"] = False
    if condition == "other_vendor":
        report.adapter.vendor = "intel"
    if condition == "other_engine":
        report.row["id"] = "cosyvoice-gguf"
    if condition == "fallback":
        report.row["routing_status"] = "cpu_fallback"
    result = report.collect("linux")
    assert "vulkan_omnivoice" not in result["options"]
    if condition == "fallback":
        assert result["engines"][0]["code"] == "cpu"


@pytest.mark.parametrize("pin", ["global", "native", "crash"])
def test_respect_cpu_pins_and_session_fallback(report, monkeypatch, pin):
    monkeypatch.setattr(report.compute, "cpu_selection_explicit", lambda: pin == "native")
    monkeypatch.setattr(report.backend, "_GPU_CRASHED", pin == "crash")
    result = report.collect(pinned=pin == "global")
    assert "vulkan_omnivoice" not in result["options"]
    assert result["engines"][0]["code"] == "pinned_cpu"
    assert "vulkan" not in result["engines"][0]


def test_bad_native_pin_cannot_hide_report(report, monkeypatch):
    def invalid():
        raise report.compute.ComputeConfigError("invalid backend")

    monkeypatch.setattr(report.compute, "selected_vulkan_adapter", invalid)
    result = report.collect()
    assert "vulkan_omnivoice" not in result["options"]
    assert result["engines"][0]["code"] == "unknown"
