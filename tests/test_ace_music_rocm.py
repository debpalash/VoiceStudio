"""ACE Music's PyTorch extras and ROCm torch routing."""
from __future__ import annotations

import pytest

from services import sidecar_install as si


def _host(monkeypatch, platform: str, family: str):
    monkeypatch.delenv("OMNIVOICE_TORCH_VARIANT", raising=False)
    monkeypatch.delenv("OMNIVOICE_TORCH_INDEX", raising=False)
    monkeypatch.setattr(si.sys, "platform", platform)
    monkeypatch.setattr(si, "_host_family", lambda: family)


def test_install_uses_the_upstream_pytorch_extra():
    from engines import ace_music

    spec = si.get_spec("ace-music-flash")
    # On a non-Apple host the upstream pytorch extra brings torch,
    # flash-linear-attention and compressed-tensors; bare torch left the
    # captured-graph language model and DiT kernels on their slow fallbacks.
    expected = ("-e", "{checkout}[mlx]") if ace_music.MLX else ("-e", "{checkout}[pytorch]")
    assert spec.install_args == expected


def test_linux_rocm_takes_torch_only_rocm_build(monkeypatch):
    _host(monkeypatch, "linux", "rocm")
    spec = si.get_spec("ace-music-flash")
    args = si._spec_rocm_torch_args(spec)
    assert args is not None
    assert args[:2] == ["--no-sources", "torch==2.14.0+rocm7.2"]
    assert not any(arg.startswith("torchaudio==") for arg in args)
    assert args[args.index("--extra-index-url") + 1] == "https://download.pytorch.org/whl/rocm7.2"
    assert si.install_compute_device("ace-music-flash") == "rocm"


def test_rocm_torch_only_args_respect_the_user_index(monkeypatch):
    _host(monkeypatch, "linux", "rocm")
    monkeypatch.setenv("OMNIVOICE_TORCH_INDEX", "https://mirror.example/whl/rocm7.2")
    args = si._spec_rocm_torch_args(si.get_spec("ace-music-flash"))
    assert args[args.index("--extra-index-url") + 1] == "https://mirror.example/whl/rocm7.2"


def test_non_rocm_hosts_leave_torch_to_the_upstream_extra(monkeypatch):
    _host(monkeypatch, "linux", "cuda")
    assert si._spec_rocm_torch_args(si.get_spec("ace-music-flash")) is None
    _host(monkeypatch, "win32", "rocm")
    assert si._spec_rocm_torch_args(si.get_spec("ace-music-flash")) is None


def test_rocm_torch_only_args_reject_unpinned_versions():
    from services.rocm_sidecar_index import rocm_torch_only_args

    with pytest.raises(ValueError):
        rocm_torch_only_args("https://example.invalid", "torch==2.14.0", custom=True)
