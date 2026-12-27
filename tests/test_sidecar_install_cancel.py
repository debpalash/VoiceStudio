"""Cancelling a voice engine install: it stops soon, harms nothing, resumes."""
import sys
import threading
import time
from dataclasses import replace

import pytest

from services import sidecar_install as si


@pytest.fixture
def engine(monkeypatch, tmp_path):
    spec = replace(si.SPECS["moss-tts-v15"], weights_repo_id=None)
    monkeypatch.setitem(si.SPECS, spec.engine_id, spec)
    monkeypatch.setattr(si, "host_support", lambda _spec: (True, ""))
    monkeypatch.setattr(si, "_healthy", lambda *_a, **_k: False)
    monkeypatch.setattr(si, "_user_managed_dir", lambda _spec: None)
    monkeypatch.setattr(si, "managed_root", lambda _spec: tmp_path / "engine")
    monkeypatch.delenv(spec.env_var, raising=False)
    monkeypatch.setattr(si, "_CANCEL_POLL_S", 0.05)
    persisted = []
    monkeypatch.setattr(si, "_persist", lambda _spec: persisted.append(True))
    for step in ("preflight", "fetch_source", "create_venv", "install_deps", "verify"):
        monkeypatch.setattr(si, f"_step_{step}", lambda *_a: None)
    si._jobs.pop(spec.engine_id, None)
    yield spec.engine_id, persisted
    si._jobs.pop(spec.engine_id, None)


def _wait_for(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def _ended(engine_id):
    _wait_for(lambda: si._jobs[engine_id]["state"] != "running")
    return si._serialize_job(si._jobs[engine_id])


def test_cancel_stops_the_running_program_and_a_new_install_can_start(engine, monkeypatch):
    engine_id, persisted = engine
    procs = []
    real = si.spawn_owned

    def spawn(*args, **kwargs):
        procs.append(real(*args, **kwargs))
        return procs[-1]

    monkeypatch.setattr(si, "spawn_owned", spawn)
    after = []

    def deps(_spec, job):
        si._run_logged(job, [sys.executable, "-c", "import time; time.sleep(60)"], timeout=60)
        after.append("the step went on")

    monkeypatch.setattr(si, "_step_install_deps", deps)
    si.start_install(engine_id)
    _wait_for(lambda: procs)

    started = time.monotonic()
    assert si.cancel_install(engine_id)["status"] == "cancelling"
    job = _ended(engine_id)

    assert time.monotonic() - started < 15
    assert procs[0].poll() is not None
    assert (job["state"], job["cancelling"], job["error"]) == ("cancelled", False, None)
    assert {s["id"]: s["state"] for s in job["steps"]}["install_deps"] == "pending"
    assert not after and not persisted

    monkeypatch.setattr(si, "_step_install_deps", lambda *_a: None)
    assert si.start_install(engine_id)["status"] == "started"
    assert _ended(engine_id)["state"] == "succeeded"
    assert persisted


def test_no_second_install_starts_while_the_first_is_stopping(engine, monkeypatch):
    engine_id, _ = engine
    inside, release = threading.Event(), threading.Event()

    def deps(*_a):
        inside.set()
        release.wait(20)

    monkeypatch.setattr(si, "_step_install_deps", deps)
    si.start_install(engine_id)
    assert inside.wait(20)
    si.cancel_install(engine_id)
    status = si._serialize_job(si._jobs[engine_id])
    assert (status["state"], status["cancelling"]) == ("running", True)
    assert si.start_install(engine_id)["status"] == "already_running"
    release.set()
    assert _ended(engine_id)["state"] == "cancelled"


def test_an_error_the_cancel_caused_is_not_reported_as_a_failure(engine, monkeypatch):
    engine_id, _ = engine
    from core import diagnostic_reports

    reports = []
    monkeypatch.setattr(diagnostic_reports, "capture_failure", lambda *a, **k: reports.append(a))

    def deps(_spec, _job):
        si.cancel_install(engine_id)
        raise si._StepError("connection closed", "try again")

    monkeypatch.setattr(si, "_step_install_deps", deps)
    si.start_install(engine_id)
    assert _ended(engine_id)["state"] == "cancelled"
    assert not reports


def test_a_cancel_is_refused_once_the_finished_install_is_being_saved(engine, monkeypatch):
    engine_id, persisted = engine
    answers = []

    def persist(_spec):
        answers.append(si.cancel_install(engine_id)["status"])
        persisted.append(True)

    monkeypatch.setattr(si, "_persist", persist)
    si.start_install(engine_id)
    job = _ended(engine_id)
    assert answers == ["not_running"]
    assert (job["state"], job["cancelling"]) == ("succeeded", False)


@pytest.mark.parametrize("weights", [None, "org/weights"])
def test_a_complete_install_is_saved_even_if_the_cancel_came_last(engine, monkeypatch, weights):
    """Otherwise the engine reads as installed but is never selected."""
    engine_id, persisted = engine
    monkeypatch.setitem(si.SPECS, engine_id, replace(si.SPECS[engine_id], weights_repo_id=weights))
    monkeypatch.setattr(si, "_weights_present", lambda *_a, **_k: True)
    monkeypatch.setattr(si, "_step_verify", lambda *_a: si.cancel_install(engine_id))
    si.start_install(engine_id)
    job = _ended(engine_id)
    assert (job["state"], job["cancelling"]) == ("succeeded", False)
    assert persisted


def test_a_save_that_fails_after_a_late_cancel_is_reported(engine, monkeypatch):
    engine_id, _persisted = engine
    monkeypatch.setattr(si, "_step_verify", lambda *_a: si.cancel_install(engine_id))
    monkeypatch.setattr(si, "_persist", lambda _spec: (_ for _ in ()).throw(OSError("read-only settings")))
    si.start_install(engine_id)
    job = _ended(engine_id)
    assert job["state"] == "failed" and "read-only settings" in job["error"]


def test_a_cancel_during_the_import_check_leaves_no_finished_marker(monkeypatch, tmp_path):
    spec, job = si.get_spec("moss-tts-v15"), si._new_job("moss-tts-v15")
    monkeypatch.setattr(si, "managed_checkout", lambda _s: tmp_path)
    monkeypatch.setattr(si, "_probe_venv_import", lambda *_a: job["_cancel"].set())
    with pytest.raises(si._InstallCancelled):
        REAL_VERIFY(spec, job)
    assert not (tmp_path / si._INSTALL_COMPLETE_MARKER).exists()


def test_cancel_stops_copying_a_working_engine_for_its_repair(tmp_path):
    from services.sidecar_generations import copy_preserved_checkout

    source = tmp_path / "engine"
    source.mkdir()
    for n in range(5):
        (source / f"{n}.bin").write_bytes(b"x")
    job, seen = si._new_job("x"), []

    def before_each():
        seen.append(1)
        if len(seen) == 3:
            job["_cancel"].set()
        si._check_cancelled(job)

    with pytest.raises(si._InstallCancelled):
        copy_preserved_checkout(source, tmp_path / "copy", tmp_path, before_each=before_each)
    assert len(list((tmp_path / "copy").iterdir())) == 2


def test_a_cancel_during_the_failure_report_is_refused(engine, monkeypatch):
    engine_id, _ = engine
    from core import diagnostic_reports

    answers = []
    monkeypatch.setattr(diagnostic_reports, "capture_failure",
                        lambda *_a, **_k: answers.append(si.cancel_install(engine_id)["status"]))

    def deps(*_a):
        raise si._StepError("broken", "try again")

    monkeypatch.setattr(si, "_step_install_deps", deps)
    si.start_install(engine_id)
    job = _ended(engine_id)
    _wait_for(lambda: answers)
    assert answers == ["not_running"]
    assert (job["state"], job["error"], job["cancelling"]) == ("failed", "broken", False)


def test_the_job_stays_cancelling_until_the_program_is_gone(monkeypatch):
    job = si._new_job("x")
    kills = []
    real = si._kill_tree

    def stubborn(proc):
        kills.append(1)
        if len(kills) == 3:
            real(proc)

    monkeypatch.setattr(si, "_kill_tree", stubborn)
    monkeypatch.setattr(si, "_CANCEL_POLL_S", 0.05)
    spawn = si.spawn_owned

    def spawn_then_cancel(*args, **kwargs):
        proc = spawn(*args, **kwargs)
        job["_cancel"].set()
        return proc

    monkeypatch.setattr(si, "spawn_owned", spawn_then_cancel)
    with pytest.raises(si._InstallCancelled):
        si._run_logged(job, [sys.executable, "-c", "import time; time.sleep(60)"], timeout=60)
    assert len(kills) == 3


def test_cancel_interrupts_a_retry_pause_and_starts_nothing_new():
    job = si._new_job("x")
    threading.Timer(0.05, job["_cancel"].set).start()
    started = time.monotonic()
    with pytest.raises(si._InstallCancelled):
        si._pause(job, 30)
    assert time.monotonic() - started < 10
    with pytest.raises(si._InstallCancelled):
        si._run_logged(job, ["never-started"], timeout=1)


def test_cancel_stops_a_source_download_without_trying_another_server(monkeypatch, tmp_path):
    import httpx

    job, asked = si._new_job("x"), []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def raise_for_status(self):
            pass

        def iter_bytes(self):
            yield b"first"
            job["_cancel"].set()
            yield b"second"

    monkeypatch.setattr(httpx, "stream", lambda _m, url, **_k: asked.append(url) or Response())
    with pytest.raises(si._InstallCancelled):
        si._download_and_extract(job, "https://github.com/a/b.tar.gz", tmp_path / "out", tmp_path / "w", "X")
    assert len(asked) == 1
    assert not list((tmp_path / "w").iterdir())


def test_cancel_stops_a_weights_download_at_its_next_chunk():
    job = si._new_job("x")
    bar = si._cancellable_tqdm(job, None)(total=10, disable=True)
    bar.update(1)
    job["_cancel"].set()
    with pytest.raises(si._InstallCancelled):
        bar.update(1)


def test_a_cancelled_repair_keeps_the_working_engine(engine, monkeypatch, tmp_path):
    marker = tmp_path / "engine" / "marker"
    spec = si.get_spec(engine[0])
    monkeypatch.setattr(si, "_install_marker_valid", lambda *_a: True)
    monkeypatch.setattr(si, "_venv_python", lambda _d: marker)
    marker.parent.mkdir(parents=True)
    marker.write_text("x")
    calls = []
    monkeypatch.setattr(si, "_set_marker_aside", lambda _c: calls.append("aside"))
    monkeypatch.setattr(si, "_restore_marker", lambda _c: bool(calls) and not calls.append("restored"))

    def deps(*_a):
        raise si._InstallCancelled

    monkeypatch.setattr(si, "_install_deps", deps)
    with pytest.raises(si._InstallCancelled):
        REAL_DEPS(spec, si._new_job(spec.engine_id))
    assert calls == ["aside", "restored"]


REAL_DEPS = si._step_install_deps
REAL_VERIFY = si._step_verify


def test_cancel_route(engine):
    from fastapi import HTTPException

    from api.routers import engines

    assert engines.cancel_sidecar_install(engine[0])["status"] == "not_running"
    with pytest.raises(HTTPException) as missing:
        engines.cancel_sidecar_install("no-such-engine")
    assert missing.value.status_code == 404
