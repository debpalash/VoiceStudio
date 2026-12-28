"""The main voice loads as soon as its download has finished, on every system."""
import asyncio
import inspect
import textwrap
from pathlib import Path

import pytest

from engines.omnivoice_subprocess import OmniVoiceMPSSubprocessBackend
from services import gpu_gateway, model_manager, tts_backend

MAIN = "k2-fsa/OmniVoice"

# The real child loop, with only the model itself replaced.
CHILD = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("child_main", {main!r})
child = importlib.util.module_from_spec(spec)
spec.loader.exec_module(child)
def load(stdout):
    with open({marker!r}, "a") as f:
        f.write("loaded\\n")
    child._send(stdout, {{"op": "progress", "stage": "loading_model", "percent": 50}})
    if {fail!r}:
        raise RuntimeError("weights unreadable")
child._load_model = load
child._measure_vram_mb = lambda: 0
sys.exit(child.main())
"""


def _child(tmp_path, monkeypatch, fail=False):
    marker = tmp_path / "loads.txt"
    script = tmp_path / "child.py"
    script.write_text(
        textwrap.dedent(CHILD).format(
            main=str(OmniVoiceMPSSubprocessBackend.sidecar_script()), marker=str(marker), fail=fail
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        OmniVoiceMPSSubprocessBackend, "sidecar_script", classmethod(lambda cls: Path(script))
    )
    monkeypatch.setattr(OmniVoiceMPSSubprocessBackend, "_validate_generate_authorization", lambda self: None)
    monkeypatch.setattr(OmniVoiceMPSSubprocessBackend, "_free_idle_gpu_models", lambda self: None)
    return marker


def test_the_voice_process_loads_its_model_without_speaking(tmp_path, monkeypatch):
    marker = _child(tmp_path, monkeypatch)
    backend = OmniVoiceMPSSubprocessBackend()
    try:
        backend.warm()
        assert marker.read_text(encoding="utf-8") == "loaded\n"
        assert backend.health_check() == (True, "pong")
    finally:
        backend.shutdown()


def test_a_failed_load_leaves_the_voice_process_usable(tmp_path, monkeypatch):
    _child(tmp_path, monkeypatch, fail=True)
    backend = OmniVoiceMPSSubprocessBackend()
    try:
        with pytest.raises(RuntimeError, match="weights unreadable"):
            backend.warm()
        assert backend.health_check() == (True, "pong")
    finally:
        backend.shutdown()


@pytest.fixture
def mac(monkeypatch):
    from core.device_caps import HostCaps

    warmed = []

    class Voice:
        def warm(self):
            assert tts_backend._ENGINE_IN_USE.get(Voice) == 1  # safe from an engine switch
            warmed.append("mac")

    async def prewarm(*, backend, engine, **_):
        backend.ensure_ready()

    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family="mps", available_families=("mps", "cpu")),
    )
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    monkeypatch.setattr("services.omnivoice_runner.effective_engine_id", lambda engine: engine)
    monkeypatch.setattr(model_manager, "model", None)
    monkeypatch.setattr(model_manager, "resolve_omnivoice_checkpoint", lambda: MAIN)
    monkeypatch.setattr(model_manager, "_ensure_omnivoice_licence", lambda: None)
    monkeypatch.setattr(model_manager, "_checkpoint_in_local_cache", lambda checkpoint: True)
    monkeypatch.setattr(tts_backend, "get_engine_instance", lambda cls: Voice())
    monkeypatch.setattr(gpu_gateway, "prewarm", prewarm)

    async def in_process():
        warmed.append("in the app's own process")

    monkeypatch.setattr(model_manager, "_load_model_with_timeout", in_process)
    return warmed


def test_a_mac_warms_after_the_download_but_not_at_startup(mac):
    asyncio.run(model_manager.preload_model())
    asyncio.run(model_manager.warm_installed_voice("Systran/faster-whisper-tiny"))
    assert mac == []
    asyncio.run(model_manager.warm_installed_voice(MAIN))
    assert mac == ["mac"]


def test_another_selected_engine_or_a_failure_warms_nothing(mac, monkeypatch):
    async def broken(**_):
        raise RuntimeError("out of memory")

    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "kittentts")
    asyncio.run(model_manager.warm_installed_voice(MAIN))
    assert mac == []
    monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "omnivoice")
    monkeypatch.setattr(gpu_gateway, "prewarm", broken)
    asyncio.run(model_manager.warm_installed_voice(MAIN))
    assert mac == []  # never falls back to a load inside the app process


def test_other_systems_use_the_startup_loader(mac, monkeypatch):
    from core.device_caps import HostCaps

    async def load():
        return object()

    monkeypatch.setattr(
        "core.device_caps.detect_host_caps",
        lambda: HostCaps(family="cpu", available_families=("cpu",)),
    )
    monkeypatch.setattr(model_manager, "_load_model_with_timeout", load)
    asyncio.run(model_manager.warm_installed_voice(MAIN))
    assert model_manager.model is not None and mac == []


def test_a_finished_download_starts_it_and_a_closing_app_does_not_fail(monkeypatch):
    from api.routers.setup import download

    asked = []

    async def warm(repo_id):
        asked.append(repo_id)

    monkeypatch.setattr(model_manager, "warm_installed_voice", warm)

    async def run():
        loop = asyncio.get_running_loop()
        await asyncio.to_thread(download._warm_in_background, MAIN, loop)
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert asked == [MAIN] and not download._warm_ups
    closed = asyncio.new_event_loop()
    closed.close()
    download._warm_in_background(MAIN, closed)
    assert "_warm_in_background(req.repo_id, loop)" in inspect.getsource(download.install_model)


def test_quitting_cancels_a_running_warm_up(monkeypatch):
    import main
    from api.routers.setup import download

    async def run():
        started = asyncio.Event()

        async def warm(repo_id):
            started.set()
            await asyncio.sleep(60)

        monkeypatch.setattr(model_manager, "warm_installed_voice", warm)
        download._warm_in_background(MAIN, asyncio.get_running_loop())
        await asyncio.wait_for(started.wait(), 5)
        (task,) = download._warm_ups
        await main._cancel_and_await_tasks(*download._warm_ups)
        assert task.cancelled()
        await asyncio.sleep(0)
        assert not download._warm_ups

    asyncio.run(run())
    source = inspect.getsource(main)
    assert source.index("*warm_ups,") < source.index('getattr(app.state, "preload_task", None),')


@pytest.fixture
def one_mac_voice(monkeypatch):
    monkeypatch.setattr(tts_backend, "_ENGINE_INSTANCES", {})
    monkeypatch.setattr(tts_backend, "_ENGINE_LAST_USED", {})
    monkeypatch.setattr(tts_backend, "_active_instance", None)
    monkeypatch.setattr(tts_backend, "_active_instance_id", None)
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(tts_backend, "get_backend_class", lambda bid: OmniVoiceMPSSubprocessBackend)
    monkeypatch.setattr("services.omnivoice_runner.effective_engine_id", lambda engine: engine)
    monkeypatch.setattr(tts_backend, "_ENGINE_IN_USE", {})
    monkeypatch.setattr(tts_backend, "_RETIRED_ENGINES", {})


def test_streaming_and_generate_share_one_voice_process(one_mac_voice, monkeypatch):
    warmed = tts_backend.get_engine_instance(OmniVoiceMPSSubprocessBackend)
    assert tts_backend.get_active_tts_backend() is warmed
    # Dropped by the idle sweep or an eviction: both paths move on together.
    tts_backend._ENGINE_INSTANCES.clear()
    unloaded = []
    monkeypatch.setattr(OmniVoiceMPSSubprocessBackend, "unload", lambda self: unloaded.append(self))
    fresh = tts_backend.get_active_tts_backend()
    assert fresh is not warmed
    assert tts_backend.get_engine_instance(OmniVoiceMPSSubprocessBackend) is fresh
    assert not unloaded


def _refuse():
    raise RuntimeError("the licence is not accepted")


@pytest.mark.parametrize("change", ["closing", "other engine", "deleted", "licence withdrawn"])
def test_what_changes_while_the_load_waits_its_turn_stops_it(mac, monkeypatch, change):
    async def queued(*, backend, engine, **_):
        if change == "closing":
            monkeypatch.setattr(model_manager, "is_shutting_down", lambda: True)
        elif change == "other engine":
            monkeypatch.setenv("OMNIVOICE_TTS_BACKEND", "kittentts")
        elif change == "deleted":
            monkeypatch.setattr(model_manager, "_checkpoint_in_local_cache", lambda checkpoint: False)
        else:
            monkeypatch.setattr(model_manager, "_ensure_omnivoice_licence", _refuse)
        backend.ensure_ready()

    monkeypatch.setattr(gpu_gateway, "prewarm", queued)
    asyncio.run(model_manager.warm_installed_voice(MAIN))
    assert mac == []


def test_an_explicit_stream_follows_the_shared_voice_after_the_idle_sweep(one_mac_voice, monkeypatch):
    from api.routers.tts_stream import _resolve_stream_backend

    monkeypatch.setattr(OmniVoiceMPSSubprocessBackend, "unload", lambda self: None)
    swept = tts_backend.get_active_tts_backend()
    tts_backend._ENGINE_INSTANCES.clear()
    streamed = asyncio.run(_resolve_stream_backend("omnivoice"))
    assert streamed is not swept
    assert tts_backend.get_active_tts_backend() is streamed


def test_switching_away_and_back_during_a_request_keeps_one_voice_process(one_mac_voice):
    voice = tts_backend.get_engine_instance(OmniVoiceMPSSubprocessBackend)
    with tts_backend.engine_in_use(voice):
        assert not tts_backend._retire_engine(voice)  # still speaking: parked
        assert tts_backend.get_active_tts_backend() is voice
        assert tts_backend.get_engine_instance(OmniVoiceMPSSubprocessBackend) is voice
    assert tts_backend.get_engine_instance(OmniVoiceMPSSubprocessBackend) is voice
