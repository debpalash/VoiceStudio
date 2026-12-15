"""Metal remains accelerated without treating unified memory as dedicated VRAM."""
from __future__ import annotations

import pytest


@pytest.mark.parametrize("memory_gb", [4, 32])
def test_metal_uses_native_device_without_dedicated_memory_tiers(monkeypatch, tmp_path, memory_gb):
    from huggingface_hub import constants
    from core.device_caps import HostCaps
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b

    for key in (b.BACKEND_ENV, b.DEVICE_ENV, b.DRAMA3.model_env, b.DRAMA3.package_env):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    devices = b.parse_device_list('Metal:0 "Apple Silicon" [GPU]\nCPU:0 "Processor" [CPU]')
    monkeypatch.setattr(b, "probe_devices", lambda: devices)
    monkeypatch.setattr(b, "resolve_server_binary", lambda: tmp_path / "audiocpp_server")
    caps = HostCaps(family="mps", available_families=("mps", "cpu"), device_name="Apple Silicon", vram_gb=memory_gb)

    package, selected, options = engine._runtime(caps)
    profile = engine.runtime_compute_profile(caps)
    assert selected.device.backend == "metal"
    assert profile["effective_device"] == "mps" and profile["routing_status"] == "accelerated"
    assert profile["min_vram_gb"] == 0 and not profile["runtime_device_verified"]
    assert package.default_package == b.DRAMA3.default_package and not options
