"""A stalled `uv pip install` download is killed, retried once, then named (#4712).

Engine installs ran `uv pip install` under a single hour-long timeout. uv
prints nothing between `Downloading <pkg> (<size>)` and `Downloaded <pkg>`, so a
multi-GB nvidia wheel that stopped (or trickled) sat silent for up to an hour.
These tests drive the real runner with a fake uv script.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import threading
import time

import pytest

si = None  # resolved per test by `_live_module`


@pytest.fixture(autouse=True)
def _live_module():
    """Bind ``si`` to the LIVE ``services.sidecar_install`` at run time.

    Other suites purge ``sys.modules["services"]`` for DB isolation, so a
    module imported at collection time can be a stale copy; patching it
    would not reach the code under test (see tests/test_sidecar_install.py).
    """
    global si
    si = importlib.import_module("services.sidecar_install")

FAKE_UV = r'''
import json, os, sys, time
runs = os.environ["FAKE_UV_RUNS"]
with open(runs, "a", encoding="utf-8") as f:
    f.write(json.dumps({"index": os.environ.get("UV_INDEX_URL"),
                        "uv_index": os.environ.get("UV_INDEX"),
                        "extra": os.environ.get("UV_EXTRA_INDEX_URL")}) + "\n")
attempt = sum(1 for _ in open(runs, encoding="utf-8"))
mode = os.environ["FAKE_UV_MODE"]
if mode == "stall-then-ok" and attempt > 1:
    mode = "ok"
if mode in ("stall", "stall-then-ok"):
    # uv streams the wheel into a `.tmp*` folder at the cache root and keeps
    # the member it is unpacking open; a stalled link leaves it not growing.
    print("Downloading nvidia-cudnn-cu12 (634.0MiB)", flush=True)
    tmp = os.path.join(os.environ["UV_CACHE_DIR"], ".tmpSTALL")
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "libcudnn.so"), "ab"):
        # Nothing is written: a byte that lands after the announcement on a busy
        # machine would count as progress and make a dead line look slow.
        time.sleep(60)
elif mode == "unnamed":
    # uv's buffered fallback downloads into an unnamed temporary file:
    # nothing in the cache shows its progress.
    print("Downloading torch (2.3GiB)", flush=True)
    time.sleep(1.5)
elif mode == "chatty":
    for i in range(15):
        print(f"Resolved {i} packages", flush=True)
        time.sleep(0.1)
elif mode == "growing":
    print("\x1b[1mDownloading\x1b[0m torch (2.3GiB)", flush=True)
    tmp = os.path.join(os.environ["UV_CACHE_DIR"], ".tmpABC123")
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "torch.whl"), "wb") as f:
        for _ in range(30):
            f.write(b"x" * 64 * 1024)
            f.flush()
            time.sleep(0.05)
    print(" Downloaded torch", flush=True)
elif mode in ("slow", "long", "long-chatty"):
    # slow: far under the floor; long: healthy, but longer than the step timeout.
    print("Downloading torch (2.3GiB)", flush=True)
    tmp = os.path.join(os.environ["UV_CACHE_DIR"], ".tmpABC123")
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, "torch.whl"), "wb") as f:
        for _ in range(60):
            f.write(b"x" * (512 if mode == "slow" else 64 * 1024))
            f.flush()
            if mode == "long-chatty":
                print(" Downloaded something-else", flush=True)
            time.sleep(0.05)
    print(" Downloaded torch", flush=True)
elif mode == "building":
    print("Building openai-whisper==20240930", flush=True)
    time.sleep(1.5)
sys.exit(0)
'''


@pytest.fixture
def fake_uv(tmp_path, monkeypatch):
    monkeypatch.setattr(si, "_UV_STALL_WINDOW_S", 0.6)
    monkeypatch.setattr(si, "_UV_STALL_POLL_S", 0.1)
    script = tmp_path / "fake_uv.py"
    script.write_text(FAKE_UV, encoding="utf-8")
    cache = tmp_path / "uv-cache"
    cache.mkdir()
    runs = tmp_path / "runs.jsonl"

    def command(mode: str, **extra_env: str) -> tuple[list[str], dict[str, str]]:
        env = {k: v for k, v in os.environ.items()
               if k not in ("UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX", "UV_EXTRA_INDEX_URL",
                            "UV_FIND_LINKS")}
        env.update(FAKE_UV_MODE=mode, FAKE_UV_RUNS=str(runs), UV_CACHE_DIR=str(cache), **extra_env)
        return [sys.executable, str(script), "pip", "install",
                "--extra-index-url", "https://download.pytorch.org/whl/cu128"], env

    def run(mode: str, **extra_env: str):
        argv, env = command(mode, **extra_env)
        job = run.job = si._new_job("voxcpm2")
        started = time.monotonic()
        try:
            rc = si._run_uv_install_with_stall_retry(job, argv, env)
        finally:
            elapsed = time.monotonic() - started
        return rc, job, elapsed

    def attempts() -> list[dict]:
        if not runs.exists():
            return []
        return [json.loads(line) for line in runs.read_text(encoding="utf-8").splitlines()]

    run.attempts = attempts
    run.cache = cache
    run.command = command
    return run


def test_stalled_mirror_download_retries_on_pypi_then_names_the_host(fake_uv):
    started = time.monotonic()
    with pytest.raises(si._StepError) as err:
        fake_uv("stall", UV_INDEX_URL="https://user:secret@mirror.example/simple")
    assert time.monotonic() - started < 30, "stall must be cut long before the hour-long timeout"
    # Killed once on the user's mirror, retried once on PyPI, then given up.
    assert [a["index"] for a in fake_uv.attempts()] == [
        "https://user:secret@mirror.example/simple", None,
    ]
    message = str(err.value)
    assert "nvidia-cudnn-cu12 (634.0MiB)" in message
    assert "files.pythonhosted.org" in message and "download.pytorch.org" in message
    assert "secret" not in message + err.value.remediation


def test_stalled_pypi_download_retries_once_over_fresh_connections(fake_uv):
    with pytest.raises(si._StepError, match="files.pythonhosted.org"):
        fake_uv("stall")
    assert [a["index"] for a in fake_uv.attempts()] == [None, None]


def test_a_retry_that_completes_succeeds(fake_uv):
    rc, job, _ = fake_uv("stall-then-ok")
    assert rc == 0
    assert len(fake_uv.attempts()) == 2
    assert any("retrying once" in line for line in job["log"])


@pytest.mark.parametrize("mode", ["chatty", "growing", "building"])
def test_a_progressing_install_is_never_killed(fake_uv, mode):
    # chatty: keeps printing; growing: silent but uv's in-flight file grows
    # well above the floor; building: silent with no download announced.
    rc, job, elapsed = fake_uv(mode)
    assert rc == 0
    assert len(fake_uv.attempts()) == 1
    assert elapsed > si._UV_STALL_WINDOW_S
    assert not any("stalled" in line for line in job["log"])


@pytest.mark.parametrize("mode", ["long", "long-chatty"])
def test_a_download_that_keeps_moving_outlives_the_step_timeout(fake_uv, monkeypatch, mode):
    monkeypatch.setattr(si, "_UV_PIP_INSTALL_TIMEOUT_S", 2.0)
    rc, job, elapsed = fake_uv(mode)
    assert rc == 0 and elapsed > 2.0
    assert not any("timed out" in line for line in job["log"])


def test_a_slow_line_is_told_from_a_dead_one(fake_uv):
    with pytest.raises(si._StepError):
        fake_uv("slow")
    assert fake_uv.job["_last_run_stall"]["bytes"] > 0
    with pytest.raises(si._StepError):
        fake_uv("stall")
    assert fake_uv.job["_last_run_stall"]["bytes"] == 0


def test_a_patient_run_lets_a_slow_download_finish(fake_uv):
    argv, env = fake_uv.command("slow")
    job = si._new_job("voxcpm2")
    watch = si._UvStallWatch(fake_uv.cache, patient=True)
    assert si._run_logged(job, argv, timeout=30, env=env, stall_watch=watch) == 0


def test_another_installs_download_does_not_hide_a_stall(fake_uv):
    """A concurrent engine install grows its own entry in the shared cache (#4714)."""
    stop = threading.Event()

    def other_install() -> None:
        other = fake_uv.cache / ".tmpOTHER"
        other.mkdir(exist_ok=True)
        with open(other / "torch.whl", "ab") as f:
            while not stop.is_set():
                f.write(b"y" * 256 * 1024)
                f.flush()
                time.sleep(0.05)

    writer = threading.Thread(target=other_install, daemon=True)
    writer.start()
    try:
        with pytest.raises(si._StepError, match="stalled twice"):
            fake_uv("stall")
    finally:
        stop.set()
        writer.join(5)
    assert len(fake_uv.attempts()) == 2


def test_an_unobservable_download_is_never_killed(fake_uv):
    """uv's buffered fallback leaves no in-flight entry to measure: leave it to the timeout."""
    rc, job, elapsed = fake_uv("unnamed")
    assert rc == 0
    assert len(fake_uv.attempts()) == 1
    assert elapsed > si._UV_STALL_WINDOW_S
    assert not any("stalled" in line for line in job["log"])


def test_stall_retry_drops_every_index_variable_naming_the_mirror(fake_uv):
    mirror = "https://mirror.example/simple"
    with pytest.raises(si._StepError):
        fake_uv("stall", UV_INDEX_URL=mirror, UV_INDEX=f"mirror={mirror} https://download.pytorch.org/whl/cu128",
                UV_EXTRA_INDEX_URL=mirror)
    retried = fake_uv.attempts()[1]
    assert retried == {"index": None, "uv_index": "https://download.pytorch.org/whl/cu128", "extra": None}
    retry = si._env_without_host(
        {"UV_INDEX_URL": mirror, "UV_INDEX": f"mirror={mirror} https://download.pytorch.org/whl/cu128",
         "UV_EXTRA_INDEX_URL": mirror, "UV_FIND_LINKS": f"{mirror}/links,/local/wheels", "PATH": "p"},
        "mirror.example",
    )
    assert retry == {"UV_INDEX": "https://download.pytorch.org/whl/cu128",
                     "UV_FIND_LINKS": "/local/wheels", "PATH": "p"}
    # The retry no longer reports (or uses) the stalled mirror.
    assert "mirror.example" not in " ".join(si._index_hosts([], retry))


def test_stall_retry_keeps_local_find_links_folders():
    mirror = "https://mirror.example/links"
    # uv separates UV_FIND_LINKS with commas, so a folder may contain spaces.
    assert si._env_without_host(
        {"UV_FIND_LINKS": f"C:\\Wheel Cache,{mirror},/opt/local wheels"}, "mirror.example",
    ) == {"UV_FIND_LINKS": "C:\\Wheel Cache,/opt/local wheels"}
    # A stalled PyPI never takes local folders with it.
    assert si._env_without_host(
        {"UV_FIND_LINKS": "/opt/local wheels,https://pypi.org/simple"}, "files.pythonhosted.org",
    ) == {"UV_FIND_LINKS": "/opt/local wheels"}


def test_index_hosts_follow_uv_priority_and_drop_credentials():
    argv = ["uv", "pip", "install", "--extra-index-url", "https://download.pytorch.org/whl/cu128"]
    assert si._index_hosts(argv, {}) == ["download.pytorch.org", "files.pythonhosted.org"]
    env = {"UV_INDEX_URL": "https://u:t@mirrors.aliyun.com/pypi/simple/"}
    assert si._index_hosts(argv, env) == ["download.pytorch.org", "mirrors.aliyun.com"]
    assert si._user_index_mirror(env) == "mirrors.aliyun.com"
    assert si._user_index_mirror({"UV_INDEX_URL": "https://pypi.org/simple"}) is None
    assert si._user_index_mirror({}) is None


def test_uv_cache_dir_matches_uv_defaults(monkeypatch, tmp_path):
    assert si._uv_cache_dir({"UV_CACHE_DIR": str(tmp_path)}) == tmp_path
    if sys.platform == "win32":
        assert si._uv_cache_dir({"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "uv" / "cache"
    else:
        assert si._uv_cache_dir({"XDG_CACHE_HOME": str(tmp_path)}) == tmp_path / "uv"


def test_output_that_resumes_as_the_stall_check_fires_is_not_killed(fake_uv, monkeypatch, tmp_path):
    """Output landing between the freshness check and the kill cancels the kill (#4714 review).

    With a zero-length window, every poll that finds the run quiet and owning
    an in-flight entry goes on to kill, so the ordering is the runner's own
    decision, not a timer's. The line is injected from inside that poll's
    ownership check: after the freshness check passed, before the kill,
    exactly where the drain thread could record it. The kill must wait for a
    fresh silent window."""
    monkeypatch.setattr(si, "_UV_STALL_WINDOW_S", 0.0)
    real_open_by = si._uv_temp_entries_open_by
    watch = si._UvStallWatch(fake_uv.cache)
    resumed = threading.Event()
    polls_after_resume = 0
    killed_after_polls: list[int] = []

    def open_by(pid, cache_dir):
        nonlocal polls_after_resume
        owned = real_open_by(pid, cache_dir)
        if resumed.is_set():
            polls_after_resume += 1
        elif owned:
            # This poll already judged the run quiet; with ownership and no
            # window left, the next step is the kill.
            watch.observe("Resolved 12 packages")
            resumed.set()
        return owned

    real_kill = si._kill_tree

    def kill(proc):
        killed_after_polls.append(polls_after_resume)
        real_kill(proc)

    monkeypatch.setattr(si, "_uv_temp_entries_open_by", open_by)
    monkeypatch.setattr(si, "_kill_tree", kill)
    script = tmp_path / "fake_uv.py"
    script.write_text(FAKE_UV, encoding="utf-8")
    env = dict(os.environ, FAKE_UV_MODE="stall", FAKE_UV_RUNS=str(tmp_path / "runs.jsonl"),
               UV_CACHE_DIR=str(fake_uv.cache))
    job = si._new_job("voxcpm2")
    rc = si._run_logged(job, [sys.executable, str(script)], timeout=30, env=env, stall_watch=watch)
    assert resumed.is_set()
    # Still stalled afterwards, so it is killed — but only after a new window.
    assert rc == si._RC_STALLED
    assert killed_after_polls and killed_after_polls[0] >= 1


def test_windows_lists_open_files_outside_the_backend(tmp_path, monkeypatch):
    """psutil's Windows handle walk can fault natively; in-process that ended
    the backend mid-install (#4861). The throwaway child still finds the file."""
    import psutil

    held = tmp_path / ".tmpOPEN" / "wheel.bin"
    held.parent.mkdir()
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(psutil.Process, "open_files",
                        lambda self: pytest.fail("open_files() ran in the backend"))
    with held.open("wb"):
        assert os.path.normcase(".tmpOPEN") in si._uv_temp_entries_open_by(os.getpid(), tmp_path)


def test_a_fault_while_listing_open_files_only_loses_the_sample(tmp_path, monkeypatch):
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(si, "_OPEN_FILES_SCRIPT", "import os; os.abort()")
    assert si._uv_temp_entries_open_by(os.getpid(), tmp_path) == set()
