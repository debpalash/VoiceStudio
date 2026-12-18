"""#4734 / #4090: an 8 GB Apple Silicon Mac was budgeted as fast hardware.

The reporter (iMac M1, 8 GB, OmniVoice on MPS) saw Stories end in "Generation
timed out". Their diagnostic bundle shows 1:43 of audio taking 496 s, several
times slower than real time, while the chapter budget was the accelerated
300 s + 1 s / 40 chars (about 360 s for a 665-word chapter). On MPS,
``HostCaps.vram_gb`` is system RAM / 2, so the OmniVoice 6 GB floor marks the
8 GB Macs whose unified memory cannot hold the engine without pressure.

The budget treats them as the CPU class they perform like. The low-VRAM
caveat stays quiet: the engine does run there, only slowly.
"""
from __future__ import annotations

import importlib
import sys

import pytest


@pytest.fixture(autouse=True)
def clean_app_modules():
    for name in ("core.config", "core.device_caps", "services.engine_routing",
                 "services.tts_backend", "services.model_manager"):
        if name in sys.modules and getattr(sys.modules[name], "__file__", None) is None:
            sys.modules.pop(name)


@pytest.fixture
def floor():
    return importlib.import_module("services.tts_backend").OmniVoiceBackend.min_vram_gb


@pytest.fixture
def on_mac(monkeypatch, fresh_model_manager):
    mm = fresh_model_manager()
    caps_mod = importlib.import_module("core.device_caps")

    def _pin(ram_gb: float):
        host = caps_mod.HostCaps(
            family="mps", available_families=("mps", "cpu"),
            device_name="Apple Silicon (MPS)", vram_gb=ram_gb / 2,
        )
        monkeypatch.setattr(caps_mod, "detect_host_caps", lambda: host)
        monkeypatch.setattr(mm, "GPU_JOB_TIMEOUT_S", 300.0)
        monkeypatch.setattr(mm, "CPU_JOB_TIMEOUT_S", 600.0)
        return mm, host

    return _pin


# The reporter's chapter: one chapter, 665 words.
CHAPTER = "word " * 665


def test_an_8gb_mac_gets_the_cpu_class_budget(on_mac, floor):
    from core.generate_budget import cpu_auto_budget_s

    mm, _ = on_mac(8)
    budget = mm.generate_timeout_s(CHAPTER, execution_device="mps", min_vram_gb=floor)
    assert budget == cpu_auto_budget_s(600.0, len(CHAPTER))
    # The reported render rate (496 s for 103 s of audio) for this chapter's
    # estimated 4:17 would need about 1240 s; the old budget was about 360 s.
    assert budget > 496 / 103 * 257


def test_a_short_render_on_an_8gb_mac_gets_the_cpu_floor(on_mac, floor):
    mm, _ = on_mac(8)
    assert mm.generate_timeout_s(
        "A short render", execution_device="mps", min_vram_gb=floor,
    ) == 600.0


def test_the_engine_alone_derives_the_floor_on_mac(on_mac):
    tts_backend = importlib.import_module("services.tts_backend")
    mm, _ = on_mac(8)
    assert mm.generate_timeout_s(
        "A short render", execution_device="mps", engine=tts_backend.OmniVoiceBackend,
    ) == 600.0


@pytest.mark.parametrize("ram_gb", [16, 24, 64])
def test_larger_macs_keep_the_accelerated_budget(on_mac, floor, ram_gb):
    mm, _ = on_mac(ram_gb)
    assert mm.generate_timeout_s(
        "A short render", execution_device="mps", min_vram_gb=floor,
    ) == 300.0


def test_an_engine_without_a_floor_is_not_judged(on_mac):
    mm, _ = on_mac(8)
    assert mm.generate_timeout_s("A short render", execution_device="mps") == 300.0


def test_the_8gb_mac_still_gets_no_low_vram_caveat(on_mac, floor):
    """The budget is the only thing that changes: the engine runs on that Mac."""
    routing = importlib.import_module("services.engine_routing")
    _, host = on_mac(8)
    assert routing.unified_memory_short(host, floor) is True
    assert routing.under_provisioned_vram(host, floor) is False
    assert routing._caveat(host, floor) is None


def test_an_explicit_cpu_budget_keeps_floor_plus_bonus(on_mac, floor, monkeypatch):
    mm, _ = on_mac(8)
    monkeypatch.setattr(mm, "CPU_JOB_TIMEOUT_S", 900.0)
    assert mm.generate_timeout_s(
        CHAPTER, execution_device="mps", min_vram_gb=floor,
    ) == 900.0 + (len(CHAPTER) - 1200) / 40.0


def test_an_explicit_accelerated_budget_is_honoured(on_mac, floor, monkeypatch):
    mm, _ = on_mac(8)
    monkeypatch.setattr(mm, "GPU_JOB_TIMEOUT_S", 120.0)
    assert mm.generate_timeout_s(
        "A short render", execution_device="mps", min_vram_gb=floor,
    ) == 120.0


def test_the_client_backstop_waits_for_the_cpu_ceiling(on_mac, monkeypatch):
    """The UI must not give up before the backend: the budget report names the
    automatic CPU ceiling for an 8 GB Mac's OmniVoice route, not for 16 GB."""
    from core.generate_budget import automatic_cpu_ceiling_s

    routing = importlib.import_module("services.engine_routing")
    mm, _ = on_mac(8)
    profile = {"effective_device": "mps", "min_vram_gb": 6.0}
    monkeypatch.setattr(routing, "runtime_compute_profile", lambda cls, caps: profile)
    assert mm.generate_budget_s("omnivoice")["cpuAutoCeiling"] == automatic_cpu_ceiling_s(600.0)

    mm, _ = on_mac(16)
    assert mm.generate_budget_s("omnivoice")["cpuAutoCeiling"] == 0.0
