"""ModelScope steps in only after both Hugging Face addresses failed, and only
with the exact files of the pinned revision."""
import hashlib
import json

import pytest

from services import endpoint_race, hf_revisions, modelscope_source as ms, segmented_download, watermark
from test_download_install_integrity import _install, install_origin  # noqa: F401
from test_download_blob_integrity import CONTENT, GIT_BLOB_OID

SHA = hashlib.sha256(CONTENT).hexdigest()
MIRROR = endpoint_race.COMMUNITY_MIRROR


@pytest.fixture
def blocked(install_origin, monkeypatch, tmp_path):  # noqa: F811
    """Both Hugging Face addresses refuse; ``asked`` records who was tried."""
    import huggingface_hub

    state = install_origin
    state.asked = []

    def refused(**kwargs):
        if not kwargs.get("dry_run"):
            state.asked.append(kwargs.get("endpoint") or endpoint_race.CANONICAL_ENDPOINT)
        raise ConnectionError("Failed to establish a new connection: connection refused")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", refused)
    monkeypatch.setattr(state.download, "_segmented_enabled", lambda: False)
    monkeypatch.setattr(state.download, "_sleep_unless_cancelled", lambda *_a: None)
    monkeypatch.setattr(endpoint_race, "reselect_after_failure", lambda *_a: False)
    monkeypatch.setattr(endpoint_race, "mode", lambda: "auto")
    monkeypatch.setattr(ms, "_RETRY_PAUSE_S", 0)
    monkeypatch.setattr(ms, "hub_blocked", lambda: False)  # answers a probe, never a download
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        monkeypatch.delenv(key, raising=False)
    listed = tmp_path / "files.json"
    listed.write_text(json.dumps({state.repo: {
        "revision": state.revision, "files": {"config.json": [len(CONTENT), GIT_BLOB_OID, SHA]}}}), encoding="utf-8")
    monkeypatch.setattr(ms, "FILES_PATH", listed)
    state.good = True
    return state


def test_a_model_installs_when_both_hugging_face_addresses_are_blocked(blocked):
    _install(blocked)
    assert set(blocked.asked) == {endpoint_race.CANONICAL_ENDPOINT, MIRROR}
    assert blocked.requested and all(
        u.startswith(f"https://modelscope.cn/models/{blocked.repo}/resolve/master/") for u in blocked.requested)
    # Where a Hugging Face download puts it, under the name it would have.
    assert (blocked.snapshot / "config.json").read_bytes() == CONTENT
    assert (blocked.repo_dir / "blobs" / GIT_BLOB_OID).exists()
    assert (blocked.repo_dir / "refs" / "main").read_text(encoding="utf-8") == blocked.revision
    assert not (blocked.repo_dir / hf_revisions.INSTALL_PENDING_MARKER).exists()
    assert any(e.get("phase") == "install_done" for e in blocked.events)


def test_no_minutes_are_spent_on_addresses_that_do_not_answer(blocked, monkeypatch):
    monkeypatch.setattr(ms, "hub_blocked", lambda: True)
    _install(blocked)
    assert blocked.asked == []  # the failed file listing was the one try
    assert any(e.get("phase") == "install_done" for e in blocked.events)


@pytest.mark.parametrize("last_check_reached_one", [False, True])
def test_a_line_known_to_be_blocked_skips_the_slow_file_listing(blocked, monkeypatch, last_check_reached_one):
    import huggingface_hub

    refused, listings = huggingface_hub.snapshot_download, []

    def listing(**kwargs):
        listings.append(bool(kwargs.get("dry_run")))
        return refused(**kwargs)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", listing)
    monkeypatch.setattr(ms, "hub_blocked", lambda: True)
    monkeypatch.setattr(endpoint_race, "cached_decision", lambda: {
        "endpoint": endpoint_race.CANONICAL_ENDPOINT, "reachable": last_check_reached_one, "checked_at": 1.0})
    _install(blocked)
    assert listings == ([True] if last_check_reached_one else [])
    assert any(e.get("phase") == "install_done" for e in blocked.events)


@pytest.mark.parametrize(("up", "blocked_"), [((), True), ((MIRROR,), False), ((ms.HUB_HOSTS[0],), False)])
def test_blocked_means_neither_address_answers(monkeypatch, up, blocked_):
    assert ms.HUB_HOSTS == (endpoint_race.CANONICAL_ENDPOINT, MIRROR)
    monkeypatch.setattr(endpoint_race, "probe_endpoint",
                        lambda e: endpoint_race.ProbeResult(endpoint=e, reachable=e in up))
    assert ms.hub_blocked() is blocked_


def test_the_mirror_is_used_before_modelscope(blocked, monkeypatch):
    import huggingface_hub

    refused = huggingface_hub.snapshot_download

    def only_mirror(**kwargs):
        if kwargs.get("endpoint") != MIRROR:
            return refused(**kwargs)
        assert not kwargs.get("token")
        blocked.snapshot.mkdir(parents=True, exist_ok=True)
        (blocked.snapshot / "config.json").write_bytes(CONTENT)
        return str(blocked.snapshot)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", only_mirror)
    _install(blocked)
    assert any(e.get("phase") == "install_done" for e in blocked.events)
    assert blocked.requested == []


def test_hugging_face_itself_is_asked_when_the_mirror_is_the_default(blocked, monkeypatch):
    # The automatic pick makes the mirror huggingface_hub's own default, so an
    # unnamed endpoint would only ask the mirror again.
    monkeypatch.setattr(blocked.download, "_download_endpoint", lambda **_kw: MIRROR)
    named = []
    import huggingface_hub

    refused = huggingface_hub.snapshot_download

    def spy(**kwargs):
        named.append(kwargs.get("endpoint"))
        return refused(**kwargs)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", spy)
    _install(blocked)
    assert set(named) == {MIRROR, endpoint_race.CANONICAL_ENDPOINT}


def test_a_model_that_does_not_fit_is_not_started(blocked, monkeypatch):
    asked = []
    monkeypatch.setattr(blocked.download, "disk_space_error", lambda size: asked.append(size) or "too small")
    _install(blocked)
    assert asked == [len(CONTENT)] and blocked.requested == []
    assert blocked.download._install_failures[blocked.repo]["docs_topic"] == "DISK_SPACE_LOW"


def test_progress_counts_the_kept_half_of_a_file(blocked, monkeypatch):
    totals = []
    start = blocked.download.download_aggregator.start
    monkeypatch.setattr(blocked.download.download_aggregator, "start",
                        lambda *a, **k: totals.append(k.get("total_bytes")) or start(*a, **k))
    blobs = blocked.repo_dir / "blobs"
    blobs.mkdir(parents=True)
    part = blobs / f"{GIT_BLOB_OID}.part"
    part.write_bytes(CONTENT[:16] + b"x" * (len(CONTENT) - 16))
    segmented_download._save_done(str(part), len(CONTENT), {(0, 15)})
    credited = []
    monkeypatch.setattr(blocked.download.download_aggregator, "reset_bytes",
                        lambda _repo, _file, kept, **_k: credited.append(kept))
    _install(blocked)
    assert credited == [16]
    assert totals[-1] == len(CONTENT)
    assert (0, 15) not in blocked.gets and blocked.gets


def test_damaged_files_from_the_mirror_end_the_install(blocked, monkeypatch):
    import huggingface_hub

    refused = huggingface_hub.snapshot_download

    def damaged(**kwargs):
        if kwargs.get("endpoint") != MIRROR or kwargs.get("dry_run"):
            return refused(**kwargs)
        raise blocked.download.DownloadIntegrityError("sha256 mismatch")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", damaged)
    _install(blocked)
    assert blocked.requested == []
    assert "sha256 mismatch" in blocked.download._install_failures[blocked.repo]["error"]


def test_only_missing_bytes_count_against_the_disk(tmp_path):
    files = [ms.ModelFile("a", 100, "done", "x"), ms.ModelFile("b", 10_000, "half", "x"),
             ms.ModelFile("c", 7, "new", "x")]
    (tmp_path / "done").write_bytes(b"x" * 100)
    (tmp_path / "half.part").write_bytes(b"x" * 4096)
    assert ms.bytes_to_fetch(files, str(tmp_path)) == 10_000 - 4096 + 7


def test_other_content_is_refused_and_hugging_faces_error_is_shown(blocked):
    blocked.good = False
    _install(blocked)
    assert blocked.requested
    assert not (blocked.repo_dir / "blobs" / GIT_BLOB_OID).exists()
    assert "connection refused" in blocked.download._install_failures[blocked.repo]["error"]


@pytest.mark.parametrize("reason", ["chosen endpoint", "offline", "not listed", "other revision", "gated"])
def test_modelscope_is_never_asked(blocked, monkeypatch, reason):
    if reason == "chosen endpoint":
        monkeypatch.setattr(endpoint_race, "mode", lambda: "manual")
    elif reason == "offline":
        monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    elif reason == "gated":
        blocked.download.KNOWN_MODELS[0]["gated"] = True
        monkeypatch.setattr(blocked.download, "_is_gated", lambda *_a, **_k: True, raising=False)
    else:
        listed = json.loads(ms.FILES_PATH.read_text(encoding="utf-8"))
        if reason == "not listed":
            listed = {}
        else:
            listed[blocked.repo]["revision"] = "d" * 40
        ms.FILES_PATH.write_text(json.dumps(listed), encoding="utf-8")
    _install(blocked)
    assert blocked.requested == []
    if reason in {"chosen endpoint", "gated"}:
        assert MIRROR not in blocked.asked
    assert blocked.download._install_failures


def test_a_settled_answer_does_not_look_elsewhere(blocked, monkeypatch):
    import huggingface_hub

    def corrupt(**kwargs):
        blocked.asked.append(kwargs.get("endpoint"))
        raise ValueError("a bug, not the network")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", corrupt)
    _install(blocked)
    assert blocked.requested == [] and MIRROR not in blocked.asked


def test_files_can_be_limited_to_the_ones_an_entry_needs(monkeypatch, tmp_path):
    listed = tmp_path / "f.json"
    facts = [1, "a" * 40, "b" * 64]
    listed.write_text(json.dumps({"a/b": {"revision": "r", "files": {
        "x.bin": facts, "voices/af.pt": facts, "config.json": facts}}}), encoding="utf-8")
    monkeypatch.setattr(ms, "FILES_PATH", listed)
    names = lambda patterns: {f.path for f in ms.files_for("a/b", "r", patterns)}  # noqa: E731
    assert names(None) == {"x.bin", "voices/af.pt", "config.json"}
    assert names(["*.json", "voices/"]) == {"voices/af.pt", "config.json"}


def test_a_partly_listed_model_never_passes_for_the_whole(monkeypatch, tmp_path):
    listed = tmp_path / "f.json"
    listed.write_text(json.dumps({"a/b": {"revision": "r", "only": ["x.bin", "*.json"], "files": {
        "x.bin": [1, "a" * 40, "b" * 64], "config.json": [1, "a" * 40, "b" * 64]}}}), encoding="utf-8")
    monkeypatch.setattr(ms, "FILES_PATH", listed)
    names = lambda patterns: {f.path for f in ms.files_for("a/b", "r", patterns)}  # noqa: E731
    assert names(["x.bin"]) == {"x.bin"} and names(["x.bin", "*.json"]) == {"x.bin", "config.json"}
    assert names(None) == names(["x.bin", "y.bin"]) == names(["*"]) == set()


def test_the_catalogue_shows_what_it_downloads():
    """Whole repositories hold formats the app never loads: Whisper large-v3 said
    3.1 GB and fetched 24.7."""
    from services.model_catalogue import KNOWN_MODELS
    from services.sherpa_dictation import _MODELS

    checked = 0
    for model in KNOWN_MODELS:
        files = ms.files_for(model["repo_id"], hf_revisions.revision_for(model["repo_id"]), model.get("allow_patterns"))
        if files and not model.get("dependencies"):
            checked += 1
            size = sum(f.size for f in files) / 1e9
            assert abs(size - model["size_gb"]) < 0.05 + 0.3 * model["size_gb"], (model["repo_id"], round(size, 2))
    assert checked > 25
    # What live dictation loads, and nothing else.
    entries = {m["repo_id"]: m for m in KNOWN_MODELS}
    small = [s for s in _MODELS.values() if s.repo_id.startswith("csukuangfj/") and s.repo_id in entries]
    assert len(small) >= 5
    for spec in small:
        assert set(entries[spec.repo_id]["allow_patterns"]) == set(spec.files.values()), spec.repo_id


def test_the_committed_list_matches_the_pinned_revisions():
    listed = json.loads(ms.FILES_PATH.read_text(encoding="utf-8"))
    assert {"k2-fsa/OmniVoice", "openbmb/VoxCPM2", "Systran/faster-whisper-large-v3"} <= set(listed)
    from engines.supertonic3 import constants as supertonic

    # Not catalogue models.
    pins = {watermark.AUDIOSEAL_REPO: watermark.AUDIOSEAL_REVISION,
            supertonic.MODEL_REPO_ID: supertonic.PINNED_REVISION_SHA}
    for repo, entry in listed.items():
        assert entry["revision"] == (pins.get(repo) or hf_revisions.revision_for(repo)), (
            f"{repo}: run scripts/export_model_files.py {repo}")
        for path, (size, etag, sha256) in entry["files"].items():
            assert size >= 0 and len(etag) in (40, 64) and len(sha256) == 64
            assert not path.startswith("/") and ".." not in path.split("/")


def test_a_cancel_also_stops_before_a_file_written_from_its_hash(tmp_path):
    body = b"{}"
    digest = hashlib.sha256(body).hexdigest()
    # By name: another suite may re-import ``services``, and with it the class.
    with pytest.raises(Exception, match="") as stopped:
        ms.fetch("a/b", [ms.ModelFile("config.json", 2, digest, digest)],
                 lambda f: str(tmp_path / f.path), cancelled=lambda: True)
    assert type(stopped.value).__name__ == "DownloadCancelled"
    assert not list(tmp_path.iterdir())
