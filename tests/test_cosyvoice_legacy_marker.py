"""A newer requirements revision must not disable working CosyVoice installs."""
import importlib

import pytest


@pytest.mark.parametrize('revision', ['security-floors-v4', 'rocm-routing-v5', 'python311-v6'])
@pytest.mark.parametrize('needs_rocm,has_hip,expected', [
    (False, False, True), (False, True, True),
    (True, False, False), (True, True, True),
])
def test_previous_cosyvoice_marker_preserves_working_install(monkeypatch, tmp_path, needs_rocm, has_hip, expected, revision):
    """Legacy installs remain usable; AMD repairs still require matching HIP."""
    si = importlib.import_module('services.sidecar_install')
    spec = si.SPECS['cosyvoice']
    python = si._venv_python(tmp_path / '.venv')
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(si, '_weights_present', lambda s: True)
    monkeypatch.setattr(si, '_user_managed_dir', lambda s: None)
    monkeypatch.setattr(si, '_safe_installed', lambda s: True)
    monkeypatch.setattr(si, '_source_present', lambda s, p: True)
    monkeypatch.setattr(si, 'managed_checkout', lambda s: tmp_path)
    monkeypatch.setattr(si, '_spec_rocm_torch_args', lambda s: [] if needs_rocm else None)
    monkeypatch.setattr(si, '_venv_torch_is_rocm', lambda p: has_hip)
    (tmp_path / si._INSTALL_COMPLETE_MARKER).write_text(
        f'{spec.probe_module}\n{revision}\n', encoding='utf-8')
    assert si._healthy(spec) is expected


@pytest.mark.parametrize("uv_fails,needs_rocm", [(True, False), (False, False), (False, True)])
def test_partial_cosyvoice_upgrade_keeps_legacy_python(monkeypatch, tmp_path, uv_fails, needs_rocm):
    """A stale marker must not hide a missing dependency or risk the old interpreter."""
    from pathlib import Path
    from types import SimpleNamespace

    from core import prefs
    from services import sidecar_install as si

    spec = si.SPECS["cosyvoice"]
    monkeypatch.setattr(si, "managed_root", lambda _: tmp_path)
    original = tmp_path / spec.checkout_dirname
    monkeypatch.setenv(spec.env_var, str(original))
    monkeypatch.setattr(prefs, "is_env_shadowed", lambda _: False)
    monkeypatch.setattr(prefs, "set_", lambda *_: None)
    old_python = si._venv_python(original / ".venv")
    old_python.parent.mkdir(parents=True)
    old_python.write_bytes(b"python3.10")
    marker = original / si._INSTALL_COMPLETE_MARKER
    marker.write_bytes(b"cosyvoice\nrocm-routing-v5\n")
    monkeypatch.setattr(si, "_source_present", lambda *_: True)
    monkeypatch.setattr(si, "_extra_source_present", lambda *_: True)
    monkeypatch.setattr(si, "_weights_present", lambda *_: False)
    monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _: ["rocm"] if needs_rocm else None)
    monkeypatch.setattr(si, "_venv_torch_is_rocm", lambda _: False)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(si, "uv_subprocess_env", lambda *_: {})
    for step in ("preflight", "fetch_source", "install_deps", "fetch_weights"):
        monkeypatch.setattr(si, "_step_" + step, lambda *_: None)

    def probe(argv, **kwargs):
        if "-I" in argv:
            return SimpleNamespace(returncode=0, stdout="3.10")
        if argv[0] == str(old_python):
            return SimpleNamespace(returncode=1, stderr=b"ModuleNotFoundError: No module named 'gdown'")
        return SimpleNamespace(returncode=0)

    destinations = []

    def create_venv(_job, argv, **kwargs):
        target = Path(argv[2])
        destinations.append(target.parent)
        if uv_fails:
            return 1
        python = si._venv_python(target)
        python.parent.mkdir(parents=True)
        python.write_bytes(b"python3.11")
        return 0

    monkeypatch.setattr(si.subprocess, "run", probe)
    monkeypatch.setattr(si, "_run_logged", create_venv)
    job = si._new_job(spec.engine_id)
    si._run_install(spec, job)

    assert old_python.read_bytes() == b"python3.10"
    assert marker.read_bytes() == b"cosyvoice\nrocm-routing-v5\n"
    assert len(destinations) == 1 and destinations[0] != original
    if uv_fails or needs_rocm:
        assert job["state"] == "failed"
        assert si.managed_checkout(spec) == original
        assert not destinations[0].exists()
    else:
        assert job["state"] == "succeeded"
        assert si.managed_checkout(spec) == destinations[0]
        assert si._install_marker_valid(spec, destinations[0])


def test_cosyvoice_resumes_only_missing_weights_in_place(monkeypatch, tmp_path):
    """A retry verifies the old environment and reuses partial weights without uv."""
    from types import SimpleNamespace

    from services import sidecar_install as si

    spec = si.SPECS["cosyvoice"]
    checkout = tmp_path / spec.checkout_dirname
    monkeypatch.setenv(spec.env_var, str(checkout))
    monkeypatch.setattr(si, "managed_root", lambda _: tmp_path)
    python = si._venv_python(checkout / ".venv")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"python3.10")
    marker = checkout / si._INSTALL_COMPLETE_MARKER
    marker.write_bytes(b"cosyvoice\nrocm-routing-v5\n")
    monkeypatch.setattr(si, "_source_present", lambda *_: True)
    monkeypatch.setattr(si, "_extra_source_present", lambda *_: True)
    monkeypatch.setattr(si, "_weights_present", lambda *_: False)
    monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _: None)
    monkeypatch.setattr(si, "_existing_venv_compatible", lambda *_: False)
    checks = []

    def probe(argv, **kwargs):
        assert argv[:2] == [str(python), "-c"]
        assert "cosyvoice.dataset.processor" in argv[2]
        checks.append("import")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(si.subprocess, "run", probe)
    monkeypatch.setattr(si, "_locate_uv", lambda: None)
    monkeypatch.setattr(si, "disk_space_error", lambda *a, **kw: checks.append("disk"))
    monkeypatch.setattr(si, "_step_persist", lambda *_: None)
    for step in ("fetch_source", "create_venv", "install_deps", "verify"):
        monkeypatch.setattr(si, "_step_" + step, lambda *_: pytest.fail("unexpected rebuild"))

    def resume(target, _job):
        partial = si.managed_checkout(target) / "partial"
        if not partial.exists():
            partial.write_bytes(b"partial weights")
            raise si._StepError("interrupted", "retry")
        assert partial.read_bytes() == b"partial weights"

    monkeypatch.setattr(si, "_step_fetch_weights", resume)
    for expected in ("failed", "succeeded"):
        job = si._new_job(spec.engine_id)
        si._run_install(spec, job)
        assert job["state"] == expected
        assert sorted(checks) == ["disk", "import"]
        checks.clear()
    assert not (tmp_path / ".voicestudio-generations").exists()
    assert marker.read_bytes() == b"cosyvoice\nrocm-routing-v5\n"
    assert python.read_bytes() == b"python3.10"
