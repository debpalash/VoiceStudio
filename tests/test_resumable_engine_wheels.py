"""An engine install finishes on a line that drops before a big package is complete.

uv fetches a dropped file again from its first byte. These tests let the real uv
fail against a server that cuts every connection.
"""
from __future__ import annotations

import hashlib
import http.server
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile

import pytest

CUT = 1_500_000


@pytest.fixture(autouse=True)
def _roomy_disk(monkeypatch):
    """The free space of the machine running the tests must not decide them."""
    from services import sidecar_install

    monkeypatch.setattr(sidecar_install, "disk_free_bytes", lambda _path: 10**12)


@pytest.fixture
def si(monkeypatch, tmp_path):
    module = importlib.import_module("services.sidecar_install")
    monkeypatch.setattr(module, "get_engines_dir", lambda _data: str(tmp_path / "engines"))
    monkeypatch.setattr(module, "_RETRY_DELAY_S", 0)
    monkeypatch.setattr(importlib.import_module("services.pinned_download"), "_RETRY_PAUSE_S", 0)
    return module


def _wheel(name: str, size: int, requires: str = "") -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(f"{name}/__init__.py", "")
        z.writestr(f"{name}/data.bin", os.urandom(size))
        z.writestr(f"{name}-1.0.dist-info/METADATA",
                   f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{requires}")
        z.writestr(f"{name}-1.0.dist-info/WHEEL",
                   "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(f"{name}-1.0.dist-info/RECORD", "")
    return data.getvalue()


class _Index:
    """A package index whose connections end after ``CUT`` bytes."""

    def __init__(self, packages: dict, digests: dict | None = None):
        self.packages, self.served = packages, dict.fromkeys(packages, 0)
        digests = digests or {n: hashlib.sha256(d).hexdigest() for n, d in packages.items()}
        index = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_HEAD(self):
                self.do_GET(head=True)

            def do_GET(self, head=False):
                if not self.path.endswith(".whl"):
                    name = self.path.strip("/").rsplit("/", 1)[-1]
                    if name not in index.packages:
                        self.send_error(404)
                        return
                    page = (f'<a href="/files/{name}-1.0-py3-none-any.whl#sha256={digests[name]}">'
                            f"{name}-1.0-py3-none-any.whl</a>").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(page)))
                    self.end_headers()
                    self.wfile.write(page)
                    return
                name = self.path.rsplit("/", 1)[-1].split("-")[0]
                data = index.packages[name]
                start, end = 0, len(data) - 1
                wanted = self.headers.get("Range")
                if wanted:
                    first, last = wanted[6:].split("-")
                    start = int(first) if first else len(data) - int(last)
                    end = int(last) if first and last else end
                self.send_response(206 if wanted else 200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if wanted:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.end_headers()
                if head:
                    return
                part = data[start:min(end + 1, start + CUT)]
                index.served[name] += len(part)
                try:
                    self.wfile.write(part)
                except OSError:
                    pass  # the client left

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def serve(monkeypatch, si):
    """Start an index; the app reaches it as https://index.test."""
    started = []
    real = urllib.request.urlopen

    def start(packages, digests=None):
        index = _Index(packages, digests)
        started.append(index)

        def urlopen(request, *args, **kwargs):
            request.full_url = request.full_url.replace("https://index.test", index.url)
            response = real(request, *args, **kwargs)
            response.url = response.url.replace(index.url, "https://index.test")
            return response

        class Opener:
            open = staticmethod(urlopen)

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(importlib.import_module("services.resumable_wheels"), "_opener", Opener)
        monkeypatch.setattr(si, "_index_urls", lambda _argv, _env: ["https://index.test/simple"])
        return index

    yield start
    for index in started:
        index.server.shutdown()
        index.server.server_close()


def _install(si, index, tmp_path, *packages, **settings):
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not on PATH")
    venv = tmp_path / "venv"
    env = {**os.environ, "UV_CACHE_DIR": str(tmp_path / "cache"), "UV_NO_CONFIG": "1", "UV_HTTP_RETRIES": "0"}
    for key in ("UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX", "UV_EXTRA_INDEX_URL", "UV_FIND_LINKS", "UV_OFFLINE"):
        env.pop(key, None)
    env.update(settings)
    subprocess.run([uv, "venv", "--python", sys.executable, str(venv)], check=True, env=env, capture_output=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    job = si._new_job("fake-side")
    # In the environment it counts as the user's own mirror.
    source = [] if "UV_DEFAULT_INDEX" in settings else ["--index-url", f"{index.url}/simple"]
    rc = si._run_uv_install(
        job, [uv, "pip", "install", "--python", str(python), *source, *packages], env)
    return rc, job, python


def test_packages_bigger_than_any_connection_arrive(si, serve, tmp_path):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000, "Requires-Dist: otherbig\n"),
                   "otherbig": _wheel("otherbig", 4_000_000)})
    rc, job, python = _install(si, index, tmp_path, "bigpkg")
    assert rc == 0, "\n".join(job["log"])
    subprocess.run([str(python), "-c", "import bigpkg, otherbig"], check=True)
    # uv's own failed tries, then every byte once.
    assert index.served["bigpkg"] < len(index.packages["bigpkg"]) + 4 * CUT


def test_a_file_that_is_not_the_listed_one_is_never_installed(si, serve, tmp_path):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000)}, {"bigpkg": "0" * 64})
    rc, job, _python = _install(si, index, tmp_path, "bigpkg")
    assert rc != 0
    assert not list((tmp_path / "engines").rglob("*.whl"))


def test_the_next_install_goes_on_from_what_arrived(si, tmp_path, monkeypatch):
    rw = importlib.import_module("services.resumable_wheels")
    data = os.urandom(2000)
    wheel = rw.Wheel("https://index.test/a.whl", "a.whl", hashlib.sha256(data).hexdigest(), len(data))
    starts = []

    def fetch(_source, dest, size, _progress, *, patient):
        have = os.path.getsize(dest) if os.path.exists(dest) else 0
        starts.append(have)
        if len(starts) in (2, 3):
            raise OSError("line down")
        with open(dest, "ab") as f:
            f.write(data[have:900 if len(starts) == 1 else size])
        return have

    monkeypatch.setattr(rw.pinned_download, "_fetch", fetch)
    with pytest.raises((OSError, RuntimeError)):
        rw.fetch(wheel, tmp_path, lambda: None, lambda _share: None)
    rw.fetch(wheel, tmp_path, lambda: None, lambda _share: None)
    assert starts == [0, 900, 900, 900]
    assert (tmp_path / wheel.sha256[:16] / "a.whl").read_bytes() == data


def test_a_cancel_keeps_finished_packages_and_drops_the_unfinished_one(si, serve, tmp_path, monkeypatch):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000, "Requires-Dist: otherbig\n"),
                   "otherbig": _wheel("otherbig", 6_000_000)})
    rw = importlib.import_module("services.resumable_wheels")
    real, jobs, fetched = rw.fetch, [], []
    new_job = si._new_job
    monkeypatch.setattr(si, "_new_job", lambda engine: jobs.append(new_job(engine)) or jobs[-1])

    def fetch(wheel, folder, checkpoint, progress):
        if fetched:
            def progress(_share):
                jobs[0]["_cancel"].set()
        fetched.append(wheel.filename)
        return real(wheel, folder, checkpoint, progress)

    monkeypatch.setattr(rw, "fetch", fetch)
    with pytest.raises(si._InstallCancelled):
        _install(si, index, tmp_path, "bigpkg")
    left = [p.name for p in (tmp_path / "engines").rglob("*") if p.is_file() and p.suffix != ".lock"]
    assert left == fetched[:1]


def _response(body: bytes, kind: str, url: str):
    class Response(io.BytesIO):
        headers = {"Content-Type": kind, "Content-Length": "77"}

        def geturl(self):
            return url
    return Response(body)


def test_the_wheel_for_this_computer_and_python_is_chosen(monkeypatch):
    from packaging import tags

    rw = importlib.import_module("services.resumable_wheels")
    platform = next(tags.platform_tags())
    names = [f"torch-2.7.0%2Bcu128-cp312-cp312-{platform}.whl", f"torch-2.7.0%2Bcu128-cp311-cp311-{platform}.whl",
             f"torch-2.7.0%2Bcpu-cp311-cp311-{platform}.whl", "torch-2.7.0%2Bcu128-cp311-cp311-plan9_x86.whl"]
    page = "".join(f'<a href="https://files.test/{n}#sha256={str(i) * 64}">x</a>' for i, n in enumerate(names))
    monkeypatch.setattr(rw, "_open", lambda url, method="GET": _response(page.encode(), "text/html", url))
    wheel = rw.find_wheel("torch", "2.7.0+cu128", ["https://index.test/simple"], (3, 11))
    assert (wheel.sha256, wheel.size) == ("1" * 64, 77)
    assert wheel.filename == f"torch-2.7.0+cu128-cp311-cp311-{platform}.whl"


def test_pypis_own_listing_is_read(monkeypatch):
    rw = importlib.import_module("services.resumable_wheels")
    body = json.dumps({"files": [
        {"filename": "a-1.0.tar.gz", "url": "https://f.test/a-1.0.tar.gz", "hashes": {"sha256": "2" * 64}, "size": 5},
        {"filename": "a-1.0-py3-none-any.whl", "url": "https://f.test/a.whl", "hashes": {"sha256": "1" * 64}, "size": 9},
    ]}).encode()
    monkeypatch.setattr(rw, "_open", lambda url, method="GET": _response(
        body, "application/vnd.pypi.simple.v1+json", url))
    assert rw.find_wheel("a", "1.0", [rw.PYPI], (3, 11)) == rw.Wheel(
        "https://f.test/a.whl", "a-1.0-py3-none-any.whl", "1" * 64, 9)


@pytest.mark.parametrize("index", ["http://index.test/simple", "https://me:secret@index.test/simple"])
def test_an_index_this_cannot_ask_safely_is_left_to_uv(monkeypatch, index):
    rw = importlib.import_module("services.resumable_wheels")
    monkeypatch.setattr(rw, "_open", lambda *_a: pytest.fail("asked"))
    assert rw.find_wheel("a", "1.0", [index], (3, 11)) is None


def test_the_indexes_come_from_the_command_then_the_environment(si, monkeypatch):
    monkeypatch.undo()
    rw = importlib.import_module("services.resumable_wheels")
    argv = ["uv", "pip", "install", "--extra-index-url", "https://download.pytorch.org/whl/cu128", "x"]
    assert si._index_urls(argv, {}) == ["https://download.pytorch.org/whl/cu128", rw.PYPI]
    assert si._index_urls(["uv"], {"UV_INDEX": "m=https://a.test/s", "UV_INDEX_URL": "https://b.test/s"}) == [
        "https://a.test/s", "https://b.test/s"]


def test_a_server_that_only_trickles_is_given_up(monkeypatch, tmp_path):
    rw = importlib.import_module("services.resumable_wheels")
    clock = [0.0]
    monkeypatch.setattr(rw.time, "monotonic", lambda: clock[0])

    def download(_url, _dest, _sha, size, progress, *, checkpoint):
        checkpoint()
        for step in range(1000):
            clock[0] += 10
            progress(step / size)  # a tenth of a byte a second

    monkeypatch.setattr(rw.pinned_download, "download", download)
    with pytest.raises(OSError, match="next to nothing"):
        rw.fetch(rw.Wheel("https://a.test/a.whl", "a.whl", "1" * 64, 10**6), tmp_path, lambda: None, lambda _s: None)


def test_mirror_users_get_it_after_pypi_dropped_too(si, serve, tmp_path, monkeypatch):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000)})
    chosen, real = [], si._run_logged

    def run(job, argv, *, env, **kwargs):
        chosen.append(env.get("UV_DEFAULT_INDEX"))
        # The test index stands in for PyPI once the mirror is dropped.
        return real(job, argv, env={**env, "UV_DEFAULT_INDEX": f"{index.url}/simple"}, **kwargs)

    monkeypatch.setattr(si, "_run_logged", run)
    mirror = f"{index.url}/m/simple"
    rc, job, _python = _install(si, index, tmp_path, "bigpkg", UV_DEFAULT_INDEX=mirror)
    assert rc == 0, "\n".join(job["log"])
    # mirror, PyPI, the dry run, the run with the fetched file
    assert chosen == [mirror, None, None, None]
    assert any("from PyPI instead of 127.0.0.1" in line for line in job["log"])


def test_a_big_package_announced_long_ago_is_not_forgotten(si, tmp_path):
    script = tmp_path / "uv.py"
    script.write_text("print('Downloading torch (2.9GiB)')\n"
                      "for i in range(50): print(f'Downloading p{i} (1MiB)'); print(f' Downloaded p{i}')\n"
                      "raise SystemExit(1)\n", encoding="utf-8")
    job = si._new_job("fake-side")
    si._run_logged(job, [sys.executable, str(script)], timeout=60, stall_watch=si._UvStallWatch(None))
    assert "Downloading torch" not in "".join(job["_last_run_output"])
    assert list(job["_last_run_pending"]) == ["torch"]


def test_an_interrupted_listing_leaves_the_install_to_uv(monkeypatch):
    import http.client

    rw = importlib.import_module("services.resumable_wheels")

    def broken(_url, method="GET"):
        raise http.client.IncompleteRead(b"")

    monkeypatch.setattr(rw, "_open", broken)
    assert rw.find_wheel("a", "1.0", [rw.PYPI], (3, 11)) is None


@pytest.mark.parametrize("target", ["http://evil.test/simple/a/", "https://u:p@evil.test/simple/a/"])
def test_an_index_may_not_redirect_to_an_open_connection(target):
    rw = importlib.import_module("services.resumable_wheels")
    request = urllib.request.Request("https://index.test/simple/a/")
    with pytest.raises(ValueError, match="not plain https"):
        rw._SafeRedirects().redirect_request(request, None, 302, "Found", {}, target)
    assert any(isinstance(h, rw._SafeRedirects) for h in rw._opener().handlers)


def test_only_files_checked_in_this_run_are_offered(si, serve, tmp_path, monkeypatch):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000)})
    digest = hashlib.sha256(index.packages["bigpkg"]).hexdigest()
    folder = tmp_path / "engines" / "fake-side" / ".fetched-wheels"
    # Left by an earlier try: one damaged, one of a package not asked for now.
    for name, file in ((digest[:16], "bigpkg-1.0-py3-none-any.whl"), ("0" * 16, "other-1.0-py3-none-any.whl")):
        (folder / name).mkdir(parents=True)
        (folder / name / file).write_bytes(b"x" * len(index.packages["bigpkg"]))
    offered, real = [], si._run_logged

    def run(job, argv, **kwargs):
        offered.extend(v for flag, v in zip(argv, argv[1:]) if flag == "--find-links")
        return real(job, argv, **kwargs)

    monkeypatch.setattr(si, "_run_logged", run)
    rc, job, _python = _install(si, index, tmp_path, "bigpkg", UV_FIND_LINKS=str(tmp_path))
    assert rc == 0, "\n".join(job["log"])
    assert offered == [str(tmp_path), (folder / digest[:16]).resolve().as_uri()]
    assert hashlib.sha256((folder / digest[:16] / "bigpkg-1.0-py3-none-any.whl").read_bytes()).hexdigest() == digest


def test_an_engines_own_project_file_names_its_indexes(tmp_path):
    rw = importlib.import_module("services.resumable_wheels")
    (tmp_path / "pyproject.toml").write_text(
        '[[tool.uv.index]]\nname = "t"\nurl = "https://download.pytorch.org/whl/cu130"\n', encoding="utf-8")
    assert rw.project_indexes(["uv", "-e", f"{tmp_path}[gpu]"]) == ["https://download.pytorch.org/whl/cu130"]
    assert rw.project_indexes(["uv", "-e", str(tmp_path / "none"), "x"]) == []


def test_a_folder_that_cannot_be_made_leaves_the_install_to_uv(si, serve, tmp_path):
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000)})
    (tmp_path / "engines").mkdir()
    (tmp_path / "engines" / "fake-side").write_text("a file", encoding="utf-8")
    rc, job, _python = _install(si, index, tmp_path, "bigpkg")
    assert rc > 0
    assert any("could not be fetched either" in line for line in job["log"])
    assert any("retrying once" in line for line in job["log"])


def test_a_folder_name_with_a_comma_and_a_space_works(si, serve, tmp_path, monkeypatch):
    monkeypatch.setattr(si, "get_engines_dir", lambda _data: str(tmp_path / "my, engines"))
    index = serve({"bigpkg": _wheel("bigpkg", 6_000_000)})
    rc, job, _python = _install(si, index, tmp_path, "bigpkg")
    assert rc == 0, "\n".join(job["log"])


def test_a_full_disk_ends_the_install_without_trying_other_sources(si, monkeypatch, tmp_path):
    import errno

    spec = si.get_spec("supertonic3")
    rw = importlib.import_module("services.resumable_wheels")

    def run(job, argv, *, stall_watch=None, **_kwargs):
        job["_last_run_output"] = ["error decoding response body"]
        job["_last_run_pending"] = {"torch": "2GiB"}
        if "--dry-run" in argv:
            stall_watch.observe(" + torch==2.0")
            return 0
        return 1

    def full(*_args):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(si, "_run_logged", run)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(si, "_python_version", lambda _py: (3, 11))
    monkeypatch.setattr(si, "disk_free_bytes", lambda _p: 10**12)
    monkeypatch.setattr(rw, "find_wheel", lambda *_a: rw.Wheel("https://a.test/t.whl", "t.whl", "1" * 64, 9))
    monkeypatch.setattr(rw, "fetch", full)
    for other in ("_install_locked_packages", "_install_from_slow_source"):
        monkeypatch.setattr(si, other, lambda *_a: pytest.fail("tried another source"))
    si.managed_checkout(spec).mkdir(parents=True)
    with pytest.raises(si._StepError, match="no space left"):
        si._install_deps(spec, si._new_job("supertonic3"))


_GIB = 1024 ** 3


def _planned(si, monkeypatch, runs):
    """``_install_with_fetched_wheels`` after a drop; *runs* gives each uv run's (exit, output)."""
    calls = []

    def run(job, argv, *, stall_watch=None, **_kwargs):
        calls.append(argv)
        rc, line = runs[len(calls) - 1]
        job["_last_run_output"] = [line]
        job["_last_run_pending"] = {}
        if "--dry-run" in argv:
            stall_watch.observe(" + torch==2.0")
        return rc

    monkeypatch.setattr(si, "_run_logged", run)
    monkeypatch.setattr(si, "_python_version", lambda _py: (3, 11))
    job = si._new_job("fake-side")
    job["_last_run_output"] = ["error decoding response body"]
    job["_last_run_pending"] = {"torch": "2GiB"}
    return job, calls, lambda: si._install_with_fetched_wheels(job, ["uv", "--python", "py"], {})


@pytest.mark.parametrize("left, have", [("ready", 4 * _GIB), ("part", 3 * _GIB), ("none", 0)])
def test_space_is_asked_only_for_what_is_still_to_be_written(si, monkeypatch, tmp_path, left, have):
    rw = importlib.import_module("services.resumable_wheels")
    wheel = rw.Wheel("https://a.test/t.whl", "t.whl", "1" * 64, 4 * _GIB)
    folder = tmp_path / "engines" / "fake-side" / ".fetched-wheels"
    key = wheel.sha256[:16]
    path = {"ready": folder / key / "t.whl",
            "part": folder / ".parts" / key / f".unfinished-{key}"}.get(left)
    if path:
        path.parent.mkdir(parents=True)
        with open(path, "wb") as f:
            f.truncate(have)  # sparse: the size without the bytes
    assert rw.bytes_on_disk(wheel, folder) == have
    monkeypatch.setattr(rw, "find_wheel", lambda *_a: wheel)
    free = [2 * wheel.size + _GIB - have]
    monkeypatch.setattr(si, "disk_free_bytes", lambda _p: free[0])
    for short, asked in ((0, True), (1, False)):
        fetched = []
        monkeypatch.setattr(rw, "fetch", lambda *_a: fetched.append(1) or tmp_path)
        free[0] -= short
        _job, _calls, install = _planned(si, monkeypatch, [(0, ""), (0, "")])
        install()
        assert bool(fetched) is asked


def test_bytes_another_running_copy_is_writing_are_not_counted(tmp_path):
    from filelock import FileLock

    rw = importlib.import_module("services.resumable_wheels")
    wheel = rw.Wheel("https://a.test/t.whl", "t.whl", "1" * 64, 100)
    parts = tmp_path / ".parts" / wheel.sha256[:16]
    parts.mkdir(parents=True)
    part = rw.pinned_download.unfinished_path(parts, wheel.sha256)
    part.write_bytes(b"x" * 60)
    with FileLock(parts / f"{part.name}.lock"):
        assert rw.bytes_on_disk(wheel, tmp_path) == 0
    assert rw.bytes_on_disk(wheel, tmp_path) == 60


def test_an_unreadable_partial_file_counts_as_nothing(monkeypatch, tmp_path):
    rw = importlib.import_module("services.resumable_wheels")

    def denied(*_args, **_kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(type(tmp_path), "is_file", denied)
    assert rw.pinned_download.unfinished_bytes(tmp_path, "1" * 64) == 0


def test_a_damaged_finished_file_is_removed_before_it_is_fetched_again(monkeypatch, tmp_path):
    rw = importlib.import_module("services.resumable_wheels")
    wheel = rw.Wheel("https://a.test/a.whl", "a.whl", hashlib.sha256(b"good").hexdigest(), 4)
    ready = tmp_path / wheel.sha256[:16] / "a.whl"
    ready.parent.mkdir()
    ready.write_bytes(b"bad!")

    def download(_url, dest, *_args, **_kwargs):
        assert not ready.exists()  # its space counts as free
        with open(dest, "wb") as f:
            f.write(b"good")

    monkeypatch.setattr(rw.pinned_download, "download", download)
    rw.fetch(wheel, tmp_path, lambda: None, lambda _share: None)
    assert ready.read_bytes() == b"good"


FULL = "error: failed to write to file: No space left on device (os error 28)"


@pytest.mark.parametrize("runs", [
    [(2, FULL)],  # planning the fetch
    [(0, ""), (2, FULL)],  # installing with the fetched file
    [(0, ""), (1, "error decoding response body: No space left on device")],
], ids=["dry-run", "install", "install-that-also-looks-like-the-network"])
def test_a_disk_that_fills_up_during_the_fetch_path_is_reported(si, monkeypatch, tmp_path, runs):
    rw = importlib.import_module("services.resumable_wheels")
    monkeypatch.setattr(rw, "find_wheel", lambda *_a: rw.Wheel("https://a.test/t.whl", "t.whl", "1" * 64, 9))
    monkeypatch.setattr(rw, "fetch", lambda *_a: tmp_path)
    monkeypatch.setattr(si, "disk_free_bytes", lambda _p: 10**12)
    _job, calls, install = _planned(si, monkeypatch, runs)
    with pytest.raises(si._DiskFull, match="no space left"):
        install()
    assert len(calls) == len(runs)


@pytest.mark.parametrize("name", ["first-run", "checked-list"])
def test_a_full_disk_is_not_taken_for_an_unreachable_server(si, monkeypatch, name):
    spec = si.get_spec("supertonic3")
    locks = importlib.import_module("services.engine_package_locks")
    runs = []

    def run(job, argv, **_kwargs):
        runs.append(argv)
        # The first failure is the network in "checked-list", the disk otherwise.
        first = len(runs) <= 2 and name == "checked-list"
        job["_last_run_output"] = ["error sending request" if first else
                                   f"error sending request\n{FULL}"]
        return 1

    monkeypatch.setattr(si, "_run_logged", run)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    for key in si._UV_INDEX_ENV_VARS + ("UV_OFFLINE",):
        monkeypatch.delenv(key, raising=False)
    if name == "first-run":
        monkeypatch.setattr(si, "_install_locked_packages", lambda *_a: pytest.fail("switched source"))
    else:
        monkeypatch.setattr(locks, "mirror_install_steps", lambda *_a: [["a"], ["b"]])
        monkeypatch.setattr(si, "_owns_venv", lambda _c: True)
        monkeypatch.setattr(si, "_existing_venv_compatible", lambda *_a: True)
        monkeypatch.setattr(si, "_spec_rocm_torch_args", lambda _s: None)
    monkeypatch.setattr(si, "_install_from_slow_source", lambda *_a: pytest.fail("tried another source"))
    si.managed_checkout(spec).mkdir(parents=True)
    with pytest.raises(si._StepError, match="no space left"):
        si._install_deps(spec, si._new_job("supertonic3"))
    assert len(runs) == (1 if name == "first-run" else 3)
