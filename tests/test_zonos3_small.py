"""ZONOS3-Small: registration, gating, pins, request mapping and failures.

Everything here uses fakes. No test loads the 40 GB model or needs MLX.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import struct
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO = "mlx-community/ZONOS3-Small-nvfp4"
REVISION = "e6c2dd6044cc5b5419e3d71c2edeb87c72d4ed96"
COMMIT = "c302cc23438b1d43b7c1b492f33b5b85ce422bee"
GIB = 1024 ** 3


@pytest.fixture
def z():
    import engines.zonos3_small as module

    return module


def _host(monkeypatch, z, system="darwin", machine="arm64", total=64 * GIB, mac="15.0"):
    monkeypatch.setattr(z.sys, "platform", system)
    monkeypatch.setattr(z.platform, "machine", lambda: machine)
    monkeypatch.setattr(z.platform, "mac_ver", lambda: (mac, ("", "", ""), ""))
    monkeypatch.setattr(z, "_total_memory_bytes", lambda: total)


def test_registered_lazily_opt_in_and_documented(z):
    from services import tts_backend as tb

    # By name: another test may have re-imported the engine package.
    registered = tb._REGISTRY["zonos3-small"]
    assert (registered.__module__, registered.__name__) == (
        "engines.zonos3_small", "Zonos3SmallBackend")
    assert tb._ENGINE_DOCS["zonos3-small"] == "docs/engines/zonos3-small.md"
    assert (ROOT / tb._ENGINE_DOCS["zonos3-small"]).is_file()
    assert "zonos3-small" in tb._INSTALL_HINTS
    cls = z.Zonos3SmallBackend
    assert cls.gpu_compat == ("mps",)
    assert cls.supports_voice_design and cls.supports_generation_seed


@pytest.mark.parametrize(
    "system,machine", [("win32", "AMD64"), ("linux", "x86_64"), ("darwin", "x86_64")]
)
def test_unavailable_off_apple_silicon(monkeypatch, z, system, machine):
    _host(monkeypatch, z, system, machine)
    ok, why = z.Zonos3SmallBackend.is_available()
    assert not ok and "Apple Silicon" in why


@pytest.mark.parametrize(
    "kwargs,word",
    [({"total": 16 * GIB}, "64 GB"), ({"total": 48 * GIB}, "64 GB"), ({"mac": "13.6"}, "macOS 14")],
)
def test_unavailable_on_a_mac_that_cannot_run_it(monkeypatch, z, kwargs, word):
    _host(monkeypatch, z, **kwargs)
    ok, why = z.Zonos3SmallBackend.is_available()
    assert not ok and word in why
    with pytest.raises(RuntimeError, match=word):
        z.Zonos3SmallBackend.extra_spawn_env(object.__new__(z.Zonos3SmallBackend))


def test_availability_asks_for_install_then_weights(monkeypatch, z):
    _host(monkeypatch, z)
    monkeypatch.setattr(z, "own_venv_python", lambda: None)
    assert "Install it" in z.Zonos3SmallBackend.is_available()[1]
    monkeypatch.setattr(z, "own_venv_python", lambda: Path(sys.executable))
    monkeypatch.setattr(z, "model_dir", lambda: None)
    assert "40 GB" in z.Zonos3SmallBackend.is_available()[1]
    monkeypatch.setattr(z, "model_dir", lambda: Path("/snapshot"))
    assert z.Zonos3SmallBackend.is_available() == (True, "ok (Apple Silicon, MLX)")


def test_model_dir_needs_every_file_of_the_pinned_revision(monkeypatch, z, tmp_path):
    import huggingface_hub

    asked = []

    def cached(repo, name, revision=None):
        asked.append((repo, revision))
        path = tmp_path / name
        return str(path) if path.is_file() else None

    monkeypatch.setattr(huggingface_hub, "try_to_load_from_cache", cached)
    for name in z.limits.REQUIRED_FILES[:-1]:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    assert z.model_dir() is None
    (tmp_path / z.limits.REQUIRED_FILES[-1]).write_bytes(b"x")
    assert z.model_dir() == tmp_path
    assert set(asked) == {(REPO, REVISION)}


def test_weights_runtime_and_licence_are_pinned(z):
    from services import hf_revisions, sidecar_install as si

    assert (z.limits.REPO_ID, z.limits.REVISION) == (REPO, REVISION)
    assert hf_revisions.revision_for(REPO) == REVISION
    records = json.loads((ROOT / "backend/config/model_licenses.json").read_text("utf-8"))
    (record,) = [m for m in records["models"] if m["id"] == REPO]
    assert record["license"] == "apache-2.0" and record["engines"] == ["zonos3-small"]

    spec = si.SPECS["zonos3-small"]
    assert spec.source_revision == z.limits.RUNTIME_REVISION == COMMIT
    assert spec.tarball_url.endswith(f"/cguldogan/mlx-audio/archive/{COMMIT}.tar.gz")
    # The commit's archive only: nothing names a branch.
    assert spec.repo_url == "" and spec.repo_ref is None
    assert "mlx==0.32.4" in spec.install_args
    assert spec.weights_repo_id is None

    catalogue = yaml.safe_load((ROOT / "backend/config/models.yaml").read_text("utf-8"))
    (row,) = [m for m in catalogue["models"] if m["repo_id"] == REPO]
    assert row["size_gb"] == 40.4 and row["min_ram_gb"] == 64 and row["min_macos"] == 14
    assert row["platforms"] == ["darwin-arm64"]
    assert row["required_files"] == list(z.limits.REQUIRED_FILES)
    assert "curated_on" not in row and not row.get("required")


def test_commit_archive_is_fetched_without_a_git_clone(monkeypatch, tmp_path):
    from services import sidecar_install as si

    fetched = []
    monkeypatch.setattr(si, "managed_checkout", lambda spec: tmp_path / "checkout")
    monkeypatch.setattr(si, "_run_logged", lambda *a, **k: pytest.fail("ran git"))

    def tarball(spec, job, checkout):
        fetched.append(spec.tarball_url)
        source = checkout / spec.source_required_path
        source.parent.mkdir(parents=True)
        source.write_text("")
        (checkout / spec.source_manifest).write_text("")

    monkeypatch.setattr(si, "_fetch_tarball", tarball)
    monkeypatch.setattr(si, "_job_step", lambda job, name: {})
    monkeypatch.setattr(si, "_log", lambda job, message: None)
    si._fetch_main_source(si.SPECS["zonos3-small"], {})
    assert fetched and COMMIT in fetched[0]


def test_catalogue_row_is_not_offered_below_its_memory(monkeypatch):
    import psutil
    from api.routers.setup import models

    monkeypatch.setattr(models, "_current_platform_tags", lambda: ["darwin", "darwin-arm64"])
    row = {"platforms": ["darwin-arm64"], "min_ram_gb": 64}
    for total, expected in ((16 * GIB, False), (64 * GIB, True)):
        monkeypatch.setattr(psutil, "virtual_memory", lambda t=total: types.SimpleNamespace(total=t))
        assert models._model_supported(row) is expected
    assert models._model_supported({"platforms": ["darwin-arm64"]})


@pytest.mark.parametrize("release, offered", [("13.3", False), ("14.0", True), ("26.1", True)])
def test_catalogue_row_needs_the_macos_its_engine_needs(monkeypatch, release, offered):
    from api.routers.setup import models

    monkeypatch.setattr(models, "_current_platform_tags", lambda: ["darwin", "darwin-arm64"])
    monkeypatch.setattr(models, "sys", types.SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(models._platform, "mac_ver", lambda: (release, ("", "", ""), ""))
    assert models._model_supported({"platforms": ["darwin-arm64"], "min_macos": 14}) is offered


def test_request_mapping(monkeypatch, z, tmp_path):
    import torch
    from services.subprocess_backend import SubprocessBackend

    sent = []
    monkeypatch.setattr(
        SubprocessBackend, "generate",
        lambda self, text, **kw: sent.append((text, kw)) or torch.zeros((1, 10)),
    )
    backend = object.__new__(z.Zonos3SmallBackend)
    ref = tmp_path / "ref.wav"
    backend.generate("Hi.", ref_audio=str(ref), ref_text="hello", instruct="calm",
                     seed=7, language="German", num_step=32, guidance_scale=2.0)
    backend.generate("Hi.", ref_text="no clip", description="low voice")
    assert sent == [
        ("Hi.", {"ref_audio": str(ref), "ref_text": "hello", "instruct": "calm", "seed": 7}),
        ("Hi.", {"instruct": "low voice"}),
    ]


def test_sidecar_environment_is_offline_and_tokenless(monkeypatch, z, tmp_path):
    _host(monkeypatch, z)
    monkeypatch.setattr(z, "model_dir", lambda: tmp_path)
    backend = object.__new__(z.Zonos3SmallBackend)
    env = {"HF_TOKEN": "secret", "PYTHONPATH": "/parent"}
    backend._apply_engine_env(env)
    assert "HF_TOKEN" not in env and env["PYTHONPATH"] == ""
    assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["OMNIVOICE_ZONOS3_SMALL_MODEL_DIR"] == str(tmp_path)


# ── sidecar ────────────────────────────────────────────────────────────────


@pytest.fixture
def worker(monkeypatch, z):
    """engines/zonos3_small/main.py imported the way the sidecar runs it."""
    folder = Path(z.__file__).parent
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location("zonos3_worker", folder / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _frames(stream: io.BytesIO) -> list[dict]:
    data, out = stream.getvalue(), []
    while data:
        (n,) = struct.unpack("!I", data[:4])
        out.append(json.loads(data[4:4 + n]))
        data = data[4 + n:]
    return out


def test_memory_thresholds(worker):
    limits = worker.limits
    assert "64 GB" in limits.memory_error(48 * GIB)
    assert "free memory" in limits.memory_error(64 * GIB, 30 * 10 ** 9)
    assert limits.memory_error(64 * GIB, 45 * 10 ** 9) is None


@pytest.mark.parametrize("memory", [(16 * GIB, 8 * GIB), (64 * GIB, 20 * GIB)])
def test_sidecar_refuses_before_loading(monkeypatch, worker, memory):
    monkeypatch.setattr(worker, "_memory", lambda: memory)
    monkeypatch.setitem(sys.modules, "mlx_audio", None)  # importing it would fail
    with pytest.raises(MemoryError, match="64 GB"):
        worker._load_model(io.BytesIO())


def test_sidecar_loads_a_local_path_and_maps_the_request(monkeypatch, worker, tmp_path):
    calls = {}

    class Audio(np.ndarray):
        def astype(self, dtype, *a, **k):
            return np.ndarray.astype(self, np.float32)

    class Model:
        def generate(self, text, **kwargs):
            calls["generate"] = (text, kwargs)
            audio = np.array([0.5, -0.5, 2.0], np.float32).view(Audio)
            yield types.SimpleNamespace(audio=audio, sample_rate=44100)

    def load(path):
        calls["load"] = path
        return Model()

    core = types.ModuleType("mlx.core")
    core.float32 = np.float32
    core.clear_cache = lambda: None
    mlx = types.ModuleType("mlx")
    mlx.core = core
    tts = types.ModuleType("mlx_audio.tts")
    tts.load = load
    for name, module in (("mlx", mlx), ("mlx.core", core),
                         ("mlx_audio", types.ModuleType("mlx_audio")), ("mlx_audio.tts", tts)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(worker, "_memory", lambda: (64 * GIB, 50 * 10 ** 9))
    monkeypatch.setenv("OMNIVOICE_ZONOS3_SMALL_MODEL_DIR", str(tmp_path))
    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"x")

    out = io.BytesIO()
    worker._handle_synthesize(
        {"text": "Hi.", "ref_audio": str(ref), "instruct": "calm", "seed": 7,
         "audio_format": "f32le"}, out,
    )
    assert calls["load"] == tmp_path and isinstance(calls["load"], Path)
    assert calls["generate"] == ("Hi.", {"ref_audio": str(ref), "instruct": "calm", "seed": 7})
    frames = _frames(out)
    assert {f["stage"] for f in frames if f["op"] == "progress"} == {"loading_model", "generating"}
    audio = np.frombuffer(base64.b64decode(frames[-1]["audio_pcm_b64"]), "<f4")
    assert audio.tolist() == [0.5, -0.5, 1.0] and frames[-1]["sample_rate"] == 44100


# ── the real protocol, with a stand-in sidecar script ──────────────────────


def _backend_running(monkeypatch, z, tmp_path, body: str):
    script = tmp_path / "sidecar.py"
    script.write_text(textwrap.dedent("""
        import json, struct, sys, time
        def send(o):
            b = json.dumps(o).encode()
            sys.stdout.buffer.write(struct.pack("!I", len(b)) + b)
            sys.stdout.buffer.flush()
        def recv():
            h = sys.stdin.buffer.read(4)
            return json.loads(sys.stdin.buffer.read(struct.unpack("!I", h)[0])) if h else None
        send({"op": "ready"})
        recv()
    """) + body)
    monkeypatch.setattr(z.Zonos3SmallBackend, "venv_python", classmethod(lambda c: Path(sys.executable)))
    monkeypatch.setattr(z.Zonos3SmallBackend, "sidecar_script", classmethod(lambda c: script))
    monkeypatch.setattr(z.Zonos3SmallBackend, "extra_spawn_env", lambda self: {})
    return z.Zonos3SmallBackend()


def test_sidecar_error_reaches_the_caller(monkeypatch, z, tmp_path):
    backend = _backend_running(monkeypatch, z, tmp_path, textwrap.dedent("""
        send({"op": "error", "stage": "synthesize",
              "message": "MemoryError: needs a 64 GB Mac"})
        time.sleep(30)
    """))
    try:
        with pytest.raises(RuntimeError, match="needs a 64 GB Mac"):
            backend.generate("Hi.")
    finally:
        backend.shutdown()


def test_cancelling_ends_the_sidecar(monkeypatch, z, tmp_path):
    from services.inference_cancellation import InferenceCancellation

    asked = tmp_path / "asked"
    backend = _backend_running(
        monkeypatch, z, tmp_path, f"open({str(asked)!r}, 'w').close()\ntime.sleep(60)\n")
    scope = InferenceCancellation()
    finished = threading.Event()

    def cancel_once_rendering():
        deadline = time.monotonic() + 30
        while not asked.exists() and time.monotonic() < deadline:
            if finished.wait(0.05):
                return
        scope.cancel()

    canceller = threading.Thread(target=cancel_once_rendering, daemon=True)
    began = time.monotonic()
    canceller.start()
    try:
        with scope.activate(), pytest.raises(RuntimeError):
            backend.generate("Hi.")
        assert asked.exists(), "the sidecar never got the request"
        # The sidecar sleeps 60 s: only a kill can end the wait sooner.
        assert time.monotonic() - began < 45
        assert backend._proc is None or backend._proc.poll() is not None
    finally:
        finished.set()
        canceller.join(1)
        backend.shutdown()
