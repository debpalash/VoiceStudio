"""An engine that downloads its model on first use, where Hugging Face is blocked.

The engine runs in its own process and only knows Hugging Face. The app gets the
listed files from ModelScope into the shared cache and starts the engine again.
"""
from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path

import pytest

BODY = b"weights" * 20
DIGEST = hashlib.sha256(BODY).hexdigest()
REPO, REVISION = "org/model", "a" * 40

# Speaks once its model file is in the Hugging Face cache.
ENGINE = '''
import base64, json, os, struct, sys
def send(o):
    b = json.dumps(o).encode(); sys.stdout.buffer.write(struct.pack("!I", len(b)) + b); sys.stdout.buffer.flush()
send({"op": "ready"})
while True:
    head = sys.stdin.buffer.read(4)
    if len(head) < 4: break
    m = json.loads(sys.stdin.buffer.read(struct.unpack("!I", head)[0]))
    if m["op"] == "shutdown": break
    if m["text"] == "bad request":
        send({"op": "error", "stage": "synthesize", "message": "text is not supported"}); continue
    if not os.path.isfile(MODEL):
        send({"op": "error", "stage": "load", "message": "LocalEntryNotFoundError: we cannot find the requested files"}); continue
    send({"op": "audio", "audio_pcm_b64": base64.b64encode(bytes(20)).decode(), "sample_rate": 24000, "n_samples": 10})
'''


@pytest.fixture
def world(tmp_path, monkeypatch):
    from huggingface_hub import constants

    ms = importlib.import_module("services.modelscope_source")
    race = importlib.import_module("services.endpoint_race")
    downloads = importlib.import_module("services.segmented_download")
    base = importlib.import_module("services.subprocess_backend").SubprocessBackend
    hub = tmp_path / "hub"
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(hub))
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    model = hub / "models--org--model" / "snapshots" / REVISION / "model.bin"
    script = tmp_path / "main.py"
    script.write_text(ENGINE.replace("MODEL)", f"{str(model)!r})"), encoding="utf-8")
    monkeypatch.setattr(race, "mode", lambda: "auto")
    monkeypatch.setattr(race, "reselect_after_failure", lambda *_a: False)
    monkeypatch.setattr(ms, "hub_blocked", lambda: True)
    monkeypatch.setattr(ms, "_DISK_RESERVE", 0)  # whatever this machine has left
    monkeypatch.setattr(ms, "files_for", lambda repo, revision, *_a: (
        [ms.ModelFile("model.bin", len(BODY), DIGEST, DIGEST)] if (repo, revision) == (REPO, REVISION) else []))
    asked = []

    async def fetch(url, dest, *, on_bytes, cancel_check, **_kwargs):
        asked.append(url)
        assert REPO in ms.writing, "the Model Catalogue must see this download"
        engine.during()
        if cancel_check():
            raise downloads.DownloadCancelled()
        Path(dest).write_bytes(BODY)
        on_bytes(len(BODY))

    monkeypatch.setattr(downloads, "segmented_download", fetch)

    class Engine(base):
        id = "_first_use"
        display_name = "First use (test)"
        sample_rate = 24000
        supported_languages = ["en"]
        models = [(REPO, REVISION)]
        venv_python = classmethod(lambda cls: Path(sys.executable))
        sidecar_script = classmethod(lambda cls: script)
        is_available = classmethod(lambda cls: (True, "ready"))

        def first_use_models(self):
            return self.models

    engine = Engine()
    engine.during = lambda: None
    engine.asked, engine.ms, engine.race, engine.model = asked, ms, race, model
    yield engine
    engine.shutdown()


def test_the_engine_speaks_with_files_from_modelscope(world):
    assert world.generate("hello").shape == (1, 10)
    assert world.model.read_bytes() == BODY
    world.generate("again")
    assert world.asked == [f"https://modelscope.cn/models/{REPO}/resolve/master/model.bin"]


@pytest.mark.parametrize("why", ["hub answers", "chosen server", "not listed"])
def test_otherwise_the_engines_own_error_is_reported(world, monkeypatch, why):
    if why == "hub answers":
        monkeypatch.setattr(world.ms, "hub_blocked", lambda: False)
    elif why == "chosen server":
        monkeypatch.setattr(world.race, "mode", lambda: "manual")
    else:
        world.models = [(REPO, REVISION), ("org/other", REVISION)]
    with pytest.raises(RuntimeError, match="requested files"):
        world.generate("hello")
    assert world.asked == []


def test_cancelled_speech_stops_the_download(world):
    from services.inference_cancellation import InferenceCancellation, InferenceCancelled

    scope = InferenceCancellation()
    world.during = scope.cancel
    with scope.activate(), pytest.raises(InferenceCancelled):
        world.generate("hello")
    assert not world.model.exists() and REPO not in world.ms.writing


def test_cancel_in_the_model_catalogue_stops_it_too(world):
    download = importlib.import_module("api.routers.setup.download")
    world.during = lambda: download._cancelled.add(REPO)
    with pytest.raises(RuntimeError, match="requested files"):
        world.generate("hello")
    assert not world.model.exists() and REPO not in download._cancelled


def test_an_old_cancel_does_not_stop_a_new_download(world):
    world.ms.cancel_requested.add(REPO)
    assert world.generate("hello").shape == (1, 10)


def test_a_cancel_at_the_moment_it_is_listed_counts(world, monkeypatch):
    class Listed(set):
        def add(self, repo):
            super().add(repo)
            world.ms.cancel_requested.add(repo)

    monkeypatch.setattr(world.ms, "writing", Listed())
    with pytest.raises(Exception) as stopped:
        world.ms.fill_missing([(REPO, REVISION)], lambda: None)
    assert type(stopped.value).__name__ == "DownloadCancelled"
    assert not world.model.exists()


def test_a_cancel_after_the_last_byte_publishes_nothing(world):
    asked = []
    with pytest.raises(Exception) as stopped:
        world.ms.fill_missing([(REPO, REVISION)], lambda: None, lambda: asked.append(1) or len(asked) > 3)
    assert type(stopped.value).__name__ == "DownloadCancelled"
    assert world.asked and not world.model.exists()


def test_checking_a_file_counts_as_progress(world):
    """Between chunks the downloader only asks whether to stop."""
    beats = []
    world.ms.fill_missing([(REPO, REVISION)], lambda: beats.append(1))
    assert len(beats) > 2  # more than the one chunk that arrived


def test_the_choice_of_server_is_read_again_after_waiting(world, monkeypatch):
    world.ms.writing.add(REPO)

    def the_install_fails(_seconds):
        monkeypatch.setattr(world.race, "mode", lambda: "manual")
        world.ms.writing.discard(REPO)

    monkeypatch.setattr(world.ms.time, "sleep", the_install_fails)
    assert not world.ms.fill_missing([(REPO, REVISION)], lambda: None)
    assert world.asked == []


def test_the_default_revision_is_named_before_the_files_appear(world, monkeypatch):
    cache = importlib.import_module("services.hf_cache_repair")

    def interrupted(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(cache, "create_cache_pointer", interrupted)
    with pytest.raises(KeyboardInterrupt):
        world.ms.fill_missing([(REPO, REVISION)], lambda: None)
    assert (world.model.parents[2] / "refs" / "main").read_text(encoding="ascii") == REVISION


def test_it_waits_for_a_catalogue_install_of_the_same_model(world, monkeypatch):
    world.ms.writing.add(REPO)

    def the_install_ends(_seconds):
        world.model.parent.mkdir(parents=True)
        world.model.write_bytes(BODY)
        world.ms.writing.discard(REPO)

    monkeypatch.setattr(world.ms.time, "sleep", the_install_ends)
    assert world.ms.fill_missing([(REPO, REVISION)], lambda: None)
    assert world.asked == [] and not world.ms.writing


def test_the_catalogue_and_engines_share_one_list_of_writers(world):
    download = importlib.import_module("api.routers.setup.download")
    assert download._active_installs is world.ms.writing
    assert download._active_installs_lock is world.ms.writing_lock


def test_a_failure_is_logged_without_the_home_folder(world, monkeypatch, caplog):
    home = str(Path.home() / "secret-folder")

    def denied(*_args):
        raise PermissionError(13, "Permission denied", home)

    monkeypatch.setattr(world.ms, "fill_missing", denied)
    with caplog.at_level("WARNING"), pytest.raises(RuntimeError, match="requested files"):
        world.generate("hello")
    assert "ModelScope could not deliver" in caplog.text and str(Path.home()) not in caplog.text


def test_a_full_disk_is_named(world, monkeypatch):
    monkeypatch.setattr(world.ms, "_DISK_RESERVE", 1 << 60)
    with pytest.raises(OSError, match="No space left"):
        world.generate("hello")
    assert world.asked == []


def test_another_kind_of_error_downloads_nothing(world):
    with pytest.raises(RuntimeError, match="not supported"):
        world.generate("bad request")
    assert world.asked == []


def _engines():
    from engines.moss_tts_v15 import MossTTSV15Backend
    from engines.supertonic3.backend import Supertonic3Backend
    from engines.voxcpm2_subprocess import VoxCPM2SubprocessBackend

    return MossTTSV15Backend, Supertonic3Backend, VoxCPM2SubprocessBackend


def test_the_named_models_are_what_the_engines_download_and_are_listed():
    ms = importlib.import_module("services.modelscope_source")
    named = {cls.id: cls.first_use_models(None) for cls in _engines()}
    main = Path(importlib.import_module("engines.moss_tts_v15").__file__).with_name("main.py").read_text("utf-8")
    assert len(named["moss-tts-v15"]) == 2
    for repo, revision in named["moss-tts-v15"]:
        assert f'"{repo}"' in main and f'"{revision}"' in main
    for models in named.values():
        assert models and all(ms.files_for(repo, revision) for repo, revision in models)


def test_a_model_the_user_chose_is_never_replaced(monkeypatch):
    monkeypatch.setenv("SUPERTONIC3_REVISION", "b" * 40)
    monkeypatch.setenv("OMNIVOICE_MOSS_TTS_V15_MODEL", "me/mine")
    monkeypatch.setenv("OMNIVOICE_VOXCPM_MODEL", "me/mine")
    moss, supertonic, voxcpm = _engines()
    assert supertonic.first_use_models(None) == []
    assert moss.first_use_models(None) == [] == voxcpm.first_use_models(None)
