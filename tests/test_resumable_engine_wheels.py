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

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(si, "_index_urls", lambda _argv, _env: ["https://index.test/simple"])
        return index

    yield start
    for index in started:
        index.server.shutdown()
        index.server.server_close()


def _install(si, index, tmp_path, *packages):
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not on PATH")
    venv = tmp_path / "venv"
    env = {**os.environ, "UV_CACHE_DIR": str(tmp_path / "cache"), "UV_NO_CONFIG": "1", "UV_HTTP_RETRIES": "0"}
    for key in ("UV_INDEX_URL", "UV_DEFAULT_INDEX", "UV_INDEX", "UV_EXTRA_INDEX_URL", "UV_FIND_LINKS", "UV_OFFLINE"):
        env.pop(key, None)
    subprocess.run([uv, "venv", "--python", sys.executable, str(venv)], check=True, env=env, capture_output=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    job = si._new_job("fake-side")
    rc = si._run_uv_install(
        job, [uv, "pip", "install", "--python", str(python), "--index-url", f"{index.url}/simple", *packages], env)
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
    assert (tmp_path / "a.whl").read_bytes() == data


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
        real(wheel, folder, checkpoint, progress)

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
    assert rw.index_order([rw.PYPI], "2.7.0+cu128")[-1] == "https://download.pytorch.org/whl/cu128"
    assert rw.index_order([rw.PYPI], "1.0") == [rw.PYPI]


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
