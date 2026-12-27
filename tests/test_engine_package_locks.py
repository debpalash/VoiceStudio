"""Hash-pinned package lists for engine installs where PyPI is unreachable."""
from __future__ import annotations

import re
from collections import deque

import pytest

from services import engine_package_locks as locks
from services import sidecar_install as si

LISTS = [(engine, host, flavour) for engine, hosts in locks.LOCKED_ENGINES.items() for host, flavour in hosts]
_NETWORK = "error: Failed to fetch: https://pypi.org/simple/x/ cause: error sending request for url"


def _pins(text: str) -> "dict[str, str]":
    return dict(re.findall(r"^([a-z0-9_.-]+)==(\S+) \\$", text, re.M))


@pytest.mark.parametrize(("engine", "host", "flavour"), LISTS)
def test_the_list_matches_what_the_engine_installs(engine, host, flavour):
    text = locks.lock_path(engine, host, flavour).read_text(encoding="utf-8")
    pins = _pins(text)
    # Every package is an exact version with at least one hash.
    assert len(pins) == len(re.findall(r"^[a-z0-9]", text, re.M))
    assert not re.search(r"\\\n(?!    --hash=sha256:[0-9a-f]{64})", text)
    for line in locks.requirements(si.SPECS[engine], flavour):
        name, _, version = line.partition("==")
        name = re.sub(r"[-_.]+", "-", name.partition("[")[0]).lower()
        assert pins.get(name) == version, "run scripts/lock_engine_packages.py"
    if si.SPECS[engine].torch_pins or si.SPECS[engine].cpu_torch_index:
        assert pins["torch"].endswith("" if flavour == "default" else f"+{flavour}")


@pytest.fixture
def install(monkeypatch, tmp_path):
    """Run Supertonic's package step with uv faked; returns uv's calls."""
    monkeypatch.setattr(si, "_RETRY_DELAY_S", 0)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(si, "_host_machine", lambda: "x86_64")
    monkeypatch.setattr(si, "_host_family", lambda: "cpu")
    monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _spec: None)
    monkeypatch.setattr(si, "managed_checkout", lambda _spec: tmp_path)
    monkeypatch.setattr(si.sys, "platform", "linux")
    for key in (*si._UV_INDEX_ENV_VARS, "UV_OFFLINE"):
        monkeypatch.delenv(key, raising=False)

    def run(outcome, engine="supertonic3"):
        calls = []

        def fake(job, argv, *, timeout, env=None, stall_watch=None):
            calls.append(argv)
            rc, output = outcome(argv)
            job["_last_run_output"] = deque([output])
            return rc

        monkeypatch.setattr(si, "_run_logged", fake)
        si._install_deps(si.SPECS[engine], si._new_job(engine))
        return calls

    return run


def _pypi_down(argv):
    return (0, "") if "--require-hashes" in argv else (2, _NETWORK)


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


@pytest.mark.parametrize(("platform", "machine", "cuda", "engine", "expected"), [
    ("linux", "x86_64", True, "qwen3-tts", "linux-x64-cu128.txt"),
    ("win32", "amd64", True, "qwen3-tts", "win-x64-cu128.txt"),
    ("win32", "amd64", True, "pockettts", "win-x64-cpu.txt"),
    ("darwin", "arm64", False, "pockettts", "mac-arm64-default.txt"),
    ("linux", "aarch64", False, "pockettts", None),
    ("darwin", "x86_64", False, "supertonic3", None),
    ("linux", "x86_64", False, "voxcpm2", None),
])
def test_each_host_gets_its_own_list(monkeypatch, platform, machine, cuda, engine, expected):
    monkeypatch.setattr(locks.sys, "platform", platform)
    args = locks.mirror_install_args(si.SPECS[engine], machine, cuda)
    assert (args[-1].replace("\\", "/").rsplit("/", 1)[-1] if args else None) == expected
    if expected and "default" not in expected:
        assert "https://mirrors.aliyun.com/pytorch-wheels/" in " ".join(args)
