"""/generate must never speak in another voice because the chosen one is gone."""
import uuid

import pytest
import torch


@pytest.fixture
def client_engine(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    from services import tts_backend

    class Engine(tts_backend.TTSBackend):
        id = "kittentts"
        supports_cloning = True
        gpu_compat = ("cpu",)
        calls = []
        sample_rate = 24000
        supported_languages = ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kwargs):
            self.calls.append(kwargs)
            return torch.full((1, 2400), 0.1)

    monkeypatch.setitem(tts_backend._REGISTRY, Engine.id, Engine)
    monkeypatch.setattr(tts_backend, "_effective_backend_class", lambda _, cls, *a, **kw: cls)
    return TestClient(app, client=("127.0.0.1", 50000)), Engine


def _refused(response):
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "voice_missing"


@pytest.mark.parametrize("stream", [False, True])
def test_a_deleted_voice_is_refused_before_any_synthesis(client_engine, monkeypatch, stream):
    from services import gpu_gateway

    client, engine = client_engine
    loads = []

    async def load(**kwargs):
        loads.append(kwargs)

    monkeypatch.setattr(gpu_gateway, "prewarm", load)
    data = {"text": "Hello", "engine": engine.id, "stream": str(stream).lower()}
    _refused(client.post("/generate", data={**data, "profile_id": uuid.uuid4().hex}))
    assert not engine.calls and not loads
    # No voice at all still means the engine's own voice.
    assert client.post("/generate", data=data).status_code == 200
    assert engine.calls and loads


def test_a_voice_deleted_while_the_model_loads_is_refused(client_engine, monkeypatch):
    from core.db import db_conn, ensure_schema
    from services import gpu_gateway

    client, engine = client_engine
    ensure_schema()
    pid = uuid.uuid4().hex
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, kind, instruct, created_at) "
            "VALUES (?, 'Ava', 'clone', '', 1)", (pid,))

    async def load(**_kwargs):
        with db_conn() as conn:
            conn.execute("DELETE FROM voice_profiles WHERE id=?", (pid,))

    monkeypatch.setattr(gpu_gateway, "prewarm", load)
    _refused(client.post(
        "/generate", data={"text": "Hello", "engine": engine.id, "profile_id": pid}))
    assert not engine.calls
