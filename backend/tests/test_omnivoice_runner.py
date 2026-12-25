"""Runner setting: `omnivoice` is served by PyTorch (default) or omnivoice-mlx."""
from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services import omnivoice_runner as runner
from services import tts_backend


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.setattr("core.prefs._PREFS_PATH", str(tmp_path / "prefs.json"))
    runner.reset_load_failure()
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)


def _set(value):
    from core import prefs

    prefs.set_("omnivoice_runner", value)


def test_default_is_pytorch_and_ids_pass_through():
    assert runner.configured_runner() == "pytorch"
    assert runner.effective_engine_id("omnivoice") == "omnivoice"
    assert runner.effective_engine_id("kokoro") == "kokoro"


def test_unknown_value_means_pytorch():
    _set("cuda")
    assert runner.effective_engine_id("omnivoice") == "omnivoice"


def test_mlx_maps_only_the_omnivoice_id():
    _set("mlx")
    assert runner.effective_engine_id("omnivoice") == "omnivoice-mlx"
    assert runner.effective_engine_id("omnivoice-gguf") == "omnivoice-gguf"


def test_env_override_wins_over_prefs(monkeypatch):
    _set("pytorch")
    monkeypatch.setenv("OMNIVOICE_RUNNER", "mlx")
    assert runner.effective_engine_id("omnivoice") == "omnivoice-mlx"


def test_unavailable_mlx_falls_back_with_one_warning(monkeypatch, caplog):
    _set("mlx")
    monkeypatch.setattr(runner, "mlx_available", lambda: (False, "no apple silicon"))
    with caplog.at_level(logging.WARNING, logger="omnivoice.runner"):
        assert runner.effective_engine_id("omnivoice") == "omnivoice"
        assert runner.effective_engine_id("omnivoice") == "omnivoice"
    assert len([r for r in caplog.records if "using PyTorch" in r.getMessage()]) == 1


def test_active_backend_follows_the_runner(monkeypatch):
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    tts_backend.reset_active_backend()
    monkeypatch.setattr(tts_backend, "get_backend_class", lambda bid: type("C", (), {"id": bid, "__init__": lambda s: None, "unload": lambda s: None}))
    _set("mlx")
    assert tts_backend.get_active_tts_backend().id == "omnivoice-mlx"
    _set("pytorch")
    assert tts_backend.get_active_tts_backend().id == "omnivoice"
    tts_backend.reset_active_backend()


@pytest.fixture
def client():
    from api.dependencies import require_admin
    from api.routers import engines

    app = FastAPI()
    app.include_router(engines.router)
    app.dependency_overrides[require_admin] = lambda: None
    return TestClient(app)


def test_api_reports_and_persists_the_choice(client):
    body = client.get("/engines/omnivoice/runner").json()
    assert body["runner"] == "pytorch" and body["mlx_available"] is True
    assert client.post("/engines/omnivoice/runner", json={"runner": "mlx"}).json()["runner"] == "mlx"
    assert runner.configured_runner() == "mlx"
    assert client.post("/engines/omnivoice/runner", json={"runner": "pytorch"}).json()["runner"] == "pytorch"


def test_api_rejects_unknown_runner_and_unavailable_mlx(client, monkeypatch):
    assert client.post("/engines/omnivoice/runner", json={"runner": "cuda"}).status_code == 400
    monkeypatch.setattr(runner, "mlx_available", lambda: (False, "no apple silicon"))
    assert client.post("/engines/omnivoice/runner", json={"runner": "mlx"}).status_code == 409
    assert client.get("/engines/omnivoice/runner").json()["mlx_reason"] == "unavailable"


def test_switching_back_to_pytorch_retires_the_mlx_engine(client):
    from services import tts_backend

    class FakeMLXEngine:
        id = "omnivoice-mlx"

        def __init__(self):
            self.unloaded = self.broker_stopped = False

        def unload(self):
            self.unloaded = True

        def shutdown_broker(self):
            self.broker_stopped = True

    class Other:
        id = "something-else"

        def unload(self):
            raise AssertionError("must not be touched")

    mlx, other = FakeMLXEngine(), Other()
    tts_backend._ENGINE_INSTANCES[FakeMLXEngine] = mlx
    tts_backend._ENGINE_INSTANCES[Other] = other
    try:
        client.post("/engines/omnivoice/runner", json={"runner": "mlx"})
        assert not mlx.unloaded  # selecting mlx keeps it
        client.post("/engines/omnivoice/runner", json={"runner": "pytorch"})
        assert mlx.unloaded and mlx.broker_stopped
        assert FakeMLXEngine not in tts_backend._ENGINE_INSTANCES
        assert tts_backend._ENGINE_INSTANCES[Other] is other
    finally:
        tts_backend._ENGINE_INSTANCES.pop(FakeMLXEngine, None)
        tts_backend._ENGINE_INSTANCES.pop(Other, None)


def test_switch_while_busy_still_stops_the_retired_broker():
    """A pytorch switch during a running MLX job stops the broker when the job ends."""
    pytest.importorskip("mlx_audio")
    from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend

    inst = OmniVoiceMLXBackend()
    broker = inst._get_broker()
    broker._ensure_thread()
    thread = broker._thread
    assert thread.is_alive()
    tts_backend._ENGINE_INSTANCES[OmniVoiceMLXBackend] = inst
    try:
        with tts_backend.engine_in_use(inst):
            assert tts_backend.drop_engine_instance("omnivoice-mlx")
            assert thread.is_alive()  # still serving the running job
        thread.join(5)
        assert not thread.is_alive()
    finally:
        tts_backend._ENGINE_INSTANCES.pop(OmniVoiceMLXBackend, None)
        inst.shutdown_broker()
