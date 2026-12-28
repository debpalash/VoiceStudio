"""Voice engines whose installer fetches the model itself: when Hugging Face
and its mirror are blocked, the listed files come from ModelScope."""
from __future__ import annotations

import hashlib
from dataclasses import replace

import huggingface_hub
import pytest

from services import endpoint_race, hf_revisions, modelscope_source as ms, segmented_download
from services import sidecar_install as si

HUB, MIRROR = ms.HUB_HOSTS
BIG, SMALL = b"weights" * 50, b"config"


def _file(path, body):
    digest = hashlib.sha256(body).hexdigest()
    return ms.ModelFile(path, len(body), digest, digest)


FILES = [_file("model.pt", BIG), _file("sub/config.yaml", SMALL), _file("config.json", b"{}")]
BODIES = {"model.pt": BIG, "sub/config.yaml": SMALL}


@pytest.fixture
def step(monkeypatch, tmp_path):
    spec = replace(si.SPECS["cosyvoice"], weights_subdir="w", weights_manifest=())
    job = si._new_job(spec.engine_id)
    si._job_step(job, "fetch_weights")["state"] = "running"
    seen = {"hub": [], "modelscope": [], "works": None, "blocked": True, "error": "Connection refused"}

    def hub(**kwargs):
        host = kwargs.get("endpoint") or HUB
        seen["hub"].append(host)
        if host != seen["works"]:
            raise OSError(seen["error"])
        for path, body in BODIES.items():
            (tmp_path / "w" / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / "w" / path).write_bytes(body)

    async def fetch(url, dest, *, expected_size, expected_etag, on_bytes, on_resume, cancel_check):
        path = url.split("/resolve/master/")[1]
        seen["modelscope"].append(path)
        if cancel_check():
            raise segmented_download.DownloadCancelled()
        with open(dest, "wb") as out:
            out.write(BODIES[path])
        on_bytes(expected_size)

    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(si, "managed_checkout", lambda _s: tmp_path)
    monkeypatch.setattr(si, "_weights_present", lambda *_a, **_k: False)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", hub)
    monkeypatch.setattr(hf_revisions, "fetch_revision_files", lambda **_k: [])
    monkeypatch.setattr(endpoint_race, "mode", lambda: "auto")
    monkeypatch.setattr(endpoint_race, "effective_endpoint", lambda: None)
    monkeypatch.setattr(endpoint_race, "reselect_after_failure", lambda *_a: False)
    monkeypatch.setattr(ms, "hub_blocked", lambda: seen["blocked"])
    monkeypatch.setattr(ms, "files_for", lambda *_a: FILES)
    monkeypatch.setattr(segmented_download, "segmented_download", fetch)
    return spec, job, seen, tmp_path / "w"


def test_the_files_come_from_modelscope_when_both_addresses_are_blocked(step):
    spec, job, seen, wdir = step
    si._step_fetch_weights(spec, job)
    assert seen["hub"] == [HUB]  # the probe saves the second long wait
    assert (wdir / "model.pt").read_bytes() == BIG
    assert (wdir / "sub/config.yaml").read_bytes() == SMALL
    assert (wdir / "config.json").read_bytes() == b"{}"  # known from its hash
    assert (wdir / si._WEIGHTS_COMPLETE_MARKER).is_file()
    assert 0 < job["weights_progress"]["pct"] <= 1


def test_the_other_hugging_face_address_is_tried_first(step, monkeypatch):
    spec, job, seen, _wdir = step
    seen.update(blocked=False, works=MIRROR)
    monkeypatch.setattr(si, "_weights_floor_ok", lambda *_a, **_k: True)  # tiny test files
    si._step_fetch_weights(spec, job)
    assert seen["hub"] == [HUB, MIRROR] and seen["modelscope"] == []


def test_files_already_there_are_kept_and_old_ones_replaced(step):
    spec, job, seen, wdir = step
    (wdir / "sub").mkdir(parents=True)
    (wdir / "model.pt").write_bytes(BIG)
    (wdir / "sub/config.yaml").write_bytes(b"older!")
    si._step_fetch_weights(spec, job)
    assert seen["modelscope"] == ["sub/config.yaml"]
    assert (wdir / "sub/config.yaml").read_bytes() == SMALL


@pytest.mark.parametrize("why", ["chosen server", "not a network error", "not listed"])
def test_modelscope_is_left_alone(step, monkeypatch, why):
    spec, job, seen, _wdir = step
    if why == "chosen server":
        monkeypatch.setattr(endpoint_race, "mode", lambda: "manual")
    elif why == "not listed":
        monkeypatch.setattr(ms, "files_for", lambda *_a: [])
    else:
        seen["error"] = "401 Client Error: Unauthorized"
    with pytest.raises(si._StepError):
        si._step_fetch_weights(spec, job)
    assert seen["modelscope"] == [] and seen["hub"] == [HUB]


def test_cancel_stops_it(step, monkeypatch):
    spec, job, _seen, wdir = step
    monkeypatch.setattr(ms, "hub_blocked", lambda: job["_cancel"].set() or True)
    with pytest.raises(si._InstallCancelled):
        si._step_fetch_weights(spec, job)
    assert not (wdir / "model.pt").exists()


def test_every_engine_weight_the_list_covers_matches_what_the_installer_asks_for():
    covered = {
        spec.weights_repo_id for spec in (*si.SPECS.values(), si._SFX_CUDA_SPEC, si._SFX_MLX_SPEC)
        if spec.weights_repo_id and ms.files_for(
            spec.weights_repo_id, spec.weights_revision or "", spec.weights_allow_patterns)
    }
    assert {"FunAudioLLM/Fun-CosyVoice3-0.5B-2512", "OpenMOSS-Team/MOSS-SoundEffect-v2.0",
            "mlx-community/MOSS-SoundEffect-v2.0-4bit"} <= covered


def test_an_account_with_another_name_there():
    assert ms.file_url("OpenMOSS-Team/X", "a b.pt") == "https://modelscope.cn/models/openmoss/X/resolve/master/a%20b.pt"
    assert ms.file_url("k2-fsa/OmniVoice", "a").startswith("https://modelscope.cn/models/k2-fsa/OmniVoice/")
