"""Audiobook on the MLX runner keeps the longform step default and the seed."""
from __future__ import annotations

import importlib

import pytest
import torch


class FakeMLX:
    id = "omnivoice-mlx"
    supports_native_omnivoice_controls = False
    sample_rate = 24000
    calls: list = []

    @classmethod
    def is_available(cls):
        return True, ""

    def generate(self, text, **kw):
        FakeMLX.calls.append(kw)
        return torch.zeros(1, 240)

    def unload(self):
        pass


@pytest.fixture
def audiobook(monkeypatch, tmp_path):
    # Resolved at test time: other suites purge and re-import services.*.
    tb = importlib.import_module("services.tts_backend")
    runner = importlib.import_module("services.omnivoice_runner")
    ab = importlib.import_module("api.routers.audiobook")
    monkeypatch.setattr(runner, "configured_runner", lambda: "mlx")
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)
    monkeypatch.setattr(tb, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(ab, "active_backend_id", lambda: "omnivoice", raising=False)
    monkeypatch.setattr(tb, "ensure_engine_licence", lambda cls: None)
    real = tb.get_backend_class
    monkeypatch.setattr(tb, "get_backend_class", lambda bid: FakeMLX if bid == FakeMLX.id else real(bid))
    monkeypatch.setattr(ab, "get_backend_class", tb.get_backend_class, raising=False)
    monkeypatch.setattr("services.performance_profiles.tts_defaults", lambda: {})
    voice = {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None}
    monkeypatch.setattr(ab, "_resolve_voice", lambda key: dict(voice))
    FakeMLX.calls = []
    tb._ENGINE_INSTANCES.pop(FakeMLX, None)
    yield ab
    tb._ENGINE_INSTANCES.pop(FakeMLX, None)


def test_unset_steps_use_the_longform_default(audiobook):
    spec = audiobook._build_synth(None)
    assert spec["engine_id"] == "omnivoice-mlx"
    spec["synth"]("Hello there.", None)
    kw = FakeMLX.calls[-1]
    assert kw["num_step"] == audiobook.LONGFORM_NUM_STEP
    assert kw["guidance_scale"] == audiobook.LONGFORM_GUIDANCE_SCALE
    assert "seed" not in kw  # no seed set: fresh-render variety (and batching)


def test_explicit_steps_and_book_seed_reach_mlx(audiobook):
    opts = audiobook.ExpressiveOptions(num_step=8, seed=1234)
    spec = audiobook._build_synth(None, opts=opts)
    spec["synth"]("Hello there.", None)
    kw = FakeMLX.calls[-1]
    assert kw["num_step"] == 8
    assert isinstance(kw.get("seed"), int)
    assert "position_temperature" not in kw and "postprocess_output" not in kw
