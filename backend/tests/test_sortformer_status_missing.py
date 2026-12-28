"""Sortformer status names the piece that blocks use (model, runtime or cli)."""
from __future__ import annotations

from pathlib import Path

import pytest

from services import diarization_runtime as dr


@pytest.fixture
def gguf(tmp_path, monkeypatch):
    model = tmp_path / "sortformer.gguf"
    model.write_bytes(b"GGUF" + b"\0" * 8)
    monkeypatch.setattr(dr, "sortformer_model_path", lambda: model)
    return model


def _runtime(monkeypatch, server: Path):
    import engines.audiocpp.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: server)


@pytest.fixture(autouse=True)
def _nothing_logged_yet(monkeypatch):
    monkeypatch.setattr(dr, "_lookup_log", {"failure": None}, raising=False)


def test_a_missing_model_is_logged_once_until_something_changes(tmp_path, monkeypatch, caplog):
    def fail(error):
        def lookup():
            raise error
        monkeypatch.setattr(dr, "sortformer_model_path", lookup)

    _runtime(monkeypatch, tmp_path / "none" / "audiocpp_server")
    model = tmp_path / "sortformer.gguf"
    model.write_bytes(b"GGUF" + b"\0" * 8)
    with caplog.at_level("INFO"):
        fail(FileNotFoundError())
        for _ in range(3):
            dr.sortformer_status()
        assert caplog.text.count("Sortformer model not found") == 1
        fail(PermissionError())
        dr.sortformer_status()
        assert "PermissionError" in caplog.text
        monkeypatch.setattr(dr, "sortformer_model_path", lambda: model)
        dr.sortformer_status()
        fail(PermissionError())
        dr.sortformer_status()
    assert caplog.text.count("Sortformer model not found") == 3


def test_model_lookup_failure_reports_model(monkeypatch, caplog):
    def boom():
        raise FileNotFoundError("/secret/path")

    monkeypatch.setattr(dr, "sortformer_model_path", boom)
    with caplog.at_level("INFO"):
        status = dr.sortformer_status()
    assert status["missing"] == "model" and not status["installed"]
    assert "FileNotFoundError" in caplog.text and "/secret/path" not in caplog.text


def test_missing_runtime_is_reported(gguf, monkeypatch, tmp_path):
    def none():
        raise RuntimeError("no runtime")

    import engines.audiocpp.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "resolve_server_binary", none)
    status = dr.sortformer_status()
    assert status["missing"] == "runtime" and status["model_installed"]


def test_missing_cli_is_reported(gguf, monkeypatch, tmp_path):
    _runtime(monkeypatch, tmp_path / "audiocpp_server")
    status = dr.sortformer_status()
    assert status["missing"] == "cli" and not status["installed"]


def test_ready_reports_nothing_missing(gguf, monkeypatch, tmp_path):
    _runtime(monkeypatch, tmp_path / "audiocpp_server")
    cli = tmp_path / ("audiocpp_cli.exe" if __import__("os").name == "nt" else "audiocpp_cli")
    cli.write_bytes(b"x")
    cli.chmod(0o700)
    status = dr.sortformer_status()
    assert status["installed"] and status["missing"] is None


def _symlinked_cache(tmp_path):
    """An HF cache entry: a ``.gguf`` snapshot name linked to an extensionless blob."""
    import os

    blob = tmp_path / "blobs" / "9f2c4e"
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF" + b"\0" * 8)
    snapshot = tmp_path / "snapshots" / "rev" / "sortformer-diar-4spk-v1-q8_0.gguf"
    snapshot.parent.mkdir(parents=True)
    try:
        os.symlink(blob, snapshot)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this host")
    return snapshot


def test_symlinked_cache_model_counts_as_installed(monkeypatch, tmp_path):
    """macOS/Linux HF caches symlink to extensionless blobs (#4746)."""
    import huggingface_hub

    snapshot = _symlinked_cache(tmp_path)
    monkeypatch.delenv("OMNIVOICE_DIARIZATION_MODEL", raising=False)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda **_: str(snapshot))
    server = tmp_path / "rt" / "audiocpp_server"
    server.parent.mkdir()
    _runtime(monkeypatch, server)
    cli = server.with_name("audiocpp_cli.exe" if __import__("os").name == "nt" else "audiocpp_cli")
    cli.write_bytes(b"x")
    cli.chmod(0o700)

    status = dr.sortformer_status()
    assert status["model_installed"] and status["installed"], status


def test_native_sortformer_passes_a_gguf_suffixed_model(monkeypatch, tmp_path):
    import huggingface_hub
    import os

    import engines.audiocpp.bootstrap as bootstrap
    from services import diarization_native, model_acceptance

    snapshot = _symlinked_cache(tmp_path)
    monkeypatch.delenv("OMNIVOICE_DIARIZATION_MODEL", raising=False)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda **_: str(snapshot))
    monkeypatch.setattr(model_acceptance, "ensure_accepted", lambda repos: None)
    server = tmp_path / "rt" / "audiocpp_server"
    server.parent.mkdir()
    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: server)
    server.with_name("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli").write_bytes(b"x")

    native = diarization_native.NativeSortformer()
    assert native.model.resolve().suffix == ".gguf"
    assert native.model.read_bytes()[:4] == b"GGUF"


def test_configured_suffixless_link_to_a_gguf_still_counts(monkeypatch, tmp_path):
    """OMNIVOICE_DIARIZATION_MODEL may be a link whose target holds the suffix."""
    import os

    target = tmp_path / "model.gguf"
    target.write_bytes(b"GGUF" + b"\0" * 8)
    link = tmp_path / "current"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this host")
    monkeypatch.setenv("OMNIVOICE_DIARIZATION_MODEL", str(link))
    _runtime(monkeypatch, tmp_path / "missing" / "audiocpp_server")
    status = dr.sortformer_status()
    assert status["model_installed"], status


def test_retargeted_configured_link_gets_its_own_alias(monkeypatch, tmp_path):
    """A configured link moved to another blob must not reuse the old alias."""
    import os

    import engines.audiocpp.bootstrap as bootstrap
    from services import diarization_native

    blobs = []
    for name in ("blob-a", "blob-b"):
        blob = tmp_path / name
        blob.write_bytes(b"GGUF" + name.encode())
        blobs.append(blob)
    link = tmp_path / "current.gguf"
    try:
        os.symlink(blobs[0], link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable on this host")
    monkeypatch.setenv("OMNIVOICE_DIARIZATION_MODEL", str(link))
    server = tmp_path / "rt" / "audiocpp_server"
    server.parent.mkdir()
    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: server)
    server.with_name("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli").write_bytes(b"x")

    first = diarization_native.NativeSortformer().model
    link.unlink()
    os.symlink(blobs[1], link)
    second = diarization_native.NativeSortformer().model
    assert first != second and second.read_bytes() == b"GGUFblob-b"
