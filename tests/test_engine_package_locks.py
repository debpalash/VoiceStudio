"""Hash-pinned package lists for engine installs where PyPI is unreachable."""
from __future__ import annotations

import re
from collections import deque

import pytest

from services import engine_package_locks as locks
from services import sidecar_install as si

LISTS = [(engine, host, flavour) for engine, hosts in locks.LOCKED_ENGINES.items() for host, flavour in hosts]
_NETWORK = "error: Failed to fetch: https://pypi.org/simple/x/ cause: error sending request for url"


def _parts(path):
    parts = (path, locks.part_path(path, "torch"), locks.part_path(path, "source"))
    return [part for part in parts if part.is_file()]


def _pins(text: str) -> "dict[str, str]":
    return dict(re.findall(r"^([a-z0-9_.-]+)==(\S+) \\$", text, re.M))


@pytest.mark.parametrize(("engine", "host", "flavour"), LISTS)
def test_the_list_matches_what_the_engine_installs(engine, host, flavour):
    spec = locks.spec_for(engine, host)
    path = locks.lock_path(engine, host, flavour)
    texts = [p.read_text(encoding="utf-8") for p in _parts(path)]
    for text in texts:
        assert text.splitlines()[1] == f"# {locks.spec_digest(spec, host, flavour)}", (
            f"run scripts/lock_engine_packages.py {engine}")
        # Every package is an exact version with at least one hash.
        assert len(_pins(text)) == len(re.findall(r"^[a-z0-9]", text, re.M)) > 0
        assert not re.search(r"\\\n(?!    --hash=sha256:[0-9a-f]{64})", text)
    pins = _pins(texts[0])
    if locks.part_path(path, "source").is_file() or any("{checkout}" in arg and not arg.endswith(".txt") for arg in spec.install_args):
        # Built without isolation, so the tools must be in the list itself.
        assert "setuptools" in pins
    # PyTorch's builds are only in their own list, the one its mirror serves.
    assert "+" not in "".join(pins.values())
    torch = locks.part_path(path, "torch")
    builds = _pins(torch.read_text(encoding="utf-8")) if torch.is_file() else {}
    assert all(version.endswith(f"+{flavour}") for version in builds.values())
    assert ("torch" in builds) == (flavour != "default")


def test_every_engine_has_a_list():
    assert set(locks.LOCKED_ENGINES) == set(si.SPECS)


def test_no_list_is_left_behind():
    known = {locks.lock_path(*entry) for entry in LISTS}
    known = {part for path in known for part in _parts(path)}
    assert set(locks._LOCKS.rglob("*.txt")) <= known


@pytest.fixture
def install(monkeypatch, tmp_path):
    """Run Supertonic's package step with uv faked; returns uv's calls."""
    monkeypatch.setattr(si, "_RETRY_DELAY_S", 0)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(si, "_host_machine", lambda: "x86_64")
    monkeypatch.setattr(si, "_host_family", lambda: "cpu")
    monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _spec: None)
    monkeypatch.setattr(si, "_existing_venv_compatible", lambda spec, _py: "3.11" in spec.compatible_python)
    monkeypatch.setattr(si, "managed_checkout", lambda _spec: tmp_path)
    monkeypatch.setattr(si.sys, "platform", "linux")
    for key in (*si._UV_INDEX_ENV_VARS, "UV_OFFLINE"):
        monkeypatch.delenv(key, raising=False)

    def run(outcome, engine="supertonic3", raw=False):
        calls = []

        def fake(job, argv, *, timeout, env=None, stall_watch=None):
            calls.append(argv)
            rc, output = outcome(argv)
            job["_last_run_output"] = deque([output])
            return rc

        monkeypatch.setattr(si, "_run_logged", outcome if raw else fake)
        si._install_deps(si.SPECS[engine], si._new_job(engine))
        return calls

    return run


def _pypi_down(argv):
    return (0, "") if "--no-deps" in argv else (2, _NETWORK)


def test_a_blocked_pypi_falls_back_to_the_checked_list(install):
    last = install(_pypi_down)[-1]
    assert last[last.index("--default-index") + 1].startswith("https://mirrors.aliyun.com/")
    # Exact files only: nothing resolved, built or taken without a hash.
    assert {"--no-deps", "--require-hashes", "--only-binary"} <= set(last)


@pytest.mark.parametrize("answer", ["403 Forbidden", "451 Unavailable For Legal Reasons"])
def test_a_firewall_that_refuses_the_files_falls_back(install, answer):
    output = f"error: Failed to download `x==1`\n  HTTP status client error ({answer}) for url (https://files.pythonhosted.org/x.whl)"
    assert "--require-hashes" in install(
        lambda argv: (0, "") if "--require-hashes" in argv else (1, output))[-1]


def test_a_stalled_pypi_falls_back_too(install):
    assert "--require-hashes" in install(
        lambda argv: (0, "") if "--require-hashes" in argv else (si._RC_STALLED, ""))[-1]


MIRROR = "https://packages.example/simple"


@pytest.mark.parametrize(("own_index", "received", "finishes_with"), [
    # Bytes from: the first try, the retry, the checked list on the mirror.
    (None, (9, 5, 0), 0),
    (None, (0, 0, 7), 2),
    (None, (3, 0, 7), 2),
    (MIRROR, (0, 9), 1),  # the retry went to PyPI: not back to the stalled mirror
    (None, (0, 0, 0), None),
    (MIRROR, (0, 0), None),
])
def test_the_best_slow_source_finishes_the_install(install, monkeypatch, own_index, received, finishes_with):
    if own_index:
        monkeypatch.setenv("UV_DEFAULT_INDEX", own_index)
    runs = []

    def uv(job, argv, *, timeout, env=None, stall_watch=None):
        runs.append((argv, (env or {}).get("UV_DEFAULT_INDEX"), stall_watch.patient))
        if stall_watch.patient:
            return 0
        job["_last_run_stall"] = {"packages": ["x"], "seconds": 120, "bytes": received[len(runs) - 1]}
        return si._RC_STALLED

    if finishes_with is None:
        with pytest.raises(si._StepError, match="stalled twice"):
            install(uv, raw=True)
        assert len(runs) == len(received)
    else:
        install(uv, raw=True)
        assert [patient for *_, patient in runs] == [False] * len(received) + [True]
        assert runs[-1][:2] == runs[finishes_with][:2]


@pytest.mark.parametrize(("patient_runs", "error"), [
    ([si._RC_STALLED, 0], None),  # the best source died: the next one still finishes
    ([si._RC_STALLED, si._RC_STALLED], "stalled twice"),
    ([2], "no space left on device"),  # its own reason, not the earlier stall
])
def test_the_last_try_goes_through_every_slow_source(install, monkeypatch, patient_runs, error):
    received, results = [0, 5, 9], list(patient_runs)

    def uv(job, argv, *, timeout, env=None, stall_watch=None):
        job["_last_run_output"] = deque(["No space left on device (os error 28)"])
        rc = results.pop(0) if stall_watch.patient else si._RC_STALLED
        if rc == si._RC_STALLED:
            sent = 0 if stall_watch.patient else received.pop(0)
            job["_last_run_stall"] = {"packages": ["x"], "seconds": 120, "bytes": sent}
        return rc

    if error:
        with pytest.raises(si._StepError, match=error):
            install(uv, raw=True)
    else:
        install(uv, raw=True)
    assert not results


def test_a_failure_of_the_users_mirror_names_that_mirror(install, monkeypatch):
    monkeypatch.setenv("UV_DEFAULT_INDEX", MIRROR)
    received = [9, 0]

    def uv(job, argv, *, timeout, env=None, stall_watch=None):
        if stall_watch.patient:
            job["_last_run_output"] = deque(["HTTP status client error (404 Not Found) for url (https://packages.example/x-1.whl)"])
            return 2
        job["_last_run_stall"] = {"packages": ["x"], "seconds": 120, "bytes": received.pop(0)}
        return si._RC_STALLED

    with pytest.raises(si._StepError) as err:
        install(uv, raw=True)
    assert "packages.example" in err.value.remediation


def test_a_working_pypi_never_uses_the_list(install):
    assert all("--require-hashes" not in argv for argv in install(lambda _argv: (0, "")))


@pytest.mark.parametrize("key", ["UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_OFFLINE"])
def test_the_users_own_package_source_is_respected(install, monkeypatch, key):
    monkeypatch.setenv(key, "1" if key == "UV_OFFLINE" else "https://packages.example/simple")
    with pytest.raises(si._StepError):
        install(lambda argv: pytest.fail("used the mirror") if "--require-hashes" in argv else (2, _NETWORK))


def test_a_user_on_the_same_mirror_still_gets_the_list(install, monkeypatch):
    monkeypatch.setenv("UV_DEFAULT_INDEX", locks.PYPI_MIRROR)
    assert "--require-hashes" in install(_pypi_down)[-1]


def test_an_environment_shared_with_other_programs_is_left_alone(install, monkeypatch):
    monkeypatch.setattr(si, "_owns_venv", lambda _checkout: False)
    with pytest.raises(si._StepError):
        install(lambda argv: pytest.fail("used the list") if "--no-deps" in argv else (2, _NETWORK))


def test_an_older_environment_never_gets_files_for_another_python(install, monkeypatch):
    monkeypatch.setattr(si, "_existing_venv_compatible", lambda spec, _py: "3.10" in spec.compatible_python)
    with pytest.raises(si._StepError):
        install(lambda argv: pytest.fail("used the list") if "--no-deps" in argv else (2, _NETWORK),
                engine="indextts2")


@pytest.mark.parametrize("output", [
    "error: No solution found", "Hash mismatch for `x==1`", "HTTP status client error (404 Not Found) for url",
])
def test_a_broken_package_is_not_a_reason_to_use_the_mirror(install, output):
    with pytest.raises(si._StepError):
        install(lambda argv: pytest.fail("used the mirror") if "--require-hashes" in argv else (1, output))


def test_the_first_error_is_reported_when_the_mirror_fails_too(install):
    with pytest.raises(si._StepError) as err:
        install(lambda argv: (1, "Hash mismatch") if "--require-hashes" in argv else (2, _NETWORK))
    assert "exit 2" in str(err.value)


def test_source_packages_and_the_checkout_are_built_only_with_listed_tools(install, tmp_path):
    first, torch, sources, checkout = [
        argv for argv in install(_pypi_down, engine="indextts2") if "--no-deps" in argv]
    assert ":all:" in first and "--no-build-isolation" not in first
    # PyPI's packages never see PyTorch's builds of the same version.
    assert "--find-links" in torch and "--find-links" not in first + sources
    for argv in (first, torch, sources):
        assert "--require-hashes" in argv
    # No build isolation: the build tools are the ones the first step installed.
    assert "--no-build-isolation" in sources and "--no-build-isolation" in checkout
    assert "--offline" in checkout and checkout[-2:] == ["-e", str(tmp_path)]


@pytest.mark.parametrize(("platform", "machine", "cuda", "engine", "expected"), [
    ("linux", "x86_64", True, "qwen3-tts", "linux-x64-cu128.txt"),
    ("win32", "amd64", True, "qwen3-tts", "win-x64-cu128.txt"),
    ("win32", "amd64", True, "pockettts", "win-x64-cpu.txt"),
    ("darwin", "arm64", False, "pockettts", "mac-arm64-default.txt"),
    ("linux", "x86_64", False, "voxcpm2", "linux-x64-cpu.txt"),
    ("win32", "amd64", False, "indextts2", "win-x64-cu128.txt"),
    ("win32", "amd64", False, "moss-tts-nano", "win-x64-default.txt"),
    ("win32", "amd64", True, "ace-music-flash", "win-x64-cu130.txt"),
    ("linux", "aarch64", False, "pockettts", None),
    ("darwin", "x86_64", False, "supertonic3", None),
    ("darwin", "arm64", False, "dots-tts", None),
    ("darwin", "arm64", False, "moss-soundeffect", "mac-arm64-default.txt"),
])
def test_each_host_gets_its_own_list(monkeypatch, tmp_path, platform, machine, cuda, engine, expected):
    monkeypatch.setattr(locks.sys, "platform", platform)
    steps = locks.mirror_install_steps(si.SPECS[engine], machine, cuda, tmp_path)
    assert (steps[0][-1].replace("\\", "/").rsplit("/", 1)[-1] if steps else None) == expected
    if expected and "default" not in expected:
        assert "https://mirrors.aliyun.com/pytorch-wheels/" in " ".join(steps[1])
