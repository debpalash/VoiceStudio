"""Drama 3 shares one catalogue identity and licence across its pinned files."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

REPO = "Jmica/Drama-3-GGUF"


@pytest.fixture
def store(monkeypatch, tmp_path):
    from huggingface_hub import constants
    from api.routers.setup import models
    from core import device_caps
    from engines.audiocpp import bootstrap as b, drama3_files as files

    for name in (b.BACKEND_ENV, b.DEVICE_ENV, b.DRAMA3.package_env, b.DRAMA3.model_env):
        monkeypatch.delenv(name, raising=False)
    snap = tmp_path / "models--Jmica--Drama-3-GGUF" / "snapshots" / b.DRAMA3.revision
    snap.mkdir(parents=True)
    # Tiny stand-ins for exact byte-size checks, always under a private Hub root.
    for i, (name, (label, _)) in enumerate(files.FILES.items()):
        monkeypatch.setitem(files.FILES, name, (label, 11 + i))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(b, "resolve_server_binary", lambda: tmp_path / "audiocpp_server")
    gpu = b.AudioCPPDevice("Vulkan", "vulkan", 0, "Test", "GPU", "vulkan", "cuda")
    monkeypatch.setattr(b, "probe_devices", lambda: (gpu,))
    caps = SimpleNamespace(
        device_name=gpu.name, vram_gb=12, requested_family="auto", family="cuda", probe_ok=True,
    )
    monkeypatch.setattr(device_caps, "detect_host_caps", lambda: caps)
    models.invalidate_cache()
    yield files, snap, caps
    models.invalidate_cache()


def test_selection_reuses_pinned_files_and_preserves_static_catalogue(store, monkeypatch):
    from api.routers.setup import models
    from engines.audiocpp import AudioCPPDrama3Backend as engine
    from services import model_catalogue as catalogue

    files, snap, caps = store
    source = next(m for m in models.KNOWN_MODELS if m["repo_id"] == REPO)
    (snap / files.Q3).write_bytes(b"3" * 12)
    (snap / files.Q2).write_bytes(b"partial")
    assert engine().model_identity().endswith(files.Q3)
    assert engine.is_available()[0]
    assert engine._runtime()[2]["moe_disk_experts"]
    assert models.get_model_catalog().get(REPO) is source
    entry = catalogue.catalogue_entry(REPO)
    assert entry and entry["allow_patterns"] == [files.Q3]
    (snap / files.Q2).write_bytes(b"2" * 11)
    assert engine().model_identity().endswith(files.Q2)
    usage = catalogue.package_cache_usage(source)
    assert usage and usage["size_on_disk"] == 11
    assert source["required_files"] == [files.Q3]
    caps.vram_gb = 32
    assert engine().model_identity().endswith(files.Q3)
    monkeypatch.setenv(files.DRAMA3.package_env, files.Q4_HIGH)
    assert not engine.is_available()[0]
    entry = catalogue.catalogue_entry(REPO)
    assert entry and entry["allow_patterns"] == [files.Q4_HIGH]


def test_catalogue_and_uninstall_target_one_package_and_revision(store, monkeypatch):
    import huggingface_hub as hub
    from api.routers.setup import download, models

    files, snap, _ = store
    for name, (_, size) in files.FILES.items():
        (snap / name).write_bytes(b"A" * size)
    other = snap.with_name("a" * 40)
    other.mkdir()
    (other / files.Q2).write_bytes(b"B" * 11)
    entry = SimpleNamespace(repo_id=REPO, size_on_disk=61, last_accessed=None, nb_files=5)
    monkeypatch.setattr(hub, "scan_cache_dir", lambda: SimpleNamespace(repos=[entry]))
    monkeypatch.setattr(models, "_model_licence_acceptance", lambda key: {"id": key})
    rows = [r for r in models.list_models()["models"] if r["repo_id"] == REPO]
    assert len(rows) == 1
    row = rows[0]
    assert row["installed"] and row["size_on_disk_bytes"] == 11
    assert row["allow_patterns"] == row["required_files"] == [files.Q2]
    assert row["license_acceptance"]["id"] == REPO
    assert "Q2_K" in row["label"]
    assert not models.snapshot_is_complete(row, str(other))
    download.delete_model(REPO)
    assert not (snap / files.Q2).exists()
    assert (other / files.Q2).exists()
    assert all((snap / f).exists() for f in files.FILES if f != files.Q2)


def test_incomplete_preferred_package_cannot_pass_as_installed(store):
    from api.routers.setup import download, models
    from engines.audiocpp import AudioCPPDrama3Backend as engine

    files, snap, _ = store
    (snap / files.Q2).write_bytes(b"partial")
    model = models.get_model_catalog().get(REPO)
    assert model and not models.cache_is_complete(model)
    with pytest.raises(OSError, match="required model files"):
        download._validate_snapshot_has_weights(REPO, str(snap))
    assert not engine.is_available()[0]


def test_explicit_local_file_wins_and_custom_names_are_never_hub_patterns(store, monkeypatch):
    from engines.audiocpp import AudioCPPDrama3Backend as engine, bootstrap as b
    from services.model_catalogue import catalogue_entry

    files, snap, _ = store
    monkeypatch.setenv(b.DRAMA3.package_env, "*.gguf")
    entry = catalogue_entry(REPO)
    assert entry and entry["allow_patterns"] == [files.Q3]
    custom = snap / "custom.gguf"
    custom.write_bytes(b"local")
    monkeypatch.setenv(b.DRAMA3.model_env, str(custom))
    assert b.resolve_model_file(engine._package()) == custom
    assert engine().model_identity() == "fish_drama3/custom.gguf"
    assert engine._runtime()[2] == {}
    monkeypatch.setenv(b.DRAMA3.model_env, str(snap))
    monkeypatch.setenv(b.DRAMA3.package_env, custom.name)
    assert b.resolve_model_file(engine._package()) == custom


def test_preflight_and_transfer_freeze_selected_file(store, monkeypatch):
    import huggingface_hub as hub
    from api.routers.setup import download
    from services import hf_revisions, performance_profiles

    files, snap, caps = store
    calls = []

    def transfer(**kwargs):
        calls.append(kwargs)
        if kwargs.get("dry_run"):
            return [SimpleNamespace(file_size=11, is_cached=False, will_download=True)]
        caps.vram_gb = 32
        (snap / files.Q4_HIGH).write_bytes(b"4" * 14)
        (snap / files.Q2).write_bytes(b"2" * 11)
        return str(snap)

    monkeypatch.setattr(hub, "snapshot_download", transfer)
    monkeypatch.setattr(download, "_segmented_snapshot", lambda repo, **kw: transfer(repo_id=repo, **kw))
    monkeypatch.setattr(download, "disk_space_error", lambda *_a, **_k: None)
    monkeypatch.setattr(performance_profiles, "reconcile_active_profile", lambda: {})

    async def install():
        result = await download.install_model(download.InstallModelRequest(repo_id=REPO))
        assert result["status"] == "install_started"
        await download._install_tasks_by_repo[REPO]

    asyncio.run(install())
    assert REPO not in download._install_failures
    assert {bool(c.get("dry_run")) for c in calls} == {True, False}
    for call in calls:
        assert call["repo_id"] == REPO
        assert call["revision"] == hf_revisions.revision_for(REPO) == snap.name
        assert call["allow_patterns"] == [files.Q2]


def test_server_reuses_current_weights_and_reloads_when_selection_changes(store, monkeypatch, tmp_path):
    import json
    from unittest.mock import Mock

    from core import config
    from engines import audiocpp

    files, snap, _ = store
    (snap / files.Q3).write_bytes(b"3" * 12)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    spawn = Mock(side_effect=lambda *a, **k: Mock(poll=lambda: None))
    monkeypatch.setattr(audiocpp, "spawn_owned", spawn)
    engine = audiocpp.AudioCPPDrama3Backend()
    monkeypatch.setattr(engine, "_wait_for_health", lambda: None)
    try:
        engine._ensure_loaded()
        old = engine._proc
        engine._ensure_loaded()
        assert spawn.call_count == 1
        (snap / files.Q2).write_bytes(b"2" * 11)
        assert engine.model_identity().endswith(files.Q3)
        engine._ensure_loaded()
        assert spawn.call_count == 2 and old.terminate.called
        assert engine.model_identity().endswith(files.Q2)
        config_json = json.loads(engine._server_json.read_text(encoding="utf-8"))
        model = config_json["models"][0]
        assert model["path"].endswith(files.Q2)
        assert model["session_options"]["moe_disk_experts"] is True
        assert model["session_options"]["moe_expert_cache_size"] == 12
        assert config_json["backend"] == "vulkan"
    finally:
        engine.unload()
