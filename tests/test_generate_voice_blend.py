"""Voice blending through the normal synthesis request, without a CUDA model."""
import json
import os
import uuid

import pytest
import soundfile as sf
import torch


@pytest.fixture
def blend_client(monkeypatch):
    from fastapi.testclient import TestClient
    from core import voice_leases
    from services import tts_backend
    from main import app

    class FakeQwen(tts_backend.TTSBackend):
        id = "qwen3-tts"
        supports_cloning = True
        gpu_compat = ("cpu",)
        calls = []
        sample_rate = 24000
        supported_languages = ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kwargs):
            assert voice_leases.in_use(kwargs["ref_audio"])
            assert voice_leases.in_use(kwargs["blend_ref_audio"])
            self.calls.append(kwargs)
            return torch.full((1, 2400), .1)

    monkeypatch.setitem(tts_backend._REGISTRY, FakeQwen.id, FakeQwen)
    monkeypatch.setattr(tts_backend, "_effective_backend_class", lambda _, cls, *a, **kw: cls)
    return TestClient(app, client=("127.0.0.1", 50000)), FakeQwen


@pytest.fixture
def voices():
    from core.config import VOICES_DIR
    from core.db import db_conn, ensure_schema

    ensure_schema()
    ids = [uuid.uuid4().hex, uuid.uuid4().hex]
    names = [f"{pid}.wav" for pid in ids]
    paths = [os.path.join(VOICES_DIR, name) for name in names]
    os.makedirs(VOICES_DIR, exist_ok=True)
    for path in paths:
        sf.write(path, torch.full((24000,), .2).numpy(), 24000)
    with db_conn() as conn:
        conn.executemany(
            "INSERT INTO voice_profiles (id, name, kind, ref_audio_path, created_at) VALUES (?, ?, 'clone', ?, 1)",
            [(pid, pid, name) for pid, name in zip(ids, names)],
        )
    try:
        yield ids, paths
    finally:
        with db_conn() as conn:
            for pid in ids:
                conn.execute("DELETE FROM voice_profiles WHERE id=?", (pid,))
        for path in paths:
            os.remove(path)


@pytest.mark.parametrize("stream", [False, True])
def test_generate_blend_resolves_both_saved_clips_and_keeps_new_identity(blend_client, voices, stream):
    from core import voice_leases
    from core.db import db_conn
    from core.config import OUTPUTS_DIR

    client, engine = blend_client
    ids, paths = voices
    result = client.post("/generate", data={
        "engine": "qwen3-tts", "text": "First sentence. Second sentence.",
        "profile_id": ids[0], "blend_profile_id": ids[1], "blend_weight": ".35",
        "stream": str(stream).lower(), "max_chunk_chars": "20",
    })
    assert result.status_code == 200, result.text[:1000]
    aid = result.headers.get("X-Audio-Id")
    if stream:
        final = json.loads(result.text.splitlines()[-1])
        assert final["type"] == "done", final
        aid = final["id"]
    assert engine.calls
    for kwargs in engine.calls:
        assert kwargs["ref_audio"] == paths[0]
        assert kwargs["blend_ref_audio"] == paths[1]
        assert kwargs["blend_weight"] == .35
    assert not any(voice_leases.in_use(path) for path in paths)
    with db_conn() as conn:
        row = conn.execute("SELECT profile_id, audio_path FROM generation_history WHERE id=?", (aid,)).fetchone()
        assert row["profile_id"] is None
        conn.execute("DELETE FROM generation_history WHERE id=?", (aid,))
    os.remove(os.path.join(OUTPUTS_DIR, row["audio_path"]))


@pytest.mark.parametrize("weight", ["0", "1", "NaN", "-0.1"])
def test_bad_blend_weight_is_rejected_before_generation(blend_client, voices, weight):
    client, engine = blend_client
    ids, _ = voices
    result = client.post("/generate", data={
        "engine": "qwen3-tts", "text": "Hello", "profile_id": ids[0],
        "blend_profile_id": ids[1], "blend_weight": weight,
    })
    assert result.status_code == 422
    assert not engine.calls


def test_failed_transcription_releases_both_performance_references(blend_client, voices, monkeypatch):
    from api.routers import generation
    from core.voice_leases import in_use
    from services import tts_backend

    ids, paths = voices
    monkeypatch.setattr(tts_backend._REGISTRY["qwen3-tts"], "supports_emotion", True)

    async def interrupt(lease, factory):
        assert all(in_use(path) for path in paths)
        raise RuntimeError("reference interrupted")

    monkeypatch.setattr(generation, "_run_with_reference_lease", interrupt)
    with pytest.raises(RuntimeError, match="reference interrupted"):
        blend_client[0].post("/generate", data={
            "engine": "qwen3-tts", "text": "Test.", "profile_id": ids[0],
            "emo_profile_id": ids[1],
        })
    assert not any(in_use(path) for path in paths)
