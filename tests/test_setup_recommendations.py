"""Tests for GET /setup/recommendations — the per-platform curated preset.

The preset is data-driven from ``curated_on`` in ``backend/config/models.yaml``
(TTS-only-required change): only the TTS model is required, and each host
family gets its own curated ASR/TTS picks. These tests pin the resolution
logic per family by mocking ``_current_platform_tags`` — no hardware or
network needed.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def bundled_worker(monkeypatch, tmp_path):
    worker = tmp_path / "vs-asr"
    worker.touch()
    monkeypatch.setattr("services.speech_gguf.executable", lambda: worker)


@pytest.fixture(scope="module")
def client():
    from main import app
    return TestClient(app)


def _recommend(client, tags: list[str], **overrides) -> dict:
    from api.routers.setup import models as setup_models
    family = "mps" if "darwin-arm64" in tags else "rocm" if "rocm" in tags else "cuda" if "cuda" in tags else "cpu"
    hardware = {
        "device": family,
        "vram_gb": 12.0 if family in {"cuda", "rocm"} else None,
        "ram_gb": 32.0,
        "probe_ok": True,
        **overrides,
    }
    with patch.object(setup_models, "_current_platform_tags", return_value=tags), patch(
        "services.performance_budget.hardware_snapshot", return_value=hardware
    ):
        r = client.get("/setup/recommendations")
    assert r.status_code == 200
    return r.json()


def _ids(payload: dict) -> set[str]:
    return {m["repo_id"] for m in payload["models"]}


def test_required_models_is_tts_only():
    from api.routers.setup.models import REQUIRED_MODELS
    assert [rid for rid, _ in REQUIRED_MODELS] == ["k2-fsa/OmniVoice"]


def test_mac_arm_curates_mlx_whisper_not_ct2(client):
    ids = _ids(_recommend(client, ["darwin", "darwin-arm64"]))
    assert "k2-fsa/OmniVoice" in ids
    assert "mlx-community/whisper-large-v3-mlx" in ids
    assert "mlx-community/whisper-large-v3-turbo" in ids
    # The CT2 build stays available in the full catalog but is not the
    # Apple Silicon curated pick — MLX is Metal-accelerated, CT2 is CPU-only there.
    assert "Systran/faster-whisper-large-v3" not in ids
    assert "handy-computer/parakeet-tdt-0.6b-v3-gguf" in ids
    assert "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" not in ids


def test_cuda_curates_ct2_whisper_and_turbo(client):
    ids = _ids(_recommend(client, ["linux", "linux-x86_64", "cuda"]))
    assert "k2-fsa/OmniVoice" in ids
    assert "Systran/faster-whisper-large-v3" in ids
    assert "deepdml/faster-whisper-large-v3-turbo-ct2" in ids
    assert "handy-computer/parakeet-tdt-0.6b-v3-gguf" in ids
    assert "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" not in ids
    # MLX models never resolve off Apple Silicon.
    assert not any(rid.startswith("mlx-community/") for rid in ids)


def test_rocm_curates_pytorch_whisper_gpu_path(client):
    # ROCm hosts report both cuda (torch compat) and rocm tags.
    ids = _ids(_recommend(client, ["linux", "linux-x86_64", "cuda", "rocm"]))
    assert "openai/whisper-large-v3" in ids, (
        "PyTorch whisper is the ROCm GPU route (CTranslate2 has no ROCm backend)"
    )
    assert "Systran/faster-whisper-large-v3" in ids  # curated_on lists rocm explicitly
    # Curation ignores the compat 'cuda' tag on ROCm hosts: curated_on:[cuda]
    # means NVIDIA-tuned — entries that want the AMD preset list 'rocm'
    # explicitly. The CT2 turbo build is cuda/cpu-curated only.
    assert "deepdml/faster-whisper-large-v3-turbo-ct2" not in ids


def test_cpu_only_curates_ct2_and_parakeet(client):
    payload = _recommend(client, ["win32", "win32-AMD64", "cpu"])
    ids = _ids(payload)
    assert "Systran/faster-whisper-large-v3" in ids
    assert "deepdml/faster-whisper-large-v3-turbo-ct2" in ids
    assert "handy-computer/parakeet-tdt-0.6b-v3-gguf" in ids
    assert "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" not in ids
    assert "openai/whisper-large-v3" not in ids  # 3.1 GB PyTorch build: GPU hosts only


def test_only_tts_entries_are_marked_required(client):
    payload = _recommend(client, ["linux", "linux-x86_64", "cpu"])
    required = [m for m in payload["models"] if m["required"]]
    assert [m["repo_id"] for m in required] == ["k2-fsa/OmniVoice"]
    # ASR picks are present but optional — the wizard must not gate on them.
    assert any(m["role"] == "ASR" and not m["required"] for m in payload["models"])


def test_models_endpoint_exposes_curated_flag(client):
    r = client.get("/models")
    assert r.status_code == 200
    models = r.json()["models"]
    assert all("curated" in m for m in models)
    # The required TTS model is always curated.
    tts = next(m for m in models if m["repo_id"] == "k2-fsa/OmniVoice")
    assert tts["curated"] is True


def test_cpu_preset_lists_the_light_whisper_before_the_heavy_ones(client):
    models = _recommend(client, ["linux", "linux-x86_64", "cpu"])["models"]
    asr = [m["repo_id"] for m in models if m["role"] == "ASR"]
    small = asr.index("Systran/faster-whisper-small")
    for heavy in ("Systran/faster-whisper-large-v3", "deepdml/faster-whisper-large-v3-turbo-ct2"):
        assert small < asr.index(heavy), asr
    # The required TTS entry still leads the whole preset.
    assert models[0]["repo_id"] == "k2-fsa/OmniVoice"


def test_missing_speech_worker_curates_onnx(client, monkeypatch, tmp_path):
    monkeypatch.setattr("services.speech_gguf.executable", lambda: tmp_path / "missing")
    ids = _ids(_recommend(client, ["linux", "linux-x86_64", "cpu"]))
    assert "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8" in ids
    assert "handy-computer/parakeet-tdt-0.6b-v3-gguf" not in ids



def test_low_vram_cuda_curates_smaller_whisper_and_reports_working_memory(client):
    payload = _recommend(client, ["linux", "linux-x86_64", "cuda"], vram_gb=4.0, ram_gb=16.0)
    models = {model["repo_id"]: model for model in payload["models"]}
    assert "Systran/faster-whisper-small" in models
    assert "deepdml/faster-whisper-large-v3-turbo-ct2" in models
    assert "Systran/faster-whisper-large-v3" not in models
    assert models["Systran/faster-whisper-small"]["memory_estimate"]["vram_gb"] == 1.5
    assert models["deepdml/faster-whisper-large-v3-turbo-ct2"]["memory_estimate"]["vram_gb"] == 3
    assert models["KittenML/kitten-tts-mini-0.8"]["memory_estimate"]["vram_gb"] == 0
    assert models["k2-fsa/OmniVoice"]["required"]


def test_apple_silicon_does_not_count_unified_memory_as_vram(client):
    payload = _recommend(client, ["darwin", "darwin-arm64"], ram_gb=8.0)
    models = {model["repo_id"]: model for model in payload["models"]}
    assert models["mlx-community/whisper-large-v3-turbo"]["memory_estimate"] == {
        "ram_gb": 3, "vram_gb": None,
    }


def test_unknown_hardware_preserves_curated_options(client):
    payload = _recommend(client, ["linux", "linux-x86_64", "cuda"], vram_gb=1.0, probe_ok=False)
    assert "Systran/faster-whisper-large-v3" in _ids(payload)


def test_rocm_ct2_probe_is_shared_only_within_one_catalogue_request(client, monkeypatch):
    from api.routers.setup import models

    monkeypatch.setattr(models, "_cached", lambda key: None)
    monkeypatch.setattr(models, "_set_cache", lambda key, value: None)
    monkeypatch.setattr(models, "_current_platform_tags", lambda: ["win32", "win32-AMD64", "rocm"])
    monkeypatch.setattr(models, "_model_supported", lambda model, tags=None: True)
    hardware = {"device": "rocm", "vram_gb": 12.0, "ram_gb": 32.0, "probe_ok": True}
    with patch("services.performance_budget.hardware_snapshot", return_value=hardware), patch(
        "core.windows_rocm.ct2.hip_ct2_available", return_value=False
    ) as probe:
        for count in (1, 2):
            rows = client.get("/models").json()["models"]
            assert len([row for row in rows if row["repo_id"].startswith("Systran/faster-whisper-")]) > 1
            assert probe.call_count == count


@pytest.mark.parametrize("endpoint", ["list_models", "recommendations"])
def test_one_platform_probe_per_request(monkeypatch, endpoint):
    from api.routers.setup import models

    monkeypatch.setattr(models, "_cached", lambda key: None)
    monkeypatch.setattr(models, "_set_cache", lambda key, value: None)
    for tags in (["linux", "linux-x86_64", "cpu"], ["win32", "win32-AMD64", "cuda"]):
        with patch.object(models, "_current_platform_tags", return_value=tags) as probe:
            result = getattr(models, endpoint)()
        probe.assert_called_once_with()
        if endpoint == "list_models":
            assert result["platform_tags"] == tags
            gated = [m for m in result["models"] if m.get("platforms") == ["cuda"]]
            assert gated and all(m["supported"] == ("cuda" in tags) for m in gated)
        else:
            assert result["device"]["label"].startswith("Windows" if "cuda" in tags else "Linux")


def test_catalogue_disclosures_share_one_digest_per_refresh(monkeypatch, tmp_path):
    import json

    from api.routers.setup import models
    from services import model_licenses as ml

    monkeypatch.setattr(models, "_cached", lambda key: None)
    monkeypatch.setattr(models, "_set_cache", lambda key, value: None)
    registry = ml.load_registry()
    original_digest = ml.digest
    hashed = []

    def count_digest(value):
        if isinstance(value, dict) and "models" in value:
            hashed.append(value["registry_version"])
        return original_digest(value)

    monkeypatch.setattr(ml, "digest", count_digest)
    path = tmp_path / "registry.json"
    monkeypatch.setattr(ml, "REGISTRY_PATH", path)
    for version in ("first", "second"):
        registry = {**registry, "registry_version": version}
        path.write_text(json.dumps(registry), encoding="utf-8")
        result = models.list_models()
        fingerprints = {row["license_info"].get("registry_digest") for row in result["models"]}
        assert fingerprints - {None} == {original_digest(registry)}
    assert hashed == ["first", "second"]
    path.write_text("{}", encoding="utf-8")
    assert ml.safe_disclosure(registry["models"][0]["id"])["blockers"] == ["registry_invalid"]
    path.unlink()
    assert ml.safe_disclosure(registry["models"][0]["id"])["blockers"] == ["registry_invalid"]
