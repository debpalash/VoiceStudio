"""GET /dub/stem/{job_id}/{stem}: separated audio for the timeline lanes (#4850)."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")


@pytest.fixture
def stems(tmp_path, monkeypatch):
    from api.routers import dub_export

    job_dir = tmp_path / "job-stems"
    job_dir.mkdir()
    for name in ("original.wav", "vocals.wav", "no_vocals.wav"):
        (job_dir / name).write_bytes(b"RIFF")
    job = {
        "audio_path": str(job_dir / "original.wav"),
        "vocals_path": str(job_dir / "vocals.wav"),
        "no_vocals_path": str(job_dir / "no_vocals.wav"),
    }
    monkeypatch.setattr(dub_export, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(dub_export, "_get_job", lambda jid: job if jid == "job-stems" else None)
    return dub_export, job


def test_serves_each_separated_stem(stems):
    module, _ = stems
    for stem, name in (("vocals", "vocals.wav"), ("background", "no_vocals.wav")):
        assert os.path.basename(module.dub_stem_audio("job-stems", stem).path) == name


def test_the_full_mix_is_not_passed_off_as_the_voice(stems):
    """Without separation vocals_path points at the mix itself."""
    from fastapi import HTTPException

    module, job = stems
    job.update(vocals_path=job["audio_path"], no_vocals_path=None)
    for stem in ("vocals", "background"):
        with pytest.raises(HTTPException) as exc:
            module.dub_stem_audio("job-stems", stem)
        assert exc.value.status_code == 404


@pytest.mark.parametrize("marker", ["skipped", "failed"])
def test_a_reused_copy_of_the_mix_is_not_the_voice(stems, marker):
    """Reusing an earlier job copies its mix to a separate vocals.wav."""
    from fastapi import HTTPException

    module, job = stems
    job.update(background_separation=marker, no_vocals_path=None)
    with pytest.raises(HTTPException) as exc:
        module.dub_stem_audio("job-stems", "vocals")
    assert exc.value.status_code == 404
    job["external_stems"] = True  # the user's own voice stem, without a background
    assert os.path.basename(module.dub_stem_audio("job-stems", "vocals").path) == "vocals.wav"


def test_unknown_job_and_outside_paths_are_refused(stems, tmp_path):
    from fastapi import HTTPException

    module, job = stems
    with pytest.raises(HTTPException) as missing:
        module.dub_stem_audio("nope", "vocals")
    assert missing.value.status_code == 404
    job["vocals_path"] = "/etc/hosts"
    with pytest.raises(HTTPException) as outside:
        module.dub_stem_audio("job-stems", "vocals")
    assert outside.value.status_code in (400, 404)
