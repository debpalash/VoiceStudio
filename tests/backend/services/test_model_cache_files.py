"""Only remove memory-mapped aliases and files the package actually owns."""
from __future__ import annotations

import pytest


@pytest.mark.parametrize("external", [False, True])
def test_uninstall_removes_only_owned_hardlink_and_blob(tmp_path, external):
    from engines.audiocpp import bootstrap as b
    from services.model_cache_files import gguf_alias, unlink_package_file

    repo = tmp_path / "models--Jmica--Drama-3-GGUF"
    snap = repo / "snapshots" / b.DRAMA3.revision
    snap.mkdir(parents=True)
    blobs = repo / "blobs"
    blobs.mkdir()
    target = (tmp_path if external else blobs) / "blob"
    target.write_bytes(b"2" * 11)
    entry = snap / b.DRAMA3.default_package
    try:
        entry.symlink_to(target)
    except OSError:
        pytest.skip("symlink support required")
    alias = gguf_alias(entry, snap.name)
    if external:
        alias.write_bytes(b"unrelated file")
    else:
        assert b._materialize_gguf_cache_path(entry, snap.name) == alias
        assert alias.samefile(target)
    freed = unlink_package_file(str(entry), str(repo), {"package_revision": snap.name})
    assert not entry.is_symlink()
    assert freed == (0 if external else 11)
    assert target.exists() == alias.exists() == external


@pytest.mark.parametrize("case", ["copy", "shared", "partial", "redirected", "hardlink", "wrong_blob"])
def test_delete_pinned_package_after_copy_mode_repair(tmp_path, monkeypatch, case):
    from api.routers.setup.download import delete_package_files
    from engines.audiocpp import bootstrap as b, drama3, drama3_files as files

    repo = tmp_path / "models--Jmica--Drama-3-GGUF"
    snap = repo / "snapshots" / b.DRAMA3.revision
    snap.mkdir(parents=True)
    blobs = repo / "blobs"
    blobs.mkdir()
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(drama3, "current_package", lambda: b.DRAMA3)
    monkeypatch.setitem(files.FILES, files.Q3, ("Q3_K_S", 11))
    model = drama3.catalogue_model({"label": "Drama 3", "repo_id": b.DRAMA3.repo_id})
    blob = blobs / "c3f86b7e831e05769f21561950d6604d48edda684aa123b7ca763314fc5a6223"
    other = blobs / ("f" * 64)
    other.write_bytes(b"o" * 11)
    entry = snap / files.Q3
    try:
        if case == "redirected":
            blob.symlink_to(other)
        else:
            blob.write_bytes(b"3" * 11)
        if case == "shared":
            sibling = repo / "snapshots" / "other" / "shared.gguf"
            sibling.parent.mkdir()
            sibling.symlink_to(blob)
        if case == "wrong_blob":
            entry.symlink_to(other)
        elif case == "hardlink":
            entry.hardlink_to(blob)
        else:
            entry.write_bytes(b"partial" if case == "partial" else b"3" * 11)
    except OSError:
        pytest.skip("filesystem links unavailable")

    freed = delete_package_files(model)
    assert not entry.exists() and not entry.is_symlink()
    assert other.read_bytes() == b"o" * 11
    assert blob.exists() == (case in {"shared", "partial", "redirected", "wrong_blob"})
    assert freed == {"copy": 22, "partial": 7, "wrong_blob": 0}.get(case, 11)
