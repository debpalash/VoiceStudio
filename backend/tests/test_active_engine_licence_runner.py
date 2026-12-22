"""PR 4725 review: the job-entry licence check follows the OmniVoice runner.

Batch, dub and audiobook jobs call ``ensure_active_engine_licence()`` before
any routing. With the MLX runner on, ``omnivoice`` renders on ``omnivoice-mlx``
(a different model with its own licence record), so that is the engine whose
licence must be checked, not the PyTorch one.
"""
from __future__ import annotations

import pytest

from services import omnivoice_runner
from services import tts_backend as tb


@pytest.fixture
def checked(monkeypatch):
    seen: list = []
    monkeypatch.setattr(tb, "ensure_engine_licence", lambda cls: seen.append(cls))
    monkeypatch.setattr(tb, "active_backend_id", lambda: "omnivoice")
    return seen


def test_mlx_runner_checks_the_mlx_engine_licence(checked, monkeypatch):
    monkeypatch.setattr(omnivoice_runner, "configured_runner", lambda: "mlx")
    monkeypatch.setattr(omnivoice_runner, "mlx_available", lambda: (True, ""))
    monkeypatch.setattr(omnivoice_runner, "_weights_installed", lambda: True)
    tb.ensure_active_engine_licence()
    assert checked == [tb.get_backend_class("omnivoice-mlx")]


def test_pytorch_runner_checks_the_pytorch_engine_licence(checked, monkeypatch):
    monkeypatch.setattr(omnivoice_runner, "configured_runner", lambda: "pytorch")
    tb.ensure_active_engine_licence()
    assert checked == [tb.get_backend_class("omnivoice")]


def test_mlx_runner_without_mlx_falls_back_to_the_pytorch_licence(checked, monkeypatch):
    monkeypatch.setattr(omnivoice_runner, "configured_runner", lambda: "mlx")
    monkeypatch.setattr(omnivoice_runner, "mlx_available", lambda: (False, "no MLX"))
    monkeypatch.setattr(omnivoice_runner, "_warn_once", lambda why: None)
    tb.ensure_active_engine_licence()
    assert checked == [tb.get_backend_class("omnivoice")]
