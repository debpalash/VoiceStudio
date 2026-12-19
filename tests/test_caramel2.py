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
        def generate(self, text, voice, seed, **kwargs):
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
    monkeypatch.setattr("services.hf_cache_repair.hf_cache_home", lambda: tmp_path)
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


@pytest.mark.parametrize(
    "device,available", [("mps", True), ("mps", False), ("mps", "broken"), ("mps", "cancelled"), ("cpu", True)]
)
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
        if available == "cancelled":
            scope.cancel()
            raise RuntimeError("Cancelled during initialization")
        if available == "broken":
            raise RuntimeError("Metal initialization failed")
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
    if available == "cancelled":
        from services.inference_cancellation import InferenceCancellation

        scope = InferenceCancellation()
        with scope.activate(), pytest.raises(RuntimeError, match="cancelled"):
            engine._ensure_loaded()
        assert engine._model is None
        return
    engine._ensure_loaded()
    if device == "mps" and available is True:
        assert isinstance(engine._model, caramel2.MetalWorker)
        assert engine._model._model == "metal"
    else:
        assert engine._model == device


def test_caramel_serializes_first_generation(monkeypatch, tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from services import caramel2, model_manager, tts_backend

    engine = tts_backend.Caramel2Backend()
    first_loading = threading.Event()
    second_entering = threading.Event()
    lock = engine._generation_lock

    class ObservedLock:
        def __enter__(self):
            if first_loading.is_set():
                second_entering.set()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    monkeypatch.setattr(engine, "_generation_lock", ObservedLock())
    loaded = []

    def snapshot(repo, files):
        for name in files:
            (tmp_path / name).touch()
        return tmp_path

    class Model:
        def __init__(self, *args, **kwargs):
            loaded.append(self)
            first_loading.set()
            assert second_entering.wait(5)

        def generate(self, *args, **kwargs):
            return np.ones(100, dtype=np.float32)

    monkeypatch.setattr(tts_backend, "_installed_tts_snapshot", snapshot)
    monkeypatch.setattr(model_manager, "get_best_device", lambda: "cpu")
    monkeypatch.setattr(caramel2, "CaramelEngine", Model)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(engine._ensure_loaded)
        assert first_loading.wait(5)
        second = pool.submit(engine.generate, "Hello.")
        first.result()
        second.result()
    assert loaded == [engine._model]


def test_caramel_speed(monkeypatch):
    from services import ffmpeg_utils, tts_backend

    if not ffmpeg_utils.find_ffmpeg():
        pytest.skip("ffmpeg unavailable")
    engine = tts_backend.Caramel2Backend()

    class Model:
        def generate(self, *args, **kwargs):
            return np.sin(np.arange(48000) * 0.1).astype(np.float32)

    monkeypatch.setattr(engine, "_model", Model())
    wav = engine.generate("Hello.", speed=2.0)
    assert 22000 < wav.shape[1] < 26000


@pytest.mark.parametrize("tone", ["normal", "thinking", "happy", "excited", "serious", "shout"])
def test_caramel_delivery(monkeypatch, tone):
    from services import tts_backend

    class Model:
        def generate(self, text, voice, seed, **options):
            assert text == "Um, <p:500> I... I think so."
            assert voice == "caramel-2-male" and seed == 0
            assert options == dict(style=tone, steps=10, best_of=1, schedule="flat125")
            return np.ones(100, dtype=np.float32)

    engine = tts_backend.Caramel2Backend()
    monkeypatch.setattr(engine, "_model", Model())
    engine.generate(
        "Um, <p:500> I... I think so.",
        voice="caramel-2-male",
        seed=0,
        tone=tone,
        num_step=10,
        best_of=1,
        schedule="flat125",
    )


@pytest.mark.parametrize("options,expected", [({}, 7), ({"num_step": 32}, 32)])
def test_caramel_stream(monkeypatch, options, expected):
    from services import tts_backend

    class Model:
        def stream(self, text, voice, seed, style, steps):
            assert steps == expected
            assert (text, voice, seed, style) == ("Hi.", "caramel-2-male", 0, "happy")
            yield np.ones(15360, dtype=np.float32)
            yield np.zeros(7680, dtype=np.float32)

    engine = tts_backend.Caramel2Backend()
    monkeypatch.setattr(engine, "_model", Model())
    assert engine.can_stream() and not engine.can_stream(speed=2)
    chunks = engine.stream_audio("Hi.", voice="caramel-2-male", seed=0, tone="happy", **options)
    assert [tuple(chunk.shape) for chunk in chunks] == [(1, 15360), (1, 7680)]


@pytest.mark.parametrize("stream", [False, True])
def test_caramel_request_preserves_delivery_on_all_chunks(monkeypatch, stream):
    from fastapi.testclient import TestClient
    from main import app
    from services.tts_backend import Caramel2Backend
    import torch

    calls = []

    def generate(self, text, **kwargs):
        calls.append(kwargs)
        return torch.ones(1, 24000) * 0.1

    async def passthrough(audio, *args, **kwargs):
        return audio

    monkeypatch.setattr("services.watermark.mark_synthetic_async", passthrough)
    monkeypatch.setattr(Caramel2Backend, "_ensure_loaded", lambda self: None)
    monkeypatch.setattr(Caramel2Backend, "generate", generate)
    client = TestClient(app, client=("127.0.0.1", 50000))
    data = dict(
        engine="caramel-2",
        text="First sentence here. Second sentence follows. Third sentence ends.",
        preset_voice="caramel-2-male",
        emotion="thinking",
        caramel_best_of=2,
        caramel_schedule="flat125",
        num_step=10,
        seed=0,
        max_chunk_chars=28,
        stream=stream,
    )
    result = client.post("/generate", data=data)
    assert result.status_code == 200, result.content[:300]
    if stream:
        import json

        frames = [json.loads(line) for line in result.text.splitlines()]
        assert frames[-1]["type"] == "done"
        assert all(frame["type"] != "error" for frame in frames)
    assert len(calls) == 3
    for call in calls:
        assert call["voice"] == "caramel-2-male"
        assert call["tone"] == "thinking" and call["best_of"] == 2
        assert call["schedule"] == "flat125" and call["num_step"] == 10
        assert call["seed"] == 0
    for invalid in (
        {"emotion": "angry"},
        {"caramel_best_of": 5},
        {"caramel_schedule": "bad"},
        {"num_step": 1},
    ):
        assert client.post("/generate", data={**data, **invalid}).status_code == 422


def test_mlx_file_and_stream_share_model_thread(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    from services.caramel2 import MetalWorker

    class Model:
        def __init__(self, root):
            self.thread = threading.get_ident()

        def generate(self):
            return threading.get_ident() == self.thread

        def stream(self):
            yield threading.get_ident() == self.thread

    adapter = MetalWorker(Model, tmp_path)
    with ThreadPoolExecutor(1) as worker:
        assert worker.submit(adapter.generate).result()
        assert list(adapter.stream()) == [True]
        assert worker.submit(adapter.generate).result()


def test_caramel_boundaries(monkeypatch):
    from services.tts_backend import Caramel2Backend, TTSInputError
    from services.inference_cancellation import InferenceCancellation

    engine = Caramel2Backend()
    chunks, *_ = engine._inputs("a" * 239 + "<p:500> Hello!", {})
    assert "<p:500>" in chunks[-1]
    monkeypatch.setattr(engine, "_model", object())
    with pytest.raises(TTSInputError):
        engine.generate("Hi.", speed=0.01)
    scope = InferenceCancellation()
    with scope.activate():
        scope.cancel()
        with pytest.raises(RuntimeError, match="cancelled"):
            engine.generate("Hi.")


def test_caramel_voice_asset_size(tmp_path):
    from services.model_catalogue import catalogue_entry, snapshot_is_complete

    model = catalogue_entry("naklecha/caramel-2")
    for name in model["required_files"]:
        with (tmp_path / name).open("wb") as f:
            f.truncate(5 * 1024**2)
    voices = tmp_path / "voices.safetensors"
    with voices.open("wb") as f:
        f.truncate(1_789_343)
    assert snapshot_is_complete(model, str(tmp_path))
    voices.write_bytes(b"partial")
    assert not snapshot_is_complete(model, str(tmp_path))


@pytest.mark.parametrize("progress", ["patch", "chunk_then_patch", "silent"])
def test_metal_guard_tracks_actual_patch_progress(tmp_path, monkeypatch, progress):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from services import inference_cancellation, model_manager as mm
    from services.caramel2 import MetalWorker, _patch_completed

    ready, release = threading.Event(), threading.Event()
    now = 100.0
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(mm, "time", clock)
    monkeypatch.setattr(inference_cancellation, "time", SimpleNamespace(monotonic=lambda: now + 1))
    monkeypatch.setattr(mm, "GENERATE_PROGRESS_GRACE_S", 300.0)

    class Model:
        def __init__(self, root):
            pass

        def generate(self):
            if progress != "silent":
                _patch_completed()
            ready.set()
            assert release.wait(5)
            return "audio"

    adapter = MetalWorker(Model, tmp_path)

    def render():
        if progress == "chunk_then_patch":
            mm.report_generate_progress()
        return adapter.generate()

    real_wait = asyncio.wait

    async def advance(tasks, **kwargs):
        nonlocal now
        if len(tasks) == 2:  # Queue admission
            return await real_wait(tasks, **kwargs)
        if now == 100:
            assert ready.wait(5)
            # The patch expires after 30s. A previous chunk still has 300s.
            now += 40 if progress == "chunk_then_patch" else 10
            return set(), tasks
        release.set()
        return await real_wait(tasks, **kwargs)

    monkeypatch.setattr(asyncio, "wait", advance)
    with ThreadPoolExecutor(1) as pool:
        job = mm.run_on_gpu_pool_guarded(render, timeout=5, executor=pool)
        try:
            if progress == "silent":
                with pytest.raises(mm.GpuJobTimeoutError, match="inference worker"):
                    asyncio.run(job)
            else:
                assert asyncio.run(job) == "audio"
        finally:
            release.set()


def test_metal_cancellation_releases_worker(tmp_path):
    from services.caramel2 import MetalWorker, _patch_completed
    from services.inference_cancellation import InferenceCancellation, current_cancellation

    class Model:
        def __init__(self, root):
            pass

        def generate(self):
            _patch_completed()
            return current_cancellation()

    worker = MetalWorker(Model, tmp_path)
    scope = InferenceCancellation()
    with scope.activate():
        assert worker.generate() is scope
        scope.cancel()
        with pytest.raises(RuntimeError, match="cancelled"):
            worker.generate()
    assert scope.delegate_ident is None
    assert worker.generate() is None


def test_caramel_paused_stream_never_blocks_pool(monkeypatch):
    from services import tts_backend as tts

    engine = tts.Caramel2Backend()
    monkeypatch.setattr(engine, "_model", object())
    with tts.engine_in_use(engine, native=True):
        with pytest.raises(tts.EngineBusyError):
            engine._ensure_loaded()
        with pytest.raises(tts.EngineBusyError):
            engine.generate("Hi.")


@pytest.mark.parametrize("options", [{"ref_audio": "saved.wav"}, {"voice": "saved-profile"}])
def test_caramel_rejects_unsupported_voices(options):
    from services import tts_backend as tts

    with pytest.raises(tts.TTSInputError):
        tts.Caramel2Backend._inputs("Hi.", options)


def test_buffered_caramel_cancels_between_vocoder_passes():
    from types import SimpleNamespace
    import torch
    from services.caramel2 import CaramelEngine
    from services.inference_cancellation import InferenceCancellation

    scope = InferenceCancellation()
    engine = object.__new__(CaramelEngine)
    engine._patches_batch = lambda *args: [(torch.ones(1), True)] * 4
    calls = []

    def decode(patches):
        calls.append(patches)
        scope.cancel()
        return np.zeros(1)

    engine.vocoder = SimpleNamespace(decode=decode)
    with scope.activate(), pytest.raises(RuntimeError, match="cancelled"):
        engine.generate("hello", "voice", 0)
    assert len(calls) == 1


def test_cancel_during_speed_adjustment_kills_and_reaps_ffmpeg(monkeypatch):
    import subprocess
    import threading
    import torch
    from services import ffmpeg_utils, tts_backend
    from services.inference_cancellation import InferenceCancellation

    scope = InferenceCancellation()
    killed = threading.Event()
    reaped = threading.Event()

    class Process:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            reaped.set()

        def communicate(self, input=None, timeout=None):
            scope.cancel()
            assert killed.wait(2)
            self.returncode = -9
            return b"", b""

        def kill(self):
            killed.set()

    monkeypatch.setattr(ffmpeg_utils, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(subprocess, "Popen", Process)
    with scope.activate(), pytest.raises(RuntimeError, match="cancelled"):
        tts_backend._apply_speed(torch.zeros(1, 48), 48000, 1.5)
    assert killed.is_set() and reaped.is_set()
