"""An unstable connection must not throw away what a download already kept.

The segmented downloader checkpoints finished byte ranges, but every dropped
connection counted against the install's five attempts however far it had got,
and drops httpx words without a known signature ("Server disconnected ...")
handed over to snapshot_download at once. Either way the plain downloader
started from zero. A loopback server drops connections here; nothing is real.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import importlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import huggingface_hub
import pytest

REPO = "k2-fsa/OmniVoice"
FOLDER = "models--k2-fsa--OmniVoice"
COMMIT = "a" * 40
SEGMENT = 1024
CONTENT = bytes(range(256)) * 32  # eight segments
ETAG = hashlib.sha256(CONTENT).hexdigest()


class Origin:
    """Answers each range GET with ``script(n)``: ok, drop (half a body),
    hangup (no response at all), an HTTP status, or corrupt."""

    def __init__(self):
        self.script = lambda n: "ok"
        self.ranges: list[str] = []


@pytest.fixture
def origin(monkeypatch):
    monkeypatch.setenv("OMNIVOICE_ALLOW_PRIVATE_URL_IMPORTS", "1")
    state = Origin()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(CONTENT)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def do_GET(self):
            state.ranges.append(self.headers["Range"])
            start, end = map(int, self.headers["Range"].removeprefix("bytes=").split("-"))
            action = state.script(len(state.ranges))
            self.close_connection = True
            if action == "hangup":
                return
            if isinstance(action, int):
                self.send_response(action)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = CONTENT[start : end + 1]
            if action == "corrupt":
                body = bytes(len(body))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(CONTENT)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: len(body) // 2] if action == "drop" else body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    state.url = f"http://127.0.0.1:{server.server_port}/model.safetensors"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


@pytest.fixture
def install(monkeypatch, tmp_path, origin):
    """The real install worker and segmented downloader against ``origin``."""
    import huggingface_hub
    from huggingface_hub import constants, file_download
    from services import endpoint_race, hf_revisions, performance_profiles
    from services import segmented_download as segmented
    from services import token_resolver

    download = importlib.import_module("api.routers.setup.download")
    cache = tmp_path / "hub"
    cache.mkdir()
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(cache))
    monkeypatch.setattr(segmented, "_MIN_SEGMENT_BYTES", SEGMENT)
    monkeypatch.setattr(segmented, "_MAX_SEGMENT_BYTES", SEGMENT)
    # One connection keeps the order of requests, and so the script, exact.
    monkeypatch.setattr(
        segmented, "segmented_download",
        functools.partial(segmented.segmented_download, num_connections=1),
    )

    plain: list[str] = []

    def snapshot_download(**kwargs):
        if kwargs.get("dry_run"):
            return [SimpleNamespace(file_size=len(CONTENT), is_cached=False, will_download=True,
                                    filename="model.safetensors", commit_hash=COMMIT)]
        plain.append(kwargs["repo_id"])
        return str(cache)

    class Api:
        def __init__(self, **_kw):
            pass

        def repo_info(self, repo_id, repo_type=None, revision=None, files_metadata=False):
            return SimpleNamespace(
                sha=revision, siblings=[SimpleNamespace(
                    rfilename="model.safetensors", lfs=SimpleNamespace(sha256=ETAG), blob_id="0" * 40)],
            )

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot_download)
    monkeypatch.setattr(huggingface_hub, "HfApi", Api)
    monkeypatch.setattr(
        file_download, "get_hf_file_metadata",
        lambda url, **_kw: SimpleNamespace(etag=ETAG, location=origin.url, size=len(CONTENT)),
    )
    monkeypatch.setattr(token_resolver, "resolve", lambda *a, **k: None)
    monkeypatch.setattr(endpoint_race, "reselect_after_failure", lambda *a, **k: False)
    monkeypatch.setattr(download, "_download_endpoint", lambda **_k: None)
    monkeypatch.setattr(download, "_segmented_enabled", lambda: True)
    monkeypatch.setattr(download, "_xet_active", lambda: False)
    monkeypatch.setattr(download, "revision_for", lambda *a, **k: COMMIT)
    monkeypatch.setattr(download, "disk_space_error", lambda *a, **k: None)
    monkeypatch.setattr(download, "_validate_snapshot_has_weights", lambda *a, **k: None)
    monkeypatch.setattr(hf_revisions, "settle_install_pending", lambda *a, **k: "complete")
    monkeypatch.setattr(hf_revisions, "remember_revision", lambda *a, **k: None)
    monkeypatch.setattr(performance_profiles, "reconcile_active_profile", lambda *a, **k: None)
    sleep = download._sleep_unless_cancelled
    monkeypatch.setattr(download, "_sleep_unless_cancelled", lambda repo, _s: sleep(repo, 0))

    def run():
        from utils import hf_progress

        events = []
        listener = hf_progress.register_listener(events.append)

        async def drive():
            await download.install_model(download.InstallModelRequest(repo_id=REPO))
            await asyncio.gather(*(t for t in asyncio.all_tasks() if t is not asyncio.current_task()))

        try:
            asyncio.run(drive())
        finally:
            hf_progress.unregister_listener(listener)
        return [e["phase"] for e in events if e.get("repo_id") == REPO]

    def reset():
        download._cancelled.discard(REPO)
        download._install_cooldowns.pop(REPO, None)
        download._install_failures.pop(REPO, None)

    reset()
    blobs = cache / FOLDER / "blobs"
    yield SimpleNamespace(run=run, plain=plain, blobs=blobs, module=download)
    reset()


def _names(blobs):
    return sorted(p.name for p in blobs.iterdir()) if blobs.exists() else []


@pytest.mark.parametrize("failure", ["drop", "hangup", 503])
def test_drops_after_new_bytes_resume_to_completion(install, origin, failure):
    # Every other request fails: seven failures, each after one new segment.
    origin.script = lambda n: "ok" if n % 2 else failure

    phases = install.run()

    assert "install_done" in phases
    assert install.plain == []
    assert (install.blobs / ETAG).read_bytes() == CONTENT
    assert _names(install.blobs) == [ETAG]
    # No finished segment was ever asked for twice.
    assert len(origin.ranges) == 15 and len(set(origin.ranges)) == 8


def test_no_progress_still_hands_over_after_the_same_attempts(install, origin):
    origin.script = lambda n: "drop"

    assert "install_done" in install.run()
    assert len(origin.ranges) == 4
    assert install.plain == [REPO]
    assert _names(install.blobs) == []  # nothing unreadable left behind


def test_progress_then_a_dead_connection_is_still_bounded(install, origin):
    origin.script = lambda n: "ok" if n <= 3 else "hangup"

    assert "install_done" in install.run()
    # 3 good, 1 uncounted drop, then the 4 counted segmented attempts.
    assert len(origin.ranges) == 8
    assert install.plain == [REPO]


def test_partials_and_their_progress_are_gone_before_the_plain_download(install, origin, monkeypatch):
    from utils import download_aggregator

    origin.script = lambda n: "ok" if n <= 3 else "hangup"
    monkeypatch.setattr(download_aggregator, "clear", lambda *a, **k: None, raising=False)
    fetch, seen = huggingface_hub.snapshot_download, []

    def plain_download(**kwargs):
        if not kwargs.get("dry_run"):
            done = download_aggregator._get(REPO, "local").snapshot()["bytes_done"]
            seen.append((_names(install.blobs), done))
        return fetch(**kwargs)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", plain_download)
    assert "install_done" in install.run()
    assert seen == [([], 0)]


def test_cancel_stops_at_once_after_an_uncounted_drop(install, origin):
    def script(n):
        if n == 2:
            install.module._cancelled.add(REPO)
            return "drop"
        return "ok"

    origin.script = script
    phases = install.run()

    assert "install_cancelled" in phases
    assert len(origin.ranges) == 2
    assert install.plain == []


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_settled_refusal_after_progress_hands_over_at_once(install, origin, status):
    origin.script = lambda n: "ok" if n == 1 else status

    install.run()

    assert len(origin.ranges) == 2
    assert install.plain == [REPO]


def test_a_checksum_mismatch_still_stops_the_install(install, origin):
    origin.script = lambda n: "corrupt"

    assert "install_error" in install.run()
    assert len(origin.ranges) == 8
    assert install.plain == []


def test_resumed_bytes_are_restated_and_new_ones_reported(tmp_path, origin, monkeypatch):
    from services import segmented_download as segmented

    monkeypatch.setattr(segmented, "_MIN_SEGMENT_BYTES", SEGMENT)
    monkeypatch.setattr(segmented, "_MAX_SEGMENT_BYTES", SEGMENT)
    destination = tmp_path / "model.bin"
    (tmp_path / "model.bin.part").write_bytes(CONTENT)
    done = [[i * SEGMENT, (i + 1) * SEGMENT - 1] for i in range(5)]
    (tmp_path / "model.bin.part.done").write_text(json.dumps({"size": len(CONTENT), "done": done}))
    resumed, kept = [], []

    asyncio.run(segmented.segmented_download(
        origin.url, str(destination), expected_etag=ETAG,
        on_resume=resumed.append, on_kept=kept.append,
    ))

    assert resumed == [5 * SEGMENT]
    assert kept == [SEGMENT] * 3
    assert destination.read_bytes() == CONTENT


def test_progress_is_restated_not_added_twice():
    from utils.download_aggregator import DownloadAggregator

    agg = DownloadAggregator(REPO, total_bytes=100)
    agg.add("f", 60)   # 40 checkpointed plus 20 of an unfinished range
    agg.reset("f", 40)
    agg.add("f", 30)
    assert agg.snapshot()["bytes_done"] == 70


@pytest.mark.parametrize("name,asked_again", [
    (ETAG, True),       # this revision resumes it
    ("b" * 64, False),  # a leftover of another revision is never reused
])
def test_a_full_disk_credits_only_partials_this_install_resumes(install, monkeypatch, name, asked_again):
    install.blobs.mkdir(parents=True)
    (install.blobs / f"{name}.part").write_bytes(CONTENT)
    asked: list[int] = []

    def refuse_the_full_size(needed):
        asked.append(needed)
        return "not enough space" if len(asked) == 1 else None

    monkeypatch.setattr(install.module, "disk_space_error", refuse_the_full_size)
    install.run()

    assert asked[0] == len(CONTENT)
    assert asked[1:] == ([1] if asked_again else [])


def _only_needs(monkeypatch, *patterns, shared=False):
    """The catalogue entry takes some files; the repository also has flax."""
    import huggingface_hub

    download = importlib.import_module("api.routers.setup.download")
    entry = {**download.catalogue_entry(REPO, download.KNOWN_MODELS), "allow_patterns": list(patterns)}
    monkeypatch.setattr(download, "catalogue_entry", lambda *_a, **_k: entry)
    monkeypatch.setattr(download, "shares_repo", lambda *_a, **_k: shared)
    listing = huggingface_hub.HfApi

    class WholeRepo(listing):
        def repo_info(self, *args, **kwargs):
            info = super().repo_info(*args, **kwargs)
            info.siblings.append(SimpleNamespace(
                rfilename="flax_model.msgpack", lfs=SimpleNamespace(sha256=FLAX), blob_id="0" * 40))
            return info

    monkeypatch.setattr(huggingface_hub, "HfApi", WholeRepo)


FLAX = "f" * 64


def test_a_full_disk_credits_no_leftover_of_a_file_no_longer_downloaded(install, monkeypatch):
    _only_needs(monkeypatch, "model.safetensors")
    install.blobs.mkdir(parents=True)
    (install.blobs / f"{FLAX}.part").write_bytes(CONTENT)
    asked: list[int] = []
    monkeypatch.setattr(install.module, "disk_space_error", lambda needed: asked.append(needed) or "not enough space")
    install.run()
    assert asked == [len(CONTENT)]


def test_a_full_disk_credits_no_leftover_beside_its_finished_file(install, monkeypatch):
    install.blobs.mkdir(parents=True)
    (install.blobs / ETAG).write_bytes(CONTENT)
    (install.blobs / f"{ETAG}.part").write_bytes(CONTENT)
    asked: list[int] = []
    monkeypatch.setattr(install.module, "disk_space_error", lambda needed: asked.append(needed) or "not enough space")
    install.run()
    assert asked == [len(CONTENT)]


def test_a_plain_download_leaves_partials_until_the_install_is_verified(install, monkeypatch):
    """It can return an unfinished snapshot; the partial is then still needed."""
    _only_needs(monkeypatch, "model.safetensors")
    monkeypatch.setattr(install.module, "_segmented_enabled", lambda: False)
    install.blobs.mkdir(parents=True)
    partial = install.blobs / f"{ETAG}.part"
    partial.write_bytes(CONTENT[:100])
    install.run()
    assert install.plain and partial.exists()


@pytest.mark.parametrize("shared", [False, True])
def test_leftovers_of_files_no_longer_downloaded_go_after_the_install(install, monkeypatch, shared):
    """They would take gigabytes and keep the finished model looking unfinished;
    in a repository several entries share they may be another one's."""
    _only_needs(monkeypatch, "model.safetensors", shared=shared)
    install.blobs.mkdir(parents=True)
    leftover = install.blobs / f"{FLAX}.part"
    leftover.write_bytes(CONTENT)
    assert install.run()[-1] == "install_done"
    assert (install.blobs / ETAG).read_bytes() == CONTENT
    assert leftover.exists() is shared
