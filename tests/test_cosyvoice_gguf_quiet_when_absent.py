"""An engine the user never installed must not warn on every launch."""

from __future__ import annotations

import importlib
import logging

import pytest


@pytest.fixture
def engine(monkeypatch):
    bootstrap = importlib.import_module("engines.cosyvoice_gguf.bootstrap")
    module = importlib.import_module("engines.cosyvoice_gguf")
    backend = module.CosyVoiceGGUFBackend

    def missing():
        raise RuntimeError("CosyVoice GGUF native runtime: server binary not found")

    monkeypatch.setattr(bootstrap, "resolve_server", missing)
    monkeypatch.setattr(backend, "_last_unavailable", None)
    return bootstrap, backend


@pytest.mark.parametrize("started, level", [(False, logging.DEBUG), (True, logging.WARNING)])
def test_unavailable_warns_only_once_installing_began(engine, monkeypatch, caplog, started, level):
    bootstrap, backend = engine
    monkeypatch.setattr(bootstrap, "install_started", lambda: started)
    with caplog.at_level(logging.DEBUG, logger="omnivoice.cosyvoice_gguf"):
        assert backend.is_available()[0] is False
    [record] = [r for r in caplog.records if "CosyVoice GGUF unavailable" in r.getMessage()]
    assert record.levelno == level


def test_install_started_reads_configuration_and_managed_runtime(monkeypatch, tmp_path):
    bootstrap = importlib.import_module("engines.cosyvoice_gguf.bootstrap")
    for name in (bootstrap.DIR_ENV, bootstrap.BIN_ENV, bootstrap.CLI_ENV, bootstrap.MODEL_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(bootstrap, "managed_dir", lambda: tmp_path / "absent")

    def no_snapshot():
        raise RuntimeError("not cached")

    monkeypatch.setattr(bootstrap, "_installed_snapshot", no_snapshot)
    assert bootstrap.install_started() is False

    monkeypatch.setenv(bootstrap.DIR_ENV, str(tmp_path))
    assert bootstrap.install_started() is True
    monkeypatch.delenv(bootstrap.DIR_ENV)

    (tmp_path / "absent").mkdir()
    assert bootstrap.install_started() is True
