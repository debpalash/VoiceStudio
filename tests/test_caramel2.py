import pytest
import numpy as np


def test_caramel_presets(monkeypatch):
    from services import tts_backend as tts

    engine = tts.get_backend_class("caramel-2")()
    assert engine.sample_rate == 48000
    assert engine.supported_languages == ["en"]
    assert not engine.supports_cloning and not engine.supports_voice_design
    calls = []

    class Model:
        def generate(self, text, voice, seed):
            calls.append((text, voice, seed))
            return np.ones(100, dtype=np.float32)

    monkeypatch.setattr(engine, "_model", Model())
    assert engine.generate("Hello.", voice="caramel-2-male", seed=0).shape == (1, 100)
    assert calls == [("Hello.", "caramel-2-male", 0)]
    engine.generate("Hello.")
    assert calls[-1][1] == "caramel-2-female"
    with pytest.raises(tts.TTSInputError):
        engine.generate("  ")


def test_caramel_missing_weights_offline(tmp_path, monkeypatch):
    from services import tts_backend as tts
    from services import hf_cache_repair

    monkeypatch.setattr(hf_cache_repair, "hf_cache_home", lambda: tmp_path)
    engine = tts.get_backend_class("caramel-2")()
    with pytest.raises(RuntimeError, match="Model Catalogue"):
        engine.generate("Hello.")


@pytest.mark.parametrize(
    "host,expected,dtype",
    [
        ("cuda", "cuda", "bf16"),
        ("mps", "mps", "fp32"),
        ("cpu", "cpu", "fp32"),
        ("privateuseone", "cpu", "fp32"),
    ],
)
def test_device_and_local_files(monkeypatch, tmp_path, host, expected, dtype):
    from services import caramel2, model_manager, tts_backend
    import huggingface_hub

    def snapshot(repo_id, **kwargs):
        assert repo_id == "naklecha/caramel-2"
        assert kwargs["local_files_only"] is True
        assert kwargs["revision"] == "c9d3330b16626cbbf49339387c67386326aed792"
        for filename in kwargs["allow_patterns"]:
            (tmp_path / filename).touch()
        return str(tmp_path)

    monkeypatch.setattr("core.device_caps.mlx_supported", lambda: (False, "unsupported"))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot)
    monkeypatch.setattr(model_manager, "get_best_device", lambda: host)
    monkeypatch.setattr(tts_backend.torch.cuda, "is_bf16_supported", lambda: True)
    monkeypatch.setattr(caramel2, "CaramelEngine", lambda root, device, dtype_name: (device, dtype_name))
    engine = tts_backend.Caramel2Backend()
    engine._ensure_loaded()
    assert engine._model == (expected, dtype)


def test_bundled_caramel_terms_match_pinned_documents():
    import hashlib
    import json
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1] / "backend"
    registry = json.loads((backend / "config/model_licenses.json").read_text(encoding="utf8"))
    row = next(item for item in registry["models"] if item["id"] == "naklecha/caramel-2")
    assert {doc["id"] for doc in row["documents"]} == {"license", "notice"}
    for doc in row["documents"]:
        data = (backend / "services/caramel2" / doc["id"].upper()).read_bytes()
        assert data.decode() == doc["text"]
        assert hashlib.sha256(data).hexdigest() == doc["sha256"]


@pytest.mark.parametrize("device,available", [("mps", True), ("mps", False), ("cpu", True)])
def test_caramel_metal_selection(monkeypatch, tmp_path, device, available):
    import sys
    from types import SimpleNamespace
    from services import caramel2, model_manager, tts_backend

    def snapshot(repo, files):
        for name in files:
            (tmp_path / name).touch()
        return tmp_path

    def load_mlx(root):
        assert root == tmp_path
        if device == "cpu":
            pytest.fail("CPU override must bypass MLX")
        return "metal"

    monkeypatch.setattr(tts_backend, "_installed_tts_snapshot", snapshot)
    monkeypatch.setattr(model_manager, "get_best_device", lambda: device)
    monkeypatch.setattr("core.device_caps.mlx_supported", lambda: (True, ""))
    monkeypatch.setitem(
        sys.modules,
        "services.caramel2.mlx_engine",
        SimpleNamespace(CaramelEngine=load_mlx) if available else None,
    )
    monkeypatch.setattr(caramel2, "CaramelEngine", lambda root, device, dtype_name: device)
    engine = tts_backend.Caramel2Backend()
    engine._ensure_loaded()
    assert engine._model == ("metal" if device == "mps" and available else device)


def test_caramel_serializes_first_generation(monkeypatch, tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from services import caramel2, model_manager, tts_backend

    engine = tts_backend.Caramel2Backend()
    started = threading.Barrier(2)
    loaded = []

    def snapshot(repo, files):
        for name in files:
            (tmp_path / name).touch()
        return tmp_path

    class Model:
        def __init__(self, *args, **kwargs):
            loaded.append(self)
            # Allow a competing loader to enter if the lock is missing.
            threading.Event().wait(0.1)

        def generate(self, *args):
            return np.ones(100, dtype=np.float32)

    def generate():
        started.wait(timeout=5)
        engine.generate("Hello.")

    monkeypatch.setattr(tts_backend, "_installed_tts_snapshot", snapshot)
    monkeypatch.setattr(model_manager, "get_best_device", lambda: "cpu")
    monkeypatch.setattr(caramel2, "CaramelEngine", Model)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(generate) for _ in range(2)]
        for job in jobs:
            job.result()
    assert loaded == [engine._model]


def test_caramel_speed(monkeypatch):
    from services import ffmpeg_utils, tts_backend

    if not ffmpeg_utils.find_ffmpeg():
        pytest.skip("ffmpeg unavailable")
    engine = tts_backend.Caramel2Backend()

    class Model:
        def generate(self, *args):
            return np.sin(np.arange(48000) * 0.1).astype(np.float32)

    monkeypatch.setattr(engine, "_model", Model())
    wav = engine.generate("Hello.", speed=2.0)
    assert 22000 < wav.shape[1] < 26000
