"""Engine installs recover on their own from leftovers and passing failures.

No real git, uv or network: the process runner and ``httpx.stream`` are faked.
"""
import dataclasses
import gzip
import io
import tarfile
import time
import types
from collections import deque

import httpx
import pytest

from services import sidecar_install as si


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    import importlib

    global si
    si = importlib.import_module("services.sidecar_install")
    monkeypatch.setattr(si, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(si, "_RETRY_DELAY_S", 0, raising=False)
    monkeypatch.setattr(si, "_jobs", {})
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    for key in si._UV_INDEX_ENV_VARS:
        monkeypatch.delenv(key, raising=False)


def _spec():
    return si.SidecarSpec(
        engine_id="fake-side", display_name="Fake Sidecar", repo_url="",
        tarball_url="https://github.com/example/fake/archive/main.tar.gz",
        checkout_dirname="fake-side", env_var="OMNIVOICE_FAKE_SIDE_DIR",
        probe_module="fake_side", weights_repo_id=None, required_bytes=1,
        invalidate=lambda: None,
    )


def _runner(monkeypatch, outcomes):
    """``_run_logged`` fake: one ``(rc, output, action)`` per call, in order."""
    calls = []

    def run(job, argv, *, timeout, env=None, stall_watch=None):
        rc, output, action = outcomes[min(len(calls), len(outcomes) - 1)]
        calls.append((list(argv), dict(env or {})))
        job["_last_run_output"] = deque([output])
        if action:
            action()
        return rc

    monkeypatch.setattr(si, "_run_logged", run)
    return calls


# ── leftover / broken venv ──


def _uv_venv(monkeypatch, venv):
    """Fake ``uv venv`` with uv's real rule: an existing folder is refused."""
    calls = []

    def run(job, argv, **_kw):
        calls.append(argv)
        job["_last_run_output"] = deque()
        if venv.exists():
            return 2
        py = si._venv_python(venv)
        py.parent.mkdir(parents=True)
        py.write_text("")
        return 0

    monkeypatch.setattr(si, "_run_logged", run)
    return calls


@pytest.mark.parametrize("leftover", ["empty-venv", "dangling-interpreter"])
def test_half_made_venv_is_rebuilt(monkeypatch, leftover):
    spec = _spec()
    venv = si.managed_checkout(spec) / ".venv"
    py = si._venv_python(venv)
    py.parent.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /gone\n")
    if leftover == "dangling-interpreter":
        try:
            py.symlink_to(venv.parent / "no-such-python")
        except OSError:
            pytest.skip("symlinks unavailable")
    calls = _uv_venv(monkeypatch, venv)

    si._step_create_venv(spec, si._new_job(spec.engine_id))

    assert len(calls) == 1 and py.is_file()


def test_windows_venv_without_its_base_python_is_rebuilt(monkeypatch, tmp_path):
    spec = _spec()
    monkeypatch.setattr(si.sys, "platform", "win32")
    venv = si.managed_checkout(spec) / ".venv"
    py = si._venv_python(venv)
    py.parent.mkdir(parents=True)
    py.write_text("")
    (venv / "pyvenv.cfg").write_text(f"home = {tmp_path / 'removed-python'}\n")
    assert si._venv_broken(venv)
    calls = _uv_venv(monkeypatch, venv)

    si._step_create_venv(spec, si._new_job(spec.engine_id))

    assert len(calls) == 1


def test_working_venv_is_kept(monkeypatch, tmp_path):
    spec = _spec()
    monkeypatch.setattr(si.sys, "platform", "win32")
    venv = si.managed_checkout(spec) / ".venv"
    py = si._venv_python(venv)
    py.parent.mkdir(parents=True)
    py.write_text("")
    (venv / "pyvenv.cfg").write_text(f"home = {tmp_path}\n")
    calls = _uv_venv(monkeypatch, venv)

    si._step_create_venv(spec, si._new_job(spec.engine_id))

    assert calls == [] and py.is_file()


def test_python_download_failure_is_retried_and_named(monkeypatch):
    spec = _spec()
    si.managed_checkout(spec).mkdir(parents=True)
    calls = _runner(monkeypatch, [(2, "error: error sending request for url", None)])

    with pytest.raises(si._StepError) as err:
        si._step_create_venv(spec, si._new_job(spec.engine_id))

    assert len(calls) == 2
    assert "Python could not be downloaded" in err.value.remediation


# ── dependency install ──


# Copied from uv 0.11.24, wrapped as it prints them.
_MISSING_VERSION = """  × No solution found when resolving dependencies:
  ╰─▶ Because there is no version of six==99.99 and you require six==99.99, we
      can conclude that your requirements are unsatisfiable."""
_WRONG_WHEEL = """  × No solution found when resolving
  │ dependencies:
  ╰─▶ Because pywin32==306 has no wheels with a matching platform tag (e.g.,
      `macosx_27_0_arm64`) and you require pywin32==306, we can conclude that
      your requirements are unsatisfiable."""
_REMOVED_FILE = """  × Failed to download `nope @ https://files.pythonhosted.org/nope-1.0-py3-none-any.whl`
  ╰─▶ HTTP status client error (404 Not Found) for url
      (https://files.pythonhosted.org/nope-1.0-py3-none-any.whl)"""
_BAD_HASH = """  × Failed to download `six==1.16.0`
  ╰─▶ Hash mismatch for `six==1.16.0`"""


def _failed_install(monkeypatch, output):
    spec = _spec()
    calls = _runner(monkeypatch, [(1, output, None)])
    with pytest.raises(si._StepError) as err:
        si._step_install_deps(spec, si._new_job(spec.engine_id))
    return calls, err.value


@pytest.mark.parametrize("output,reason", [
    (_MISSING_VERSION, "is not available"),
    (_WRONG_WHEEL, "is not available"),
    (_REMOVED_FILE, "is not available"),
    (_BAD_HASH, "does not match its expected checksum"),
])
def test_a_package_problem_is_not_called_a_network_problem(monkeypatch, output, reason):
    calls, error = _failed_install(monkeypatch, output)
    assert len(calls) == 1, "retrying cannot help"
    assert reason in str(error)
    assert "network" not in error.remediation and "proxy, set" not in error.remediation


@pytest.mark.parametrize("settings", [("UV_INDEX_URL",), ("UV_DEFAULT_INDEX",), ("UV_DEFAULT_INDEX", "UV_INDEX_URL")])
def test_an_outdated_mirror_and_its_setting_are_named(monkeypatch, settings):
    for name in ("UV_DEFAULT_INDEX", "UV_INDEX_URL"):
        monkeypatch.delenv(name, raising=False)
    for name in settings:
        monkeypatch.setenv(name, "https://mirror.example/simple")
    _, error = _failed_install(monkeypatch, _MISSING_VERSION)
    assert error.remediation.startswith("Your package mirror (mirror.example)")
    assert f"clear {' and '.join(settings)} in Settings" in error.remediation


@pytest.mark.parametrize("first", [(1, "error sending request", None), (si._RC_STALLED, "", None)])
def test_a_mirror_the_retry_already_skipped_is_not_blamed(monkeypatch, first):
    monkeypatch.setenv("UV_INDEX_URL", "https://mirror.example/simple")
    spec = _spec()
    calls = _runner(monkeypatch, [first, (1, _MISSING_VERSION, None)])
    with pytest.raises(si._StepError) as err:
        si._step_install_deps(spec, si._new_job(spec.engine_id))
    assert len(calls) == 2 and "UV_INDEX_URL" not in calls[1][1]
    assert "is not available" in str(err.value)
    assert "mirror" not in err.value.remediation


def test_a_network_failure_keeps_the_network_advice(monkeypatch):
    _, error = _failed_install(
        monkeypatch, "Caused by: error sending request for url (https://pypi.org/simple/six/)")
    assert "network" in error.remediation


@pytest.mark.parametrize("platform,output", [
    ("linux", "error: error sending request for url (https://pypi.org/simple/x/)"),
    ("linux", "error: HTTP status server error (502 Bad Gateway)"),
    ("linux", "  ├─▶ error sending\n  │   request for url"),
    ("win32", "failed to rename: Access is denied. (os error 5)"),
    ("win32", "being used by another process. (os error 32)"),
])
def test_temporary_install_failure_is_retried_once(monkeypatch, platform, output):
    monkeypatch.setattr(si.sys, "platform", platform)
    calls = _runner(monkeypatch, [(1, output, None), (0, "", None)])

    assert si._run_uv_install(si._new_job("fake-side"), ["uv", "pip", "install"], {}) == 0
    assert len(calls) == 2


@pytest.mark.parametrize("output", [
    "No solution found when resolving dependencies",
    "failed to write: No space left on device (os error 28); connection error",
    "error: Input/output error (os error 5)",
])
def test_lasting_install_failure_is_not_retried(monkeypatch, output):
    monkeypatch.setattr(si.sys, "platform", "linux")
    calls = _runner(monkeypatch, [(1, output, None)])

    assert si._run_uv_install(si._new_job("fake-side"), ["uv"], {}) == 1
    assert len(calls) == 1


def test_broken_mirror_falls_back_to_pypi(monkeypatch):
    env = {"UV_INDEX_URL": "https://mirror.example/simple"}
    calls = _runner(monkeypatch, [(1, "error sending request", None), (0, "", None)])
    job = si._new_job("fake-side")

    assert si._run_uv_install(job, ["uv"], env) == 0
    assert "UV_INDEX_URL" not in calls[1][1]
    assert any("instead of mirror.example" in line for line in job["log"])


# ── source download ──


def _tarball():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("src-main/pyproject.toml")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    return buf.getvalue()


def _stream(monkeypatch, bodies):
    """``httpx.stream`` fake: each body is bytes, a status code or an exception."""
    calls = []

    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            if isinstance(self.body, int):
                raise httpx.HTTPStatusError(
                    str(self.body), request=None,
                    response=types.SimpleNamespace(status_code=self.body),
                )

        def iter_bytes(self):
            yield self.body

    def stream(method, url, **_kw):
        body = bodies[min(len(calls), len(bodies) - 1)]
        calls.append(url)
        if isinstance(body, Exception):
            raise body
        return Response(body)

    monkeypatch.setattr(httpx, "stream", stream)
    return calls


def _download(tmp_path):
    si._download_and_extract(
        si._new_job("fake-side"), "https://github.com/example/a.tar.gz",
        tmp_path / "out", tmp_path, "OMNIVOICE_FAKE_SIDE_DIR",
    )


@pytest.mark.parametrize("first", [
    httpx.ConnectError("refused"), 503, _tarball()[:20],
], ids=["dropped", "server-error", "truncated"])
def test_source_download_recovers(monkeypatch, tmp_path, first):
    calls = _stream(monkeypatch, [first, _tarball()])

    _download(tmp_path)

    assert len(calls) == 2
    assert (tmp_path / "out" / "pyproject.toml").is_file()


def test_source_download_gives_up_naming_the_host(monkeypatch, tmp_path):
    calls = _stream(monkeypatch, [httpx.ConnectError("refused")])

    with pytest.raises(si._StepError, match="from github.com") as err:
        _download(tmp_path)

    assert len(calls) == 3
    assert "HTTPS_PROXY" in err.value.remediation
    assert not list(tmp_path.glob("*.tar.gz"))


def test_missing_source_is_not_retried(monkeypatch, tmp_path):
    calls = _stream(monkeypatch, [404])

    with pytest.raises(httpx.HTTPStatusError):
        _download(tmp_path)

    assert len(calls) == 1


# ── weights ──


def test_locked_weight_file_resumes(monkeypatch):
    import dataclasses

    import huggingface_hub
    # Load the real module before pretending to be Windows.
    import huggingface_hub._snapshot_download  # noqa: F401
    from services import endpoint_race, hf_auth, hf_revisions  # noqa: F401
    from utils import hf_progress  # noqa: F401

    spec = dataclasses.replace(
        _spec(), weights_repo_id="Example/Weights", weights_manifest=(("w.bin", 1),),
    )
    calls = []

    def download(**kwargs):
        from pathlib import Path

        calls.append(1)
        if len(calls) == 1:
            raise PermissionError("[WinError 32] file in use")
        (Path(kwargs["local_dir"]) / "w.bin").write_bytes(b"x")

    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    monkeypatch.setattr(endpoint_race, "reselect_after_failure", lambda *a: False)
    monkeypatch.setattr(endpoint_race, "effective_endpoint", lambda: None)
    monkeypatch.setattr("services.token_resolver.resolve", lambda: None)

    si._step_fetch_weights(spec, si._new_job(spec.engine_id))

    assert len(calls) == 2


# ── a failed in-place repair of a working engine ──


class _AppClosed(BaseException):
    """Stands for the process ending: no job bookkeeping runs after it."""


def _installed(monkeypatch):
    """A managed engine the runtime accepts: venv, one package, marker."""
    spec = _spec()
    monkeypatch.setitem(si.SPECS, spec.engine_id, spec)
    checkout = si.managed_checkout(spec)
    py = si._venv_python(checkout / ".venv")
    py.parent.mkdir(parents=True)
    py.write_text("")
    package = checkout / ".venv" / "lib" / "pkg.py"
    package.parent.mkdir(exist_ok=True)
    package.write_text("old")
    (checkout / si._INSTALL_COMPLETE_MARKER).write_text("fake_side\n")
    monkeypatch.setenv(spec.env_var, str(checkout))
    assert si.engine_venv_python(spec.env_var) == py
    return spec, package


def _repair_fails(monkeypatch, spec, action=None):
    _runner(monkeypatch, [(1, "No solution found", action)])
    job = si._new_job(spec.engine_id)
    with pytest.raises(si._StepError):
        si._step_install_deps(spec, job)
    return job


def test_repair_failing_before_any_change_keeps_the_engine(monkeypatch):
    spec, _ = _installed(monkeypatch)

    job = _repair_fails(monkeypatch, spec)

    assert si.engine_venv_python(spec.env_var) is not None
    assert any("still usable" in line for line in job["log"])


def test_repair_failing_halfway_leaves_the_engine_incomplete(monkeypatch):
    spec, package = _installed(monkeypatch)

    _repair_fails(monkeypatch, spec, package.unlink)

    assert si.engine_venv_python(spec.env_var) is None
    assert not (si.managed_checkout(spec) / si._PREVIOUS_MARKER).exists()


@pytest.mark.parametrize("changed", [False, True], ids=["untouched", "half-changed"])
def test_app_closed_mid_repair(monkeypatch, changed):
    spec, package = _installed(monkeypatch)
    checkout = si.managed_checkout(spec)

    # What is left on disk when the process dies inside the dependency step.
    def die(job, argv, env):
        if changed:
            package.write_text("half")
        raise _AppClosed

    monkeypatch.setattr(si, "_run_uv_install", die)
    with monkeypatch.context() as gone:
        gone.setattr(si, "_restore_marker", lambda checkout: False)
        with pytest.raises(_AppClosed):
            si._step_install_deps(spec, si._new_job(spec.engine_id))
    assert not (checkout / si._INSTALL_COMPLETE_MARKER).exists()

    # Next launch.
    assert (si.engine_venv_python(spec.env_var) is None) is changed


def test_running_repair_is_not_restored_under_it(monkeypatch):
    spec, _ = _installed(monkeypatch)
    job = si._new_job(spec.engine_id)
    monkeypatch.setitem(si._jobs, spec.engine_id, job)
    seen = []
    monkeypatch.setattr(
        si, "_run_uv_install",
        lambda *a: seen.append(si.engine_venv_python(spec.env_var)) or 0,
    )

    si._step_install_deps(spec, job)

    assert seen == [None]


def test_rebuilt_venv_never_gets_the_old_marker_back(monkeypatch):
    spec, _ = _installed(monkeypatch)
    checkout = si.managed_checkout(spec)
    si._venv_python(checkout / ".venv").unlink()
    _uv_venv(monkeypatch, checkout / ".venv")
    si._step_create_venv(spec, si._new_job(spec.engine_id))

    _repair_fails(monkeypatch, spec)

    assert si.engine_venv_python(spec.env_var) is None


def test_failed_smoke_check_voids_the_old_marker(monkeypatch):
    spec, _ = _installed(monkeypatch)
    monkeypatch.setattr(si, "_run_uv_install", lambda *a: 0)
    si._step_install_deps(spec, si._new_job(spec.engine_id))
    monkeypatch.setattr(si.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1, stderr=b"boom"))

    with pytest.raises(si._StepError):
        si._step_verify(spec, si._new_job(spec.engine_id))

    assert si.engine_venv_python(spec.env_var) is None


# ── Engine sources with a pinned digest and a second server ─────────────

_COMMIT = "c" * 40
_PINNED = f"https://github.com/example/fake/archive/{_COMMIT}.tar.gz"


@pytest.fixture
def pinned(monkeypatch):
    """The fake source is a reviewed one; returns its URL here and on the proxy."""
    with tarfile.open(fileobj=io.BytesIO(_tarball()), mode="r:gz") as tf:
        monkeypatch.setitem(si._SOURCE_DIGESTS, _COMMIT, si._archive_digest(tf))
    return _PINNED, si._GITHUB_PROXY + _PINNED


def _download_pinned(tmp_path):
    si._download_and_extract(
        si._new_job("fake-side"), _PINNED, tmp_path / "out", tmp_path, "OMNIVOICE_FAKE_SIDE_DIR")


def _other_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("fake-main/pyproject.toml")
        data = b"[project]\nname='not-reviewed'\n"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize("first", [
    httpx.ConnectError("refused"), 503, 403, 451, _tarball()[:20], _other_tarball(),
], ids=["blocked", "server-error", "forbidden", "legal-block", "truncated", "block-page"])
def test_a_reviewed_source_comes_from_the_second_server(monkeypatch, tmp_path, pinned, first):
    calls = _stream(monkeypatch, [first, _tarball()])
    _download_pinned(tmp_path)
    assert calls == list(pinned)
    assert (tmp_path / "out" / "pyproject.toml").is_file()


def test_a_changed_source_is_never_installed(monkeypatch, tmp_path, pinned):
    calls = _stream(monkeypatch, [_other_tarball()])
    with pytest.raises(si._StepError, match="do not match the reviewed version"):
        _download_pinned(tmp_path)
    assert calls == list(pinned)  # asking again would not change the answer
    assert not (tmp_path / "out").exists()


def _bad_checksum_tarball() -> bytes:
    # One header and one data block, no end mark: tarfile reads on to gzip's checksum.
    data = bytearray(gzip.compress(gzip.decompress(_tarball())[:1024]))
    data[-8] ^= 0xFF
    return bytes(data)


def _scattered_tarball() -> bytes:
    """The reviewed files, one of them outside the folder that gets installed."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(_tarball()), mode="r:gz") as src, \
            tarfile.open(fileobj=buf, mode="w:gz") as out:
        members = [m for m in src.getmembers() if m.isreg()]
        for i, member in enumerate(members):
            data = src.extractfile(member)
            if i == 0:
                member.name = "./" + member.name.partition("/")[2]
            out.addfile(member, data)
    return buf.getvalue()


@pytest.mark.parametrize("first", [_bad_checksum_tarball(), _scattered_tarball()],
                         ids=["bad-checksum", "scattered"])
def test_a_corrupt_or_rearranged_archive_moves_on(monkeypatch, tmp_path, pinned, first):
    calls = _stream(monkeypatch, [first, _tarball()])
    _download_pinned(tmp_path)
    assert calls == list(pinned)


def test_a_source_that_never_ends_is_cut_off(monkeypatch, tmp_path, pinned):
    monkeypatch.setattr(si, "_SOURCE_MAX_BYTES", len(_tarball()))
    # Padding gzip ignores: without the limit this answer would be accepted.
    calls = _stream(monkeypatch, [_tarball() + b"\0" * 512, _tarball()])
    _download_pinned(tmp_path)
    assert calls == list(pinned)


def test_a_crawling_source_is_left_for_the_second_server(monkeypatch, tmp_path, pinned):
    clock = iter(range(0, 100_000, si._SOURCE_IDLE_S + 1))
    monkeypatch.setattr(si, "time", types.SimpleNamespace(
        monotonic=lambda: next(clock), sleep=lambda _s: None, time=time.time))
    calls = _stream(monkeypatch, [_tarball()])
    # Every server crawls: the last round takes what it gets instead of failing.
    _download_pinned(tmp_path)
    assert calls == [*pinned, *pinned, pinned[0]]


def test_a_reviewed_source_needs_no_git(monkeypatch, tmp_path, pinned):
    spec = dataclasses.replace(_spec(), tarball_url=_PINNED, repo_url="https://github.com/example/fake.git")
    monkeypatch.setattr(si, "_run_logged", lambda *_a, **_k: pytest.fail("ran git"))
    monkeypatch.setattr(si.shutil, "which", lambda _name: "/usr/bin/git")
    _stream(monkeypatch, [_tarball()])
    job = si._new_job(spec.engine_id)
    si._step_fetch_source(spec, job)
    assert si._job_step(job, "fetch_source")["detail"] == "source tarball"


@pytest.mark.parametrize("answer", [
    _tarball()[:20], b"not an archive", httpx.ConnectError("refused"), _other_tarball(),
], ids=["truncated", "not-an-archive", "blocked", "wrong-files"])
def test_git_is_tried_when_no_server_delivers_the_archive(monkeypatch, pinned, answer):
    spec = dataclasses.replace(_spec(), tarball_url=_PINNED, repo_url="https://github.com/example/fake.git")
    _stream(monkeypatch, [answer])
    monkeypatch.setattr(si.shutil, "which", lambda _name: "/usr/bin/git")

    def git(_job, argv, **_kw):
        si.managed_checkout(spec).mkdir(parents=True, exist_ok=True)
        (si.managed_checkout(spec) / "pyproject.toml").write_text("[project]\n")
        return 0

    monkeypatch.setattr(si, "_run_logged", git)
    job = si._new_job(spec.engine_id)
    si._step_fetch_source(spec, job)
    assert si._job_step(job, "fetch_source")["detail"] == "git clone"


def test_an_unreviewed_source_has_no_second_server(monkeypatch, tmp_path):
    calls = _stream(monkeypatch, [httpx.ConnectError("refused")])
    with pytest.raises(si._StepError):
        _download(tmp_path)
    assert set(calls) == {"https://github.com/example/a.tar.gz"}


def test_every_engine_source_has_a_pinned_digest():
    urls = [spec.tarball_url for spec in si.SPECS.values() if spec.tarball_url]
    urls += [extra.tarball_url for spec in si.SPECS.values() for extra in spec.extra_sources]
    assert urls
    assert [url for url in urls if not si._source_digest(url)] == []
