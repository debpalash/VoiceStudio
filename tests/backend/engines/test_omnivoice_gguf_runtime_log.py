"""Vulkan inference needs the backend the LM opened, even on a CPU torch host."""
import pytest


_GPU = "ggml_vulkan: 0 = AMD Radeon RX 6600 XT (RADV NAVI23) | uma: 0 | fp16: 1"
_LM = "[Load] LM backend: Vulkan0 (CPU threads: 12)"
_CPU = "[Load] LM backend: CPU (CPU threads: 12)"


@pytest.fixture
def runtime(monkeypatch):
    from engines.omnivoice_gguf import backend, compute
    from engines.omnivoice_gguf.runtime_log import selftest_runtime

    monkeypatch.setattr(backend, "_GPU_CRASHED", False)
    monkeypatch.setattr(compute, "selected_vulkan_adapter", lambda: None)
    for key in ("OMNIVOICE_GGUF_BACKEND", "OMNIVOICE_GGUF_DEVICE", "GGML_BACKEND"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OMNIVOICE_DEVICE", "auto")
    return selftest_runtime


def test_vulkan_devices_preserve_uma_and_reject_conflicting_indices():
    from engines.omnivoice_gguf.vulkan_parse import vulkan_devices

    lines = [_GPU, _GPU, "ggml_vulkan: 1 = Radeon(TM) Graphics (AMD) | uma: 1",
             "ggml_vulkan: 2 = Unknown"]
    assert vulkan_devices(lines) == {
        0: ("AMD Radeon RX 6600 XT", False),
        1: ("Radeon(TM) Graphics", True),
        2: ("Unknown", None),
    }
    assert vulkan_devices([*lines, _GPU.replace("uma: 0", "uma: 1")]) == {}


def test_actual_lm_backend_without_vulkaninfo(runtime):
    other = "ggml_vulkan: 1 = Intel Graphics (Intel) | uma: 1"
    log = "\r\n".join([_GPU, other, _LM.replace("Vulkan0", "Vulkan1")])
    assert runtime(log)[0] == "Vulkan 1: Intel Graphics"
    assert runtime(f"{_GPU}\n{_LM}")[0] == "Vulkan 0: AMD Radeon RX 6600 XT"


def test_details_keep_the_load_line_after_a_long_library_scan(runtime):
    log = "load_backend: trying CPU variant\n" * 20 + f"{_GPU}\n{_CPU}"
    device, details = runtime(log)
    assert device is None and _CPU in details and len(details.splitlines()) <= 12


@pytest.mark.parametrize("extra", [
    "", _CPU, f"{_LM}\n{_CPU}", f"{_LM}\nusing CPU backend",
    f"{_LM}\nggml_vulkan: No devices found.", f"{_LM}\nfalling back to CPU",
    f"{_LM}\n[Load] LM backend: Vulkan1 (CPU threads: 12)",
    f"{_LM}\nggml_vulkan: 0 = Another GPU | uma: 0",
    "load_backend: loaded Vulkan backend from ggml-vulkan.dll",
    "[Load] LM backend: Vulkan0-failed",
])
def test_listing_devices_is_not_execution_evidence(runtime, monkeypatch, extra):
    from engines.omnivoice_gguf import compute

    monkeypatch.setattr(compute, "selected_vulkan_adapter", lambda: object())
    assert runtime(f"{_GPU}\n{extra}")[0] is None


@pytest.mark.parametrize("setting", ["cpu", "CUDA0", "Vulkan1"])
def test_conflicting_compute_setting(runtime, monkeypatch, setting):
    monkeypatch.setenv("GGML_BACKEND", setting)
    assert runtime(f"{_GPU}\n{_LM}")[0] is None


def test_session_cpu_retry_and_explicit_cpu_pin(runtime, monkeypatch):
    from engines.omnivoice_gguf import backend

    monkeypatch.setattr(backend, "_GPU_CRASHED", True)
    assert runtime(f"{_GPU}\n{_LM}")[0] is None
    monkeypatch.setattr(backend, "_GPU_CRASHED", False)
    monkeypatch.setenv("OMNIVOICE_DEVICE", "cpu")
    monkeypatch.setenv("GGML_BACKEND", "Vulkan0")
    assert runtime(f"{_GPU}\n{_LM}")[0] is None
