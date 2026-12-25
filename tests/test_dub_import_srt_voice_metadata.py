from __future__ import annotations

import asyncio
import io

import pytest
from fastapi import HTTPException, UploadFile


def test_srt_cues_inherit_best_overlap_voice_metadata():
    from api.routers.dub_core import _carry_srt_voice_metadata

    existing = [
        {
            "id": "left",
            "start": 0.0,
            "end": 2.0,
            "text": "old one",
            "speaker_id": "Speaker 1",
            "profile_id": "auto:speaker_1",
            "speed": 1.1,
            "translations": {"fr": "stale"},
        },
        {
            "id": "right",
            "start": 2.0,
            "end": 5.0,
            "text": "old two",
            "speaker_id": "Speaker 2",
            "profile_id": "auto-seg:right",
            "effect_preset": "radio",
        },
    ]
    cues = [
        {"id": 0, "start": 0.2, "end": 1.8, "text": "new one", "speaker_id": "Speaker 1"},
        {"id": 1, "start": 1.8, "end": 4.8, "text": "new two", "speaker_id": "Speaker 1"},
    ]
    clone = {"ref_audio": "/job/right.wav", "duration": 2.8}

    merged, clones = _carry_srt_voice_metadata(
        cues,
        existing,
        {"right": clone},
    )

    assert merged[0]["speaker_id"] == "Speaker 1"
    assert merged[0]["profile_id"] == "auto:speaker_1"
    assert merged[0]["speed"] == 1.1
    assert "translations" not in merged[0]
    assert merged[1]["speaker_id"] == "Speaker 2"
    assert merged[1]["profile_id"] == "auto-seg:1"
    assert merged[1]["effect_preset"] == "radio"
    assert merged[1]["text_original"] == "new two"
    assert clones["1"] is clone


def test_unmatched_replacement_cue_does_not_inherit_colliding_old_clone():
    from api.routers.dub_core import _carry_srt_voice_metadata

    clone = {"ref_audio": "/job/unrelated.wav", "duration": 1.0}
    merged, clones = _carry_srt_voice_metadata(
        [{"id": 0, "start": 10.0, "end": 11.0, "text": "new"}],
        [{"id": "0", "start": 0.0, "end": 1.0, "text": "removed"}],
        {"0": clone},
    )

    assert merged[0]["speaker_id"] == "Speaker 1"
    assert clones == {}


def test_import_srt_rekeys_clone_refs_and_rebuilds_cast(monkeypatch):
    from api.routers import dub_core

    job_id = "srt-cast"
    clone = {
        "ref_audio": "/job/speaker-two.wav",
        "ref_text": "source",
        "duration": 3.0,
    }
    job = {
        "duration": 6.0,
        "segments": [
            {
                "id": "old-1",
                "start": 0.0,
                "end": 2.0,
                "text": "old one",
                "speaker_id": "Speaker 1",
                "profile_id": "auto:speaker_1",
            },
            {
                "id": "old-2",
                "start": 2.0,
                "end": 5.0,
                "text": "old two",
                "speaker_id": "Speaker 2",
                "profile_id": "auto:speaker_2",
            },
        ],
        "segment_clones": {"old-2": clone},
    }
    dub_core._dub_jobs[job_id] = job
    monkeypatch.setattr(dub_core, "_save_job", lambda *_args, **kwargs: None)
    upload = UploadFile(
        filename="replacement.srt",
        file=io.BytesIO(
            b"1\n00:00:00,000 --> 00:00:02,000\nFirst line\n\n"
            b"2\n00:00:02,000 --> 00:00:05,000\nSecond line\n"
        ),
    )
    try:
        result = asyncio.run(dub_core.dub_import_srt(job_id, upload))
    finally:
        dub_core._dub_jobs.pop(job_id, None)

    assert [segment["speaker_id"] for segment in result["segments"]] == [
        "Speaker 1",
        "Speaker 2",
    ]
    assert [segment["profile_id"] for segment in result["segments"]] == [
        "auto:speaker_1",
        "auto:speaker_2",
    ]
    assert job["segment_clones"]["1"] is clone
    assert job["cast_sources"]["Speaker 2"]["kind"] == "segment"


def test_import_srt_clears_stale_clone_and_cast_maps(monkeypatch):
    from api.routers import dub_core

    job_id = "srt-clear-cast"
    job = {
        "duration": 20.0,
        "segments": [{"id": "0", "start": 0.0, "end": 1.0, "text": "old"}],
        "segment_clones": {"0": {"ref_audio": "/job/unrelated.wav"}},
        "speaker_clones": {"Speaker 1": {"ref_audio": "/job/stale-speaker.wav"}},
        "cast_sources": {"Speaker 1": {"kind": "segment", "ref_audio": "/job/unrelated.wav"}},
    }
    dub_core._dub_jobs[job_id] = job
    monkeypatch.setattr(dub_core, "_save_job", lambda *_args, **kwargs: None)
    upload = UploadFile(
        filename="replacement.srt",
        file=io.BytesIO(b"1\n00:00:10,000 --> 00:00:11,000\nNew line\n"),
    )
    try:
        asyncio.run(dub_core.dub_import_srt(job_id, upload))
    finally:
        dub_core._dub_jobs.pop(job_id, None)

    assert job["segment_clones"] == {}
    assert job["speaker_clones"] == {}
    assert "cast_sources" not in job


def test_import_srt_scopes_matched_speaker_clone_to_the_matched_cue(monkeypatch):
    from api.routers import dub_core

    job_id = "srt-scope-speaker-clone"
    speaker_clone = {"ref_audio": "/job/speaker-one.wav", "duration": 2.0}
    job = {
        "duration": 20.0,
        "segments": [
            {
                "id": "old",
                "start": 0.0,
                "end": 2.0,
                "text": "old",
                "speaker_id": "Speaker 1",
                "profile_id": "auto:speaker_1",
            }
        ],
        "speaker_clones": {"Speaker 1": speaker_clone},
        "cast_sources": {"Speaker 1": {"kind": "speaker"}},
    }
    dub_core._dub_jobs[job_id] = job
    monkeypatch.setattr(dub_core, "_save_job", lambda *_args, **kwargs: None)
    upload = UploadFile(
        filename="replacement.srt",
        file=io.BytesIO(
            b"1\n00:00:00,000 --> 00:00:02,000\nMatched\n\n"
            b"2\n00:00:10,000 --> 00:00:11,000\nUnmatched\n"
        ),
    )
    try:
        asyncio.run(dub_core.dub_import_srt(job_id, upload))
    finally:
        dub_core._dub_jobs.pop(job_id, None)

    assert job["speaker_clones"] == {}
    assert job["segment_clones"] == {"0": speaker_clone}
    assert "1" not in job["segment_clones"]
    assert job["cast_sources"]["Speaker 1"]["kind"] == "segment"


@pytest.mark.parametrize(("start_ms", "end_ms"), [(1004, 4004), (1001, 16001)])
def test_paired_subtitles_cut_source_audio_and_keep_both_texts(tmp_path, monkeypatch, start_ms, end_ms):
    import numpy as np
    import soundfile as sf
    from api.routers import dub_core

    audio = tmp_path / "source.wav"
    sf.write(audio, np.linspace(-0.5, 0.5, 17000), 1000)
    job = {"audio_path": str(audio), "duration": 17}
    monkeypatch.setitem(dub_core._dub_jobs, "paired", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *_, **kwargs: None)

    def subtitle(text):
        start = f"00:00:{start_ms // 1000:02d},{start_ms % 1000:03d}"
        end = f"00:00:{end_ms // 1000:02d},{end_ms % 1000:03d}"
        return UploadFile(filename="line.srt", file=io.BytesIO(
            f"1\n{start} --> {end}\n{text}\n".encode()
        ))

    response = asyncio.run(dub_core.dub_import_paired_srt(
        "paired", subtitle("Hello"), subtitle("Bonjour"), "fr",
    ))
    line, = response["segments"]
    assert (line["text_original"], line["text"], line["translations"]) == (
        "Hello", "Bonjour", {"fr": "Bonjour"},
    )
    ref = job["segment_clones"][str(line["id"])]
    assert line["profile_id"] == "auto:speaker_1"
    assert ref["ref_text"] == "Hello"
    assert (ref["source_start"], ref["source_end"]) == (line["start"], line["end"])
    samples, rate = sf.read(ref["ref_audio"])
    original, _ = sf.read(audio)
    assert rate == 1000
    np.testing.assert_allclose(samples, original[start_ms:end_ms], atol=1e-4)


def test_paired_subtitle_validation_rejects_unrelated_translation():
    from api.routers import dub_core

    def subtitle(start, end):
        return UploadFile(filename="cue.srt", file=io.BytesIO(
            f"1\n00:00:{start},000 --> 00:00:{end},000\nVoice\n".encode()
        ))

    with pytest.raises(HTTPException) as error:
        asyncio.run(dub_core.dub_validate_srt(subtitle("01", "04"), subtitle("05", "08")))
    assert error.value.status_code == 422


@pytest.mark.parametrize("bad_file", ["original", "translation"])
@pytest.mark.parametrize("last_cue", [
    "00:00:03,000 --> 00:00:07,000\nOverlapping",
    "BAD TIMING\nMalformed",
])
def test_paired_validation_rejects_cues_that_cannot_be_imported_losslessly(bad_file, last_cue):
    from api.routers import dub_core

    first = "1\n00:00:00,000 --> 00:00:04,000\nFirst"
    good = first if last_cue.startswith("BAD") else first + "\n\n2\n00:00:04,000 --> 00:00:07,000\nNext"
    bad = first + "\n\n2\n" + last_cue

    def upload(text):
        return UploadFile(filename="line.srt", file=io.BytesIO(text.encode()))

    with pytest.raises(HTTPException) as error:
        asyncio.run(dub_core.dub_validate_srt(
            upload(bad if bad_file == "original" else good),
            upload(bad if bad_file == "translation" else good),
        ))
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "dub_paired_timing"


def _srt(*cues):
    def stamp(ms):
        return f"00:00:{ms // 1000:02d},{ms % 1000:03d}"

    body = "\n\n".join(
        f"{index}\n{stamp(start)} --> {stamp(end)}\n{text}"
        for index, (start, end, text) in enumerate(cues, 1)
    )
    return UploadFile(filename="cues.srt", file=io.BytesIO(body.encode()))


def test_paired_import_gives_short_cues_the_speakers_source_voice(tmp_path, monkeypatch):
    """#4720: a cue too short for its own clip used to keep the default voice."""
    import numpy as np
    import soundfile as sf
    from api.routers import dub_core

    audio = tmp_path / "source.wav"
    sf.write(audio, np.linspace(-0.5, 0.5, 9000), 1000)
    job = {"audio_path": str(audio), "duration": 9}
    monkeypatch.setitem(dub_core._dub_jobs, "paired-short", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *_, **kwargs: None)

    cues = ((0, 4000, "Long line"), (5000, 5800, "Short"))
    response = asyncio.run(dub_core.dub_import_paired_srt(
        "paired-short", _srt(*cues), _srt(*cues), "fr",
    ))
    assert [line["profile_id"] for line in response["segments"]] == ["auto:speaker_1"] * 2
    assert set(job["segment_clones"]) == {str(response["segments"][0]["id"])}


def test_import_srt_clones_each_cue_from_the_original_audio(tmp_path, monkeypatch):
    """#4720: subtitles imported in place of transcription clone the speaker."""
    import numpy as np
    import soundfile as sf
    from api.routers import dub_core

    audio = tmp_path / "source.wav"
    original = np.linspace(-0.5, 0.5, 12000)
    sf.write(audio, original, 1000)
    job = {"audio_path": str(audio), "duration": 12.0, "segments": []}
    monkeypatch.setitem(dub_core._dub_jobs, "srt-own-voice", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *_, **kwargs: None)

    result = asyncio.run(dub_core.dub_import_srt(
        "srt-own-voice", _srt((1000, 5000, "First line"), (6000, 6500, "Hi")),
    ))

    assert [line["profile_id"] for line in result["segments"]] == ["auto:speaker_1"] * 2
    ref = job["segment_clones"]["0"]
    assert ref["ref_text"] == "First line"
    samples, _ = sf.read(ref["ref_audio"])
    np.testing.assert_allclose(samples, original[1000:5000], atol=1e-4)
    assert "1" not in job["segment_clones"]
    assert job["cast_sources"]["Speaker 1"]["kind"] == "segment"
    # The clip survives the import's cleanup because the project uses it.
    assert job["ref_run"] and (tmp_path / "refs" / job["ref_run"]).is_dir()


def test_import_srt_keeps_a_carried_reference_and_cuts_only_new_cues(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    from api.routers import dub_core

    audio = tmp_path / "source.wav"
    sf.write(audio, np.linspace(-0.5, 0.5, 20000), 1000)
    carried = {"ref_audio": str(tmp_path / "kept.wav"), "ref_text": "old", "duration": 4.0}
    job = {
        "audio_path": str(audio),
        "duration": 20.0,
        "segments": [{"id": "old", "start": 0.0, "end": 4.0, "text": "old",
                      "speaker_id": "Speaker 1", "profile_id": "auto-seg:old"}],
        "segment_clones": {"old": carried},
    }
    monkeypatch.setitem(dub_core._dub_jobs, "srt-carry", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *_, **kwargs: None)

    result = asyncio.run(dub_core.dub_import_srt(
        "srt-carry", _srt((0, 4000, "Matched"), (10000, 14000, "New")),
    ))

    assert job["segment_clones"]["0"] is carried
    assert job["segment_clones"]["1"]["ref_text"] == "New"
    assert [line["profile_id"] for line in result["segments"]] == [
        "auto-seg:0", "auto:speaker_1",
    ]


def test_import_srt_without_original_audio_still_imports(monkeypatch):
    from api.routers import dub_core

    job = {"duration": 5.0, "segments": []}
    monkeypatch.setitem(dub_core._dub_jobs, "srt-no-audio", job)
    monkeypatch.setattr(dub_core, "_save_job", lambda *_, **kwargs: None)

    result = asyncio.run(dub_core.dub_import_srt("srt-no-audio", _srt((0, 4000, "Line"))))

    assert result["stats"]["imported"] == 1
    assert not result["segments"][0].get("profile_id")


def test_target_only_subtitles_never_supply_source_transcript(tmp_path, monkeypatch):
    from api.routers import dub_core

    audio = tmp_path / "original.wav"
    audio.touch()
    job = {"audio_path": str(audio), "segments": []}
    monkeypatch.setitem(dub_core._dub_jobs, "translated", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *args, **kwargs: None)
    monkeypatch.setattr(dub_core, "_cut_cue_references", lambda *a, **kw: pytest.fail("wrong transcript"))
    asyncio.run(dub_core.dub_import_srt("translated", _srt((0, 4000, "Bonjour")), subtitles_in_target=True))
    assert not job["segment_clones"]


def test_stale_import_cannot_overwrite_newer_cues(tmp_path, monkeypatch):
    from api.routers import dub_core

    audio = tmp_path / "original.wav"
    audio.touch()
    job = {"audio_path": str(audio), "segments": []}
    monkeypatch.setitem(dub_core._dub_jobs, "newer", job)
    monkeypatch.setattr(dub_core, "_safe_job_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(dub_core, "_save_job", lambda *args, **kwargs: None)

    def cut(*args, **kwargs):
        dub_core.replace_source_segments(job, [{"id": 9, "text": "newer"}])
        return {}

    monkeypatch.setattr(dub_core, "_cut_cue_references", cut)
    with pytest.raises(dub_core.HTTPException) as exc:
        asyncio.run(dub_core.dub_import_srt("newer", _srt((0, 4000, "Older"))))
    assert exc.value.status_code == 409
    assert job["segments"][0]["text"] == "newer"


def test_import_srt_rejects_oversized_upload_without_touching_job(monkeypatch):
    """The single-file import must enforce the same 2 MB cap as the paired
    and validate routes (_read_subtitle_upload); before this it read the
    whole upload into memory with no bound."""
    from api.routers import dub_core

    monkeypatch.setattr(dub_core, "_MAX_SUBTITLE_PASTE_CHARS", 64)
    job_id = "srt-oversized"
    job = {"duration": 6.0, "segments": [{"id": 0, "start": 0.0, "end": 2.0, "text": "old"}]}
    dub_core._dub_jobs[job_id] = job
    upload = UploadFile(filename="big.srt", file=io.BytesIO(b"x" * 65))
    try:
        with pytest.raises(HTTPException) as excinfo:
            asyncio.run(dub_core.dub_import_srt(job_id, upload))
    finally:
        dub_core._dub_jobs.pop(job_id, None)

    assert excinfo.value.status_code == 413
    assert job["segments"][0]["text"] == "old"
