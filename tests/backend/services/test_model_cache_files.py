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
    freed = unlink_package_file(str(entry), str(repo), snap.name)
    assert not entry.is_symlink()
    assert freed == (0 if external else 11)
    assert target.exists() == alias.exists() == external
