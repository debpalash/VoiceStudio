"""Fallbacks, capabilities and broker lifetime added when #4725 was finished."""
from __future__ import annotations

import sys
import threading

import pytest

from services import omnivoice_runner as runner
from services.mlx_batch_broker import MLXBatchBroker


@pytest.fixture
def chosen(monkeypatch):
    """Runner set to MLX on a host that can run it, weights present."""
    monkeypatch.setenv("OMNIVOICE_RUNNER", "mlx")
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)
    runner.reset_load_failure()
    yield
    runner.reset_load_failure()


def test_missing_weights_fall_back_to_pytorch_and_log_why(chosen, monkeypatch, caplog):
    assert runner.effective_engine_id("omnivoice") == runner.MLX_ENGINE_ID
    monkeypatch.setattr(runner, "_weights_installed", lambda: False)
    assert runner.effective_engine_id("omnivoice") == "omnivoice"
    assert "not_installed" in caplog.text
    # An explicit MLX request is not redirected.
    assert runner.effective_engine_id(runner.MLX_ENGINE_ID) == runner.MLX_ENGINE_ID


def test_failed_load_falls_back_until_mlx_is_chosen_again(chosen):
    runner.mark_load_failed("RuntimeError")
    assert runner.mlx_blocker() == "load_failed"
    assert runner.effective_engine_id("omnivoice") == "omnivoice"
    runner.reset_load_failure()
    assert runner.effective_engine_id("omnivoice") == runner.MLX_ENGINE_ID


def test_status_reason_is_a_code_not_exception_text(monkeypatch):
    monkeypatch.setattr(runner, "mlx_available",
                        lambda: (False, "dlopen(/Users/someone/lib.so) failed"))
    assert runner.mlx_blocker() == "unavailable"


def test_pytorch_runner_probes_nothing(monkeypatch):
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.setattr("core.prefs.resolve", lambda *a, **k: "pytorch")
    monkeypatch.setattr(runner, "mlx_blocker", lambda: pytest.fail("probed"))
    assert runner.effective_engine_id("omnivoice") == "omnivoice"


def test_mlx_twin_takes_the_same_inline_markup():
    from services.expression import native_reaction_tags_by_engine
    from services.pronunciation import phoneme_formats_for_engine
    from services.tts_backend import get_backend_class

    cls = get_backend_class(runner.MLX_ENGINE_ID)
    native = get_backend_class("omnivoice-gguf")
    assert cls.phoneme_formats == native.phoneme_formats == ("cmu",)
    assert cls.inline_tags == native.inline_tags
    assert phoneme_formats_for_engine(runner.MLX_ENGINE_ID) == ("cmu",)
    assert runner.MLX_ENGINE_ID in native_reaction_tags_by_engine()


def test_not_listed_or_imported_where_mlx_cannot_exist(monkeypatch):
    from services import tts_backend

    monkeypatch.setattr("core.device_caps.mlx_supported", lambda: (False, "not Apple"))
    for name in ("mlx", "mlx.core", "mlx_audio"):
        monkeypatch.setitem(sys.modules, name, None)  # any import raises
    ids = {row["id"] for row in tts_backend.list_backends()}
    assert runner.MLX_ENGINE_ID not in ids and "omnivoice" in ids
    assert runner.mlx_blocker() == "unavailable"



def test_unload_ends_the_worker_thread():
    pytest.importorskip("mlx_audio")
    from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend

    be = OmniVoiceMLXBackend()
    be._get_broker().call(lambda: None).result(5)
    thread = be._broker._thread
    be.unload()
    thread.join(5)
    assert not thread.is_alive() and be._broker is None
    # A kept instance starts a fresh worker on next use.
    be._get_broker().call(lambda: None).result(5)
    be.shutdown_broker()


def test_busy_broker_is_not_shut_down_by_unload():
    started, gate = threading.Event(), threading.Event()

    def run(items):
        started.set()
        gate.wait(5)
        return items

    broker = MLXBatchBroker(run, max_batch=1)
    first, second = broker.submit("a"), broker.submit("b")
    assert started.wait(5)
    assert broker.shutdown_if_idle() is False
    gate.set()
    assert (first.result(5), second.result(5)) == ("a", "b")
    broker.shutdown()


@pytest.mark.parametrize("where", ["model", "hold"])
def test_base_exception_fails_the_batch_and_keeps_the_worker(where):
    class Boom(BaseException):
        pass

    state = {"armed": True}

    def explode(at):
        if state["armed"] and at == where:
            state["armed"] = False
            raise Boom()

    class Hold:
        def __enter__(self):
            explode("hold")

        def __exit__(self, *exc):
            return False

    def run(items):
        explode("model")
        return items

    broker = MLXBatchBroker(run, max_batch=1, hold=Hold)
    with pytest.raises(RuntimeError, match="aborted"):
        broker.submit("a").result(5)
    assert broker.submit("b").result(5) == "b"
    broker.shutdown()


def test_one_caller_past_a_full_broker_has_a_waiter_thread(monkeypatch):
    from services import mlx_batch_broker as mod

    monkeypatch.setattr(mod, "_WAITER_POOL", None)
    monkeypatch.setenv(mod.QUEUE_ENV, "4")
    monkeypatch.setenv("OMNIVOICE_MLX_MAX_BATCH", "16")
    pool = mod.waiter_pool()
    try:
        assert pool._max_workers > 4 + 16
    finally:
        pool.shutdown(wait=False)


def test_choosing_mlx_releases_an_idle_pytorch_model(chosen, monkeypatch):
    import asyncio

    from api.routers import engines
    from services import engine_memory

    released = []

    async def release():
        released.append(True)
        return True

    monkeypatch.delenv("OMNIVOICE_SINGLE_ENGINE_RESIDENT", raising=False)
    monkeypatch.setattr(engine_memory, "release_omnivoice_core", release)
    monkeypatch.setattr("core.prefs.set_", lambda *a, **k: None)
    asyncio.run(engines.set_omnivoice_runner(engines.OmniVoiceRunnerBody(runner="mlx")))
    assert released
