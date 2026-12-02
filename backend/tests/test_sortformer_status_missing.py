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
