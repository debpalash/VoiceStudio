"""Per-line clip export choices survive regeneration, pruning and reopening."""
import asyncio
import io
import zipfile
from pathlib import Path


def test_selected_take_survives_new_generations_and_zip_uses_it(tmp_path, monkeypatch):
    from api.routers import dub_export
    from services import dub_clip_takes as takes

    output = tmp_path / "new.wav"
    job_dir = tmp_path / "project"
    job_dir.mkdir()
    job = {"segments_rev": 3, "language_code": "en", "seg_order": ["a", "b"],
           "segments": [{"id": c, "start": i, "end": i+1} for i, c in enumerate(("a", "b"))]}
    ids = []
    for i in range(7):
        output.write_bytes(f"take {i}".encode())
        token = f"{i:032x}"
        takes.record(str(job_dir), 3, "en", "a", token, str(output))
        if i == 1:
            takes.choose(str(job_dir), 3, "en", "a", token)
        output.unlink()  # generation publishes new immutable files
        ids.append(token)
    state = takes.choices(str(job_dir), 3, "en", "a")
    assert state["selected"] == ids[1]
    assert set(state["takes"]) == {ids[1], *ids[-4:]}
    assert takes.choices(str(job_dir), 4, "en", "a")["takes"] == []
    assert takes.choices(str(job_dir), 3, "fr", "a")["takes"] == []

    (job_dir / "seg_en_a.wav").write_bytes(b"latest a")
    (job_dir / "seg_en_b.wav").write_bytes(b"latest b")
    monkeypatch.setattr(dub_export, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(dub_export, "_get_job", lambda _id: job)
    async def export():
        result = await dub_export.dub_export_segments_zip("project", "en")
        archive = io.BytesIO()
        result._write_archive(archive)
        with zipfile.ZipFile(archive) as zipped:
            return [zipped.read(k) for k in zipped.namelist()]
    assert asyncio.run(export()) == [b"take 1", b"latest b"]
    takes.choose(str(job_dir), 3, "en", "a", None)
    assert asyncio.run(export()) == [b"latest a", b"latest b"]
    assert takes.choices(str(job_dir), 3, "en", "a")["takes"] == ids[-1:-5:-1]
    takes.record(str(job_dir), 4, "en", "a", ids[-1], str(job_dir / "seg_en_a.wav"))
    assert takes.choices(str(job_dir), 3, "en", "a")["takes"] == []


def test_picker_reads_audio_and_rejects_stale_selection(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import pytest
    from api.routers import dub_export as router
    from services import dub_clip_takes as takes

    job_dir = tmp_path / 'project'
    job_dir.mkdir()
    source = job_dir / 'source.wav'
    source.write_bytes(b'audio sample')
    token = "a" * 32
    job = {"segments_rev": 1}
    monkeypatch.setattr(router, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(router, "_get_job", lambda _: job)
    takes.record(str(job_dir), 1, "fr", "a", token, str(source))
    data = router.dub_clip_choices("project", "fr", "a")
    assert data["takes"] == [token]
    chosen = router.dub_choose_clip("project", "fr", "a", router.DubClipChoice(revision=1, take=token))
    assert chosen["selected"] == token
    assert router.dub_clip_audio("project", "fr", "a", token).path.read_bytes() == b'audio sample'
    with pytest.raises(HTTPException) as missing:
        router.dub_clip_audio("project", "en", "a", token)
    assert missing.value.status_code == 404
    job["segments_rev"] = 2
    with pytest.raises(HTTPException) as stale:
        router.dub_choose_clip("project", "fr", "a", router.DubClipChoice(revision=1, take=None))
    assert stale.value.status_code == 409


def test_invalid_selection_blocks_zip_but_allows_recovery(tmp_path, monkeypatch):
    import pytest
    from fastapi import HTTPException

    from api.routers import dub_export as router
    from services import dub_clip_takes as takes

    job_dir = tmp_path / "project"
    job_dir.mkdir()
    job = {"segments_rev": 1, "language_code": "en", "seg_order": ["a"],
           "segments": [{"id": "a", "start": 0, "end": 1}]}
    monkeypatch.setattr(router, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(router, "_get_job", lambda _: job)
    source = job_dir / "seg_en_a.wav"
    source.write_bytes(b"latest")
    ctx = (str(job_dir), 1, "en", "a")
    token = "a" * 32
    takes.record(*ctx, token, str(source))
    marker = takes.audio(*ctx, token).with_name("selected")
    for broken, replacement in [(b"truncated", token), (b"\xff", None), (b"b" * 32, token)]:
        marker.write_bytes(broken)
        data = router.dub_clip_choices("project", "en", "a")
        assert data["takes"] == [token]
        assert data["selected"] is not None  # Older pickers mark null as following latest.
        assert data["selection_unavailable"]
        assert marker.read_bytes() == broken
        with pytest.raises(HTTPException) as blocked:
            asyncio.run(router.dub_export_segments_zip("project", "en"))
        assert blocked.value.status_code == 409

        state = router.dub_choose_clip("project", "en", "a", router.DubClipChoice(
            revision=1, take=replacement))
        assert not state["selection_unavailable"]
        assert state["selected"] == replacement
        assert takes.selected_audio(*ctx) == (takes.audio(*ctx, token) if replacement else None)


def test_unreadable_marker_keeps_export_blocked_and_directory_contents_safe(tmp_path, monkeypatch):
    from pathlib import Path

    import pytest

    from services import dub_clip_takes as takes

    ctx = (str(tmp_path), 1, "en", "a")
    source = tmp_path / "take.wav"
    source.write_bytes(b"take")
    token = "a" * 32
    takes.record(*ctx, token, str(source))
    marker = takes.audio(*ctx, token).with_name("selected")
    marker.write_text(token, encoding="utf-8")
    with monkeypatch.context() as patch:
        def denied(*args, **kwargs):
            raise PermissionError

        patch.setattr(Path, "read_text", denied)
        assert takes.choices(*ctx)["selection_unavailable"]
        with pytest.raises(ValueError):
            takes.selected_audio(*ctx)
    marker.unlink()
    for choice in (token, None):
        marker.mkdir()
        (marker / "keep").write_text("preserve", encoding="utf-8")
        assert takes.choices(*ctx)["selection_unavailable"]
        with pytest.raises(ValueError):
            takes.selected_audio(*ctx)
        takes.choose(*ctx, choice)
        assert takes.choices(*ctx)["selected"] == choice
        assert not takes.choices(*ctx)["selection_unavailable"]
        marker.unlink(missing_ok=True)
    assert [p.read_text(encoding="utf-8") for p in marker.parent.rglob("keep")] == ["preserve"] * 2


def test_failed_replacement_restores_directory_marker(tmp_path, monkeypatch):
    import pytest

    from services import dub_clip_takes as takes

    ctx = (str(tmp_path), 1, "en", "a")
    source = tmp_path / "take.wav"
    source.write_bytes(b"take")
    token = "a" * 32
    takes.record(*ctx, token, str(source))
    marker = takes.audio(*ctx, token).with_name("selected")
    marker.mkdir()

    def fail_replace(src, dest):
        raise OSError("write failed")

    with monkeypatch.context() as patch:
        patch.setattr(takes.os, "replace", fail_replace)
        with pytest.raises(OSError, match="write failed"):
            takes.choose(*ctx, token)
    assert marker.is_dir()
    assert takes.choices(*ctx)["selection_unavailable"]


def test_zip_waits_for_a_choice_that_is_being_saved(tmp_path, monkeypatch):
    from api.routers import dub_export as router
    from services import dub_clip_takes as takes
    from services.dub_pipeline import _dub_jobs_lock

    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "seg_en_a.wav").write_bytes(b"latest")
    job = {"segments_rev": 1, "language_code": "en", "seg_order": ["a", "b"],
           "segments": [{"id": cue, "start": 0, "end": 1} for cue in "ab"]}
    monkeypatch.setattr(router, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(router, "_get_job", lambda _: job)
    read = []

    def selected(_directory, _revision, _language, cue):
        read.append((cue, _dub_jobs_lock._is_owned()))
        return None

    monkeypatch.setattr(takes, "selected_audio", selected)
    lines = router._speech_segments

    def speech_segments(*args):
        read.append(("lines", _dub_jobs_lock._is_owned()))
        return lines(*args)

    monkeypatch.setattr(router, "_speech_segments", speech_segments)
    asyncio.run(router.dub_export_segments_zip("project", "en"))
    assert read == [("lines", True), ("a", True), ("b", True)]


def test_zip_keeps_its_language_when_another_render_finishes_meanwhile(tmp_path, monkeypatch):
    from api.routers import dub_export as router
    from services import dub_clip_takes as takes

    (tmp_path / "project").mkdir()
    for language in ("en", "fr"):
        (tmp_path / "project" / f"seg_{language}_a.wav").write_bytes(language.encode())
    job = {"segments_rev": 1, "language_code": "en", "seg_order": ["a"],
           "segments": [{"id": "a", "start": 0, "end": 1}]}
    monkeypatch.setattr(router, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(router, "_get_job", lambda _: job)
    monkeypatch.setattr(takes, "selected_audio", lambda *_: job.update(language_code="fr"))
    zipped = []
    monkeypatch.setattr(router, "_snapshot_zip_entries",
                        lambda _job, entries, **_: zipped.extend(entries) or (str(tmp_path), entries))
    asyncio.run(router.dub_export_segments_zip("project", None))
    assert [Path(source).name for source, _ in zipped] == ["seg_en_a.wav"]
