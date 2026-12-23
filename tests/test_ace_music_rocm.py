"""ACE Music's PyTorch extras and ROCm torch routing."""
from __future__ import annotations

import pytest

from services import sidecar_install as si


def _host(monkeypatch, platform: str, family: str):
    monkeypatch.delenv("OMNIVOICE_TORCH_VARIANT", raising=False)
    monkeypatch.delenv("OMNIVOICE_TORCH_INDEX", raising=False)
    monkeypatch.setattr(si.sys, "platform", platform)
    monkeypatch.setattr(si, "_host_family", lambda: family)


def _non_mlx_spec(monkeypatch):
    """A non-MLX ACE spec even when the suite runs on Apple Silicon."""
    from dataclasses import replace

    spec = replace(
        si.get_spec("ace-music-flash"),
        install_args=("-e", "{checkout}[pytorch]"),
        rocm_torch="torch==2.14.0+rocm7.2",
    )
    monkeypatch.setitem(si.SPECS, spec.engine_id, spec)
    return spec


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
    spec = _non_mlx_spec(monkeypatch)
    args = si._spec_rocm_torch_args(spec)
    assert args is not None
    assert args[:2] == ["--no-sources", "torch==2.14.0+rocm7.2"]
    assert not any(arg.startswith("torchaudio==") for arg in args)
    assert args[args.index("--extra-index-url") + 1] == "https://download.pytorch.org/whl/rocm7.2"
    assert si.install_compute_device("ace-music-flash") == "rocm"


def test_rocm_torch_only_args_respect_the_user_index(monkeypatch):
    _host(monkeypatch, "linux", "rocm")
    monkeypatch.setenv("OMNIVOICE_TORCH_INDEX", "https://mirror.example/whl/rocm7.2")
    spec = _non_mlx_spec(monkeypatch)
    args = si._spec_rocm_torch_args(spec)
    assert args[args.index("--extra-index-url") + 1] == "https://mirror.example/whl/rocm7.2"


def test_non_rocm_hosts_leave_torch_to_the_upstream_extra(monkeypatch):
    _host(monkeypatch, "linux", "cuda")
    spec = _non_mlx_spec(monkeypatch)
    assert si._spec_rocm_torch_args(spec) is None
    _host(monkeypatch, "win32", "rocm")
    assert si._spec_rocm_torch_args(spec) is None


def test_rocm_torch_only_args_reject_unpinned_versions():
    from services.rocm_sidecar_index import rocm_torch_only_args

    with pytest.raises(ValueError):
        rocm_torch_only_args("https://example.invalid", "torch==2.14.0", custom=True)


def test_non_mlx_spec_keeps_the_old_manifest_as_legacy():
    from engines import ace_music

    spec = si.get_spec("ace-music-flash")
    if ace_music.MLX:
        assert spec.weights_manifest_legacy == ()
    else:
        assert spec.weights_manifest_legacy == tuple(ace_music.CORE_WEIGHTS)
        assert len(spec.weights_manifest) > len(spec.weights_manifest_legacy)
        assert {name for name, _ in spec.weights_manifest} - {
            name for name, _ in spec.weights_manifest_legacy
        } == {f"lm-int4/{name}" for name in (
            "chat_template.jinja", "config.json", "loop/config.json",
            "loop/weights.safetensors", "model.safetensors",
            "preprocessor_config.json", "processor_config.json",
            "tokenizer.json", "tokenizer_config.json",
        )}


def _legacy_ace_checkout(monkeypatch, tmp_path):
    from dataclasses import replace

    monkeypatch.delenv("OMNIVOICE_ACE_MUSIC_DIR", raising=False)
    monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _: None)
    base = si.get_spec("ace-music-flash")
    spec = replace(
        base,
        checkout_dirname="checkout",
        weights_manifest=(("lm/weights.bin", 4), ("lm-int4/weights.bin", 4)),
        weights_manifest_legacy=(("lm/weights.bin", 4),),
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (checkout / "acemusic").mkdir()
    (checkout / "acemusic" / "generate.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(si, "managed_checkout", lambda _: checkout)
    monkeypatch.setattr(si, "managed_root", lambda _: tmp_path)
    monkeypatch.setitem(si.SPECS, spec.engine_id, spec)
    py = si._venv_python(checkout / ".venv")
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    (checkout / si._SOURCE_REVISION_MARKER).write_text(
        f"{spec.source_revision or ''}\n", encoding="utf-8"
    )
    (checkout / si._INSTALL_COMPLETE_MARKER).write_text(
        f"{spec.probe_module}\n", encoding="utf-8"
    )
    wdir = checkout / spec.weights_subdir
    (wdir / "lm").mkdir(parents=True)
    (wdir / "lm" / "weights.bin").write_bytes(b"old!")
    (wdir / si._WEIGHTS_COMPLETE_MARKER).write_text(
        f"{spec.weights_repo_id}\n{spec.weights_revision}\n", encoding="utf-8"
    )
    return spec, checkout, wdir


def test_existing_install_without_int4_stays_usable_and_offers_upgrade(monkeypatch, tmp_path):
    spec, checkout, wdir = _legacy_ace_checkout(monkeypatch, tmp_path)
    assert si._weights_present(spec) is True
    assert si._weights_present(spec, complete=True) is False
    assert si._healthy(spec, check_rocm=False) is True
    assert si._healthy(spec) is False
    status = si.get_status(spec.engine_id)
    assert status["installed"] is True
    assert status["repair_available"] is True

    (wdir / "lm-int4").mkdir()
    (wdir / "lm-int4" / "weights.bin").write_bytes(b"new!")
    assert si._weights_present(spec, complete=True) is True
    assert si._healthy(spec) is True
    status = si.get_status(spec.engine_id)
    assert status["installed"] is True
    assert status["repair_available"] is False


def test_fetch_weights_repairs_a_legacy_install(monkeypatch, tmp_path):
    import huggingface_hub

    spec, _, wdir = _legacy_ace_checkout(monkeypatch, tmp_path)
    calls = []

    def fake_snapshot_download(**kwargs):
        calls.append(kwargs)
        (wdir / "lm-int4").mkdir(exist_ok=True)
        (wdir / "lm-int4" / "weights.bin").write_bytes(b"new!")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)
    from services import endpoint_race
    monkeypatch.setattr(endpoint_race, "effective_endpoint", lambda: None)
    monkeypatch.setattr("services.token_resolver.resolve", lambda: None)
    job = si._new_job(spec.engine_id)
    si._job_step(job, "fetch_weights")["state"] = "running"
    si._step_fetch_weights(spec, job)
    assert len(calls) == 1
    from engines import ace_music
    # Apple Silicon keeps its MLX model and never fetches the INT4 package.
    assert ("lm-int4/*" in spec.weights_allow_patterns) is not ace_music.MLX
    assert si._weights_present(spec, complete=True) is True
