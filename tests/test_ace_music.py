import pytest


def test_offline_install_and_platform_recipe():
    from services import sidecar_install as si, hf_revisions
    from engines import ace_music
    from engines.ace_music import ENGINE, REPO, installed

    spec = si.SPECS[ENGINE]
    assert spec.weights_revision == hf_revisions.revision_for(REPO)
    assert (
        "dit/*" in spec.weights_allow_patterns
        and "decoder/*" in spec.weights_allow_patterns
    )
    assert ("lm-mlx-4bit/*" in spec.weights_allow_patterns) != (
        "lm/*" in spec.weights_allow_patterns
    )
    if not ace_music.MLX:
        assert "lm-int4/*" in spec.weights_allow_patterns
        assert any(name.startswith("lm-int4/") for name, _ in spec.weights_manifest)
    assert isinstance(installed(), bool)


def test_request_limits():
    from api.routers.music import Song
    from pydantic import ValidationError

    assert Song(prompt=" piano ", seed=0).prompt == "piano"
    assert Song(prompt="p" * 4094, lyrics="a\n\n").lyrics == "a\n\n"
    for extra in (
        {"prompt": "  "},
        {"lyrics": "x" * 4096},
        {"duration": 601},
        {"seed": -1},
    ):
        with pytest.raises(ValidationError):
            Song.model_validate({"prompt": "jazz", **extra})


@pytest.mark.asyncio
async def test_music_render(monkeypatch):
    import torch
    from api.routers import music, generation
    from services import model_acceptance, watermark
    from engines import ace_music

    calls = []
    monkeypatch.setattr(
        model_acceptance, "ensure_accepted", lambda ids: calls.append(list(ids))
    )
    monkeypatch.setattr(ace_music, "installed", lambda: True)

    def render(**kw):
        calls.append(kw)
        return torch.zeros((2, 4800))

    async def mark(audio, rate, **kw):
        assert rate == 48000
        return audio + 0.1

    async def finalize(audio, rate, **kw):
        assert kw["already_marked"] and kw["history_mode"] == "music"
        assert music.read_recipe(kw["instruct"])["lyrics"] == "[Verse]\nRain"
        assert audio.shape == (2, 4800) and audio.min() > 0
        return audio, dict(id="test", filename="test.wav", duration=0.1, gen_time=1)

    monkeypatch.setattr(ace_music, "render", render)
    monkeypatch.setattr(watermark, "mark_synthetic_async", mark)
    monkeypatch.setattr(generation, "_finalize_generation", finalize)
    song = music.Song(prompt="jazz", lyrics="[Verse]\nRain", seed=0, duration=30)
    from unittest.mock import AsyncMock

    request = AsyncMock()
    request.is_disconnected.return_value = False
    result = await music.generate(song, request)
    assert calls == [[ace_music.REPO], song.model_dump(exclude={"direction", "credits", "parent", "operation", "source_track"})]
    assert result["audio_url"] == "/audio/test.wav"


def test_install_checks_terms_before_start(monkeypatch):
    from api.routers import engines
    from engines import ace_music
    from services import model_acceptance, sidecar_install

    def refuse(ids):
        assert ids == [ace_music.REPO]
        raise PermissionError("terms")

    monkeypatch.setattr(model_acceptance, "ensure_accepted", refuse)
    monkeypatch.setattr(
        sidecar_install, "start_install", lambda _: pytest.fail("download")
    )
    with pytest.raises(PermissionError):
        engines.install_sidecar_engine(ace_music.ENGINE)


def test_managed_worker_stereo_and_privacy(monkeypatch, tmp_path):
    import sys
    from pathlib import Path
    from core import contained_subprocess
    from engines import ace_music
    from services import sidecar_install

    script = tmp_path / "fixture.py"
    script.write_text("""
import json, pathlib, wave
song = json.loads(pathlib.Path("input.json").read_text(encoding="utf-8"))
assert song["prompt"] == "private prompt" and song["lyrics"] == "private lyrics"
pathlib.Path("take").mkdir()
with wave.open("take/music.wav", "wb") as w:
    w.setparams((2, 2, 48000, 0, "NONE", ""))
    w.writeframes(bytes([0, 32, 0, 64]) * 4800)
""")
    spawn = contained_subprocess.spawn_owned
    dirs = []

    def fixture(cmd, **kwargs):
        assert "private" not in cmd
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        dirs.append(Path(kwargs["cwd"]))
        return spawn([sys.executable, str(script)], **kwargs)

    monkeypatch.setattr(sidecar_install, "managed_checkout", lambda _: tmp_path)
    monkeypatch.setattr(contained_subprocess, "spawn_owned", fixture)
    audio = ace_music.render(prompt="private prompt", lyrics="private lyrics")
    assert audio.shape == (2, 4800)
    assert audio[:, 0].tolist() == [0.25, 0.5]
    assert not dirs[0].exists()


def test_missing_nested_weights_require_repair(tmp_path, monkeypatch):
    from dataclasses import replace
    from services import sidecar_install as si
    from engines import ace_music

    spec = replace(
        si.SPECS[ace_music.ENGINE],
        weights_manifest=(("lm/loop/weights.safetensors", 5),),
    )
    monkeypatch.setattr(si, "managed_checkout", lambda _: tmp_path)
    root = tmp_path / spec.weights_subdir
    path = root / "lm/loop/weights.safetensors"
    path.parent.mkdir(parents=True)
    (root / si._WEIGHTS_COMPLETE_MARKER).write_text(
        f"{spec.weights_repo_id}\n{spec.weights_revision}\n"
    )
    assert not si._weights_present(spec)
    path.write_bytes(b"short")
    assert si._weights_present(spec)
    path.write_bytes(b"x")
    assert not si._weights_present(spec)


def test_music_direction_and_limits():
    from api.routers.music import Song
    from pydantic import ValidationError

    song = Song(prompt="Slow waltz", direction={"age": "40", "personality": "shy"})
    assert song.render_prompt == "Slow waltz\nage: 40, personality: shy"
    with pytest.raises(ValidationError):
        Song(prompt="x" * 4090, direction={"genre": "Classical"})



def test_extension_keeps_original_prefix_and_crossfades(tmp_path):
    import torch
    from engines.ace_music import RATE, join_sections

    original = torch.full((2, RATE), 0.2)
    extension = torch.full((2, RATE), -0.2)
    result = join_sections(original, extension)
    assert result.shape == (2, RATE * 3 // 2)
    assert result.T.is_contiguous()
    assert torch.equal(result[:, : RATE // 2], original[:, : RATE // 2])
    assert torch.equal(result[:, RATE:], extension[:, RATE // 2 :])
    assert torch.allclose(result[:, RATE // 2], original[:, 0])
    assert torch.allclose(result[:, RATE - 1], extension[:, 0])

    # The new storage layout must produce precisely the same exported WAV.
    from services.generation_audio import save_generation_wav

    overlap = RATE // 2
    fade = torch.linspace(0, 1, overlap)
    transition = original[:, -overlap:] * (1 - fade) + extension[:, :overlap] * fade
    reference = torch.cat((original[:, :-overlap], transition, extension[:, overlap:]), dim=-1)
    save_generation_wav(tmp_path / "reference.wav", reference, RATE)
    save_generation_wav(tmp_path / "result.wav", result, RATE)
    assert (tmp_path / "result.wav").read_bytes() == (tmp_path / "reference.wav").read_bytes()


def test_music_derivation_requires_a_source_track():
    from pydantic import ValidationError
    from api.routers.music import Song

    with pytest.raises(ValidationError):
        Song(prompt="Jazz", operation="extend")
    with pytest.raises(ValidationError):
        Song(prompt="Jazz", source_track="track")
    assert Song(prompt="Jazz", operation="remix", source_track="track").source_track == "track"


def _write_fake_int4(monkeypatch, tmp_path, *, complete=True):
    """A tiny stand-in for the published INT4 package (real files are 1.9 GB)."""
    from engines.ace_music import worker

    monkeypatch.setattr(worker, "INT4_WEIGHTS", (("config.json", 2), ("model.safetensors", 4)))
    packed = tmp_path / "models" / "lm-int4"
    packed.mkdir(parents=True)
    (packed / "config.json").write_text("{}", encoding="utf-8")
    if complete:
        (packed / "model.safetensors").write_bytes(b"data")
    return packed


def test_worker_gpu_plan_uses_captured_graph_and_low_vram(monkeypatch, tmp_path):
    import json
    import os
    import sys
    from pathlib import Path
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 8539602944, "hip": True})
    monkeypatch.setattr(worker, "captured_graph_available", lambda: True)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.delenv("ACEMUSIC_LOW_VRAM", raising=False)
    monkeypatch.delenv("ACEMUSIC_AUDIO_VRAM_GIB", raising=False)
    packed = _write_fake_int4(monkeypatch, tmp_path)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)
        seen["env"] = (os.environ.get("ACEMUSIC_LOW_VRAM"), os.environ.get("ACEMUSIC_AUDIO_VRAM_GIB"))

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "nanovllm"
    assert argv[argv.index("--bits") + 1] == "4"
    assert Path(argv[argv.index("--target") + 1]).resolve() == packed.resolve()
    assert "--staged" in argv
    assert seen["env"] == ("1", "4")


@pytest.mark.parametrize("failure", [RuntimeError("kernel for: Piano"), SystemExit(1)])
def test_worker_retries_on_transformers_when_the_int4_runtime_fails(
    monkeypatch, tmp_path, failure,
):
    import json
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 24 * 2**30, "hip": False})
    monkeypatch.setattr(worker, "captured_graph_available", lambda: True)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    _write_fake_int4(monkeypatch, tmp_path)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 7, "score": False,
    }), encoding="utf-8")
    tried = []

    def generate():
        tried.append(sys.argv[sys.argv.index("--lm-backend") + 1])
        if len(tried) == 1:
            (tmp_path / "half-done").mkdir()
            raise failure
        assert "--target" not in sys.argv and "--bits" not in sys.argv
        assert sys.argv[sys.argv.index("--seed") + 1] == "7"

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()

    assert tried == ["nanovllm", "transformers"]
    assert not (tmp_path / "half-done").exists()
    assert (tmp_path / "models").exists()
    # The reason names the kind of failure, never text from the prompt.
    assert (tmp_path / "fallback.txt").read_text(encoding="utf-8") == type(failure).__name__


def test_a_fallback_is_logged_with_its_reason(monkeypatch, tmp_path, caplog):
    import sys
    from core import contained_subprocess
    from engines import ace_music
    from services import sidecar_install

    script = tmp_path / "fixture.py"
    script.write_text("""
import pathlib, wave
pathlib.Path("fallback.txt").write_text("OutOfMemoryError")
pathlib.Path("take").mkdir()
with wave.open("take/music.wav", "wb") as w:
    w.setparams((2, 2, 48000, 0, "NONE", ""))
    w.writeframes(bytes(4800))
""")
    spawn = contained_subprocess.spawn_owned
    monkeypatch.setattr(sidecar_install, "managed_checkout", lambda _: tmp_path)
    monkeypatch.setattr(contained_subprocess, "spawn_owned",
                        lambda _cmd, **kwargs: spawn([sys.executable, str(script)], **kwargs))
    with caplog.at_level("WARNING"):
        ace_music.render(prompt="private prompt", lyrics="")
    assert "OutOfMemoryError" in caplog.text
    assert "private" not in caplog.text


def test_worker_legacy_gpu_install_keeps_transformers_until_upgrade(monkeypatch, tmp_path):
    import json
    import os
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 8539602944, "hip": True})
    monkeypatch.setattr(worker, "captured_graph_available", lambda: True)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.delenv("ACEMUSIC_LOW_VRAM", raising=False)
    monkeypatch.delenv("ACEMUSIC_AUDIO_VRAM_GIB", raising=False)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)
        seen["low_vram"] = os.environ.get("ACEMUSIC_LOW_VRAM")

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "transformers"
    assert "--bits" not in argv and "--target" not in argv
    assert seen["low_vram"] == "1"


def test_worker_without_gpu_keeps_transformers_baseline(monkeypatch, tmp_path):
    import json
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: None)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.delenv("ACEMUSIC_LOW_VRAM", raising=False)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)
        seen["low_vram"] = "ACEMUSIC_LOW_VRAM" in __import__("os").environ

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "transformers"
    assert "--bits" not in argv
    assert not seen["low_vram"]


def test_worker_gpu_without_triton_keeps_transformers_and_low_vram_audio(monkeypatch, tmp_path):
    import json
    import os
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 8 * 2**30, "hip": False})
    monkeypatch.setattr(worker, "captured_graph_available", lambda: False)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.delenv("ACEMUSIC_LOW_VRAM", raising=False)
    monkeypatch.delenv("ACEMUSIC_AUDIO_VRAM_GIB", raising=False)
    # A complete INT4 package is present, so the missing Triton is the only
    # reason the captured-graph runtime is not chosen.
    _write_fake_int4(monkeypatch, tmp_path)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)
        seen["low_vram"] = (
            os.environ.get("ACEMUSIC_LOW_VRAM"), os.environ.get("ACEMUSIC_AUDIO_VRAM_GIB")
        )

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "transformers"
    assert "--bits" not in argv and "--target" not in argv
    # Low-VRAM belongs to the audio worker, so a small GPU keeps it even when
    # the language model stays on the Transformers baseline.
    assert seen["low_vram"] == ("1", "3.5")


def test_worker_gpu_with_partial_int4_keeps_transformers(monkeypatch, tmp_path):
    import json
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 8539602944, "hip": True})
    monkeypatch.setattr(worker, "captured_graph_available", lambda: True)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.delenv("ACEMUSIC_LOW_VRAM", raising=False)
    monkeypatch.delenv("ACEMUSIC_AUDIO_VRAM_GIB", raising=False)
    _write_fake_int4(monkeypatch, tmp_path, complete=False)
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "transformers"
    assert "--bits" not in argv and "--target" not in argv


def test_worker_int4_manifest_matches_the_engine_manifest():
    from engines import ace_music
    from engines.ace_music import worker

    assert dict(worker.INT4_WEIGHTS) == dict(ace_music.INT4_WEIGHTS)
    expected = {f"lm-int4/{name}": size for name, size in ace_music.INT4_WEIGHTS}
    assert {name: size for name, size in ace_music.WEIGHTS if name.startswith("lm-int4/")} == (
        expected if not ace_music.MLX else {}
    )


def test_memory_environment_matches_upstream_gpu_tiers():
    from engines.ace_music import worker

    gib = 2**30
    assert worker.memory_environment({"bytes": int(7.95 * gib), "hip": True}) == {
        "ACEMUSIC_LOW_VRAM": "1", "ACEMUSIC_AUDIO_VRAM_GIB": "4",
    }
    assert worker.memory_environment({"bytes": 16 * gib, "hip": True}) == {}
    assert worker.memory_environment({"bytes": int(8.0 * gib), "hip": False}) == {
        "ACEMUSIC_LOW_VRAM": "1", "ACEMUSIC_AUDIO_VRAM_GIB": "3.5",
    }
    assert worker.memory_environment({"bytes": 24 * gib, "hip": False}) == {}
    assert worker.memory_environment(None) == {}


def test_worker_low_vram_env_keeps_user_override(monkeypatch, tmp_path):
    import json
    import os
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: {"bytes": 8539602944, "hip": True})
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "pytorch"])
    monkeypatch.setenv("ACEMUSIC_LOW_VRAM", "0")
    monkeypatch.setenv("ACEMUSIC_AUDIO_VRAM_GIB", "3")
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")

    def generate():
        assert os.environ["ACEMUSIC_LOW_VRAM"] == "0"
        assert os.environ["ACEMUSIC_AUDIO_VRAM_GIB"] == "3"

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()


def test_worker_mlx_does_not_probe_for_a_gpu(monkeypatch, tmp_path):
    import json
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(worker, "gpu_info", lambda: pytest.fail("MLX must not probe CUDA"))
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "mlx"])
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0, "score": False,
    }), encoding="utf-8")
    seen = {}

    def generate():
        seen["argv"] = list(sys.argv)

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    worker.main()
    argv = seen["argv"]
    assert argv[argv.index("--lm-backend") + 1] == "mlx"
    assert argv[argv.index("--bits") + 1] == "4"
    assert "--draft-text" in argv and "--draft-music" in argv


@pytest.mark.parametrize("bad_state", [False, True])
def test_worker_score_capture_is_optional(monkeypatch, tmp_path, bad_state):
    import json
    import sys
    from types import ModuleType, SimpleNamespace
    from engines.ace_music import worker

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["worker.py", "models", "mlx"])
    (tmp_path / "input.json").write_text(json.dumps({
        "prompt": "Piano", "lyrics": "", "duration": 1, "seed": 0,
        "score": True, "capture_score": True,
    }), encoding="utf-8")
    notation = "X:1\nK:C\nCDEF|"

    def generate():
        take = tmp_path / "take"
        take.mkdir()
        (take / "music.wav").write_bytes(b"finished audio")
        (take / "state.npz").write_bytes(b"state")

    def saved_metadata(_):
        if bad_state:
            raise OSError("Unreadable state")
        return {"state": {"abc": notation}}

    package = ModuleType("acemusic")
    package.__path__ = []
    monkeypatch.setitem(sys.modules, "acemusic", package)
    monkeypatch.setitem(sys.modules, "acemusic.generate", SimpleNamespace(main=generate))
    monkeypatch.setitem(sys.modules, "acemusic.session", SimpleNamespace(
        Session=SimpleNamespace(saved_metadata=saved_metadata),
    ))
    worker.main()
    assert (tmp_path / "take/music.wav").read_bytes() == b"finished audio"
    score = tmp_path / "score.abc"
    if bad_state:
        assert not score.exists()
    else:
        assert score.read_text(encoding="utf-8") == notation


@pytest.fixture
def music_history(monkeypatch, tmp_path):
    import sqlite3
    from contextlib import contextmanager
    from api.routers import generation, music

    db = tmp_path / "history.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE generation_history (id TEXT PRIMARY KEY, text TEXT, mode TEXT, "
            "audio_path TEXT, instruct TEXT, seed INTEGER, starred INTEGER, created_at REAL)"
        )

    @contextmanager
    def connection():
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(generation, "db_conn", connection)
    monkeypatch.setattr(music, "db_conn", connection)
    monkeypatch.setattr(generation, "OUTPUTS_DIR", str(tmp_path))
    return connection


@pytest.mark.asyncio
@pytest.mark.parametrize("disappear_during_render", [False, True])
async def test_unreadable_extension_source_returns_fixed_422(monkeypatch, tmp_path, disappear_during_render, music_history):
    from unittest.mock import AsyncMock

    import numpy as np
    import soundfile as sf
    import torch
    from fastapi import HTTPException
    from api.routers import music
    from engines import ace_music
    from services import model_acceptance, watermark

    source = tmp_path / "source.wav"
    if disappear_during_render:
        sf.write(source, np.zeros((48000, 2), dtype=np.float32), 48000)

    def render(**_):
        source.unlink()
        return torch.zeros((2, 4800))

    async def mark(audio, _rate, **_):
        return audio

    monkeypatch.setattr(model_acceptance, "ensure_accepted", lambda _: None)
    monkeypatch.setattr(ace_music, "installed", lambda: True)
    monkeypatch.setattr(music, "export_source", lambda _: (source, {}))
    monkeypatch.setattr(ace_music, "render", render)
    monkeypatch.setattr(watermark, "mark_synthetic_async", mark)
    request = AsyncMock()
    request.is_disconnected.return_value = False
    with pytest.raises(HTTPException) as caught:
        await music.generate(music.Song(
            prompt="Jazz", operation="extend", source_track="track", duration=1,
        ), request)
    assert caught.value.status_code == 422
    assert caught.value.detail == "Source track is no longer available or invalid."


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_extension_reserves_source_until_read_and_releases_on_exit(monkeypatch, tmp_path, fails, music_history):
    import asyncio
    from unittest.mock import AsyncMock
    from weakref import ref

    import numpy as np
    import soundfile as sf
    import torch
    from fastapi import HTTPException
    from api.routers import generation, music
    from engines import ace_music
    from services import model_acceptance, watermark

    def insert(track_id, created_at):
        path = tmp_path / f"{track_id}.wav"
        sf.write(path, np.zeros((48000, 2), dtype=np.float32), 48000)
        with music_history() as conn:
            conn.execute(
                "INSERT INTO generation_history VALUES (?, 'Jazz', 'music', ?, '{}', 1, 0, ?)",
                (track_id, path.name, created_at),
            )
        return path

    source = insert("source", 1)
    newest = insert("newest", 2)
    monkeypatch.setattr(generation, "_history_cap", lambda: 1)
    monkeypatch.setattr(model_acceptance, "ensure_accepted", lambda _: None)
    monkeypatch.setattr(ace_music, "installed", lambda: True)

    lookup = music.export_source

    def export_source(track_id):
        # Retention can race even the initial source lookup.
        generation._prune_history_over_cap()
        assert source.exists() and newest.exists()
        return lookup(track_id)

    rendered_tensor = None

    def render(**_):
        nonlocal rendered_tensor
        rival = insert("concurrent", 3)
        generation._prune_history_over_cap()
        assert source.exists() and rival.exists() and not newest.exists()
        if fails:
            raise RuntimeError("Worker failed")
        samples = torch.zeros((2, 4800))
        rendered_tensor = ref(samples)
        return samples

    async def mark(audio, _rate, **_):
        return audio

    # The event loop may resume while an executor still owns its completed
    # work item. Reproduce that ordering even on a fast worker.
    completed = []
    to_thread = music.asyncio.to_thread

    async def retain_work_item(fn, *args, **kwargs):
        result = await to_thread(fn, *args, **kwargs)
        completed.append((fn, args, result))
        return result

    monkeypatch.setattr(music.asyncio, "to_thread", retain_work_item)
    read_source = ace_music.read_source
    source_tensor = None

    def read(path, duration):
        nonlocal source_tensor
        rival = insert("read_rival", 4)
        generation._prune_history_over_cap()
        assert source.exists() and rival.exists() and not (tmp_path / "concurrent.wav").exists()
        samples = read_source(path, duration)
        source_tensor = ref(samples)
        return samples

    async def finalize(audio, rate, **_):
        assert audio.shape[-1] > 48000
        # The worker thread drops its own reference just after handing over the
        # result, so the event loop can get here a moment earlier.
        assert source_tensor is not None and rendered_tensor is not None
        for _ in range(200):
            if source_tensor() is None and rendered_tensor() is None:
                break
            await asyncio.sleep(0.01)
        assert source_tensor() is None and rendered_tensor() is None
        # The source is no longer needed once the new waveform is assembled.
        insert("result", 5)
        generation._prune_history_over_cap(keep_id="result")
        assert not source.exists()
        return audio, dict(id="result", filename="result.wav", duration=1.05)

    monkeypatch.setattr(music, "export_source", export_source)
    monkeypatch.setattr(ace_music, "render", render)
    monkeypatch.setattr(ace_music, "read_source", read)
    monkeypatch.setattr(watermark, "mark_synthetic_async", mark)
    monkeypatch.setattr(generation, "_finalize_generation", finalize)
    request = AsyncMock()
    request.is_disconnected.return_value = False
    song = music.Song(prompt="Jazz", operation="extend", source_track="source", duration=1)
    if fails:
        with pytest.raises(HTTPException) as caught:
            await music.generate(song, request)
        assert caught.value.status_code == 500
        assert source.exists()
        insert("later", 5)
        generation._prune_history_over_cap()
        assert not source.exists()
    else:
        assert (await music.generate(song, request))["id"] == "result"



def test_read_source_shares_decoded_samples_without_copying(monkeypatch, tmp_path):
    import numpy as np
    import soundfile as sf
    from engines import ace_music

    path = tmp_path / "stereo.wav"
    sf.write(path, np.tile([0.25, -0.5], (4800, 1)), ace_music.RATE)
    decoded = []
    original_read = sf.SoundFile.read

    def capture(self, *args, **kwargs):
        samples = original_read(self, *args, **kwargs)
        decoded.append(samples)
        return samples

    monkeypatch.setattr(sf.SoundFile, "read", capture)
    source = ace_music.read_source(path, 1)
    assert source.shape == (2, 4800)
    np.testing.assert_array_equal(source.numpy(), decoded[0].T)
    assert source.data_ptr() == decoded[0].ctypes.data


def test_the_engine_cannot_be_deleted_while_it_makes_a_song(monkeypatch):
    from engines import ace_music
    from services import engine_removal
    from services.subprocess_backend import exclusive_engine

    def working(**options):
        with exclusive_engine(ace_music.ENGINE) as free:
            assert free is False, "a delete must wait for the song"
        return "song"

    monkeypatch.setattr(ace_music, "_render", working)
    assert ace_music.render(prompt="x") == "song"
    with exclusive_engine(ace_music.ENGINE) as free:
        assert free is True
        with pytest.raises(RuntimeError, match="being deleted"):
            ace_music.render(prompt="x")
    assert not engine_removal.in_use(ace_music.ENGINE)
