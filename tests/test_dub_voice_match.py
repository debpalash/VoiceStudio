"""Dub voice-match toggle (owner report: "still 4 segments different in voice").

Wave 3.2 clones each dub line from a reference cut from ITS OWN source audio —
great prosody match, but the voice IDENTITY drifts line to line, and
heuristic-diarized jobs have no pooled speaker clones to anchor it.
`DubRequest.voice_match` adds user control:

  "per_line"   (DEFAULT) — unchanged behaviour: segment clip preferred,
               per-speaker clone fallback.
  "consistent" — ONE reference per speaker for the whole dub: the pooled
               speaker clone, else (heuristic diarization — no speaker_clones
               at all, the key case) a deterministic pick among that speaker's
               segment clips (longest ≥3 s, tie-break lowest segment id).

Hermetic: fake backend, no DB, no ffmpeg, WAVs under tmp_path — same harness
as tests/test_dub_multispeaker_voice_486.py.
"""
from __future__ import annotations

import os
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import asyncio

import pytest
import torch

from schemas.requests import DubRequest


SR = 24000


# ── Unit: the deterministic consistent pick ─────────────────────────────────



# How long a fake worker may hold its inputs. Each test releases it in a
# `finally`, so this never slows a passing run; it only bounds a broken one.
HELD_WORKER_S = 60

def _job(segments, seg_clones, speaker_clones=None):
    return {
        "segments": segments,
        "segment_clones": seg_clones,
        "speaker_clones": speaker_clones or {},
    }


def test_consistent_pick_prefers_speaker_clone():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job(
        [{"id": "0", "speaker_id": "Speaker 1"}],
        {"0": {"ref_audio": "/v/seg0.wav", "ref_text": "s0", "duration": 9.0}},
        speaker_clones={"Speaker 1": {"ref_audio": "/v/spk1.wav", "ref_text": "one"}},
    )
    ref = resolve_consistent_ref(job, "speaker_1")
    assert ref["ref_audio"] == "/v/spk1.wav"


def test_consistent_pick_no_speaker_clone_longest_clip_at_least_3s_wins():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job(
        [
            {"id": "0", "speaker_id": "Speaker 1"},
            {"id": "1", "speaker_id": "Speaker 1"},
            {"id": "2", "speaker_id": "Speaker 1"},
        ],
        {
            "0": {"ref_audio": "/v/seg0.wav", "ref_text": "s0", "duration": 2.4},
            "1": {"ref_audio": "/v/seg1.wav", "ref_text": "s1", "duration": 5.7},
            "2": {"ref_audio": "/v/seg2.wav", "ref_text": "s2", "duration": 3.2},
        },
    )
    ref = resolve_consistent_ref(job, "speaker_1")
    assert ref["ref_audio"] == "/v/seg1.wav"


def test_consistent_pick_tie_breaks_on_lowest_segment_id():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job(
        [
            {"id": "10", "speaker_id": "Speaker 1"},
            {"id": "2", "speaker_id": "Speaker 1"},
        ],
        {
            "10": {"ref_audio": "/v/seg10.wav", "ref_text": "sA", "duration": 4.0},
            "2": {"ref_audio": "/v/seg2.wav", "ref_text": "sB", "duration": 4.0},
        },
    )
    # Numeric-aware tie-break: 2 < 10 (a plain string sort would pick "10").
    ref = resolve_consistent_ref(job, "speaker_1")
    assert ref["ref_audio"] == "/v/seg2.wav"


def test_consistent_pick_all_clips_short_degrades_to_longest_overall():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job(
        [
            {"id": "0", "speaker_id": "Speaker 1"},
            {"id": "1", "speaker_id": "Speaker 1"},
        ],
        {
            "0": {"ref_audio": "/v/seg0.wav", "ref_text": "s0", "duration": 1.1},
            "1": {"ref_audio": "/v/seg1.wav", "ref_text": "s1", "duration": 2.0},
        },
    )
    ref = resolve_consistent_ref(job, "speaker_1")
    assert ref["ref_audio"] == "/v/seg1.wav"


def test_consistent_pick_scoped_per_speaker_and_memoized():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job(
        [
            {"id": "0", "speaker_id": "Speaker 1"},
            {"id": "1", "speaker_id": "Speaker 2"},
        ],
        {
            "0": {"ref_audio": "/v/seg0.wav", "ref_text": "s0", "duration": 4.0},
            "1": {"ref_audio": "/v/seg1.wav", "ref_text": "s1", "duration": 8.0},
        },
    )
    memo: dict = {}
    # Speaker 2's longer clip must NOT leak into Speaker 1's pick.
    assert resolve_consistent_ref(job, "speaker_1", memo)["ref_audio"] == "/v/seg0.wav"
    assert resolve_consistent_ref(job, "speaker_2", memo)["ref_audio"] == "/v/seg1.wav"
    # Memoized: same object handed back for every later segment of the speaker.
    again = resolve_consistent_ref(job, "speaker_1", memo)
    assert again is memo["speaker_1"]


def test_consistent_pick_unknown_speaker_returns_none():
    from api.routers.dub_generate import resolve_consistent_ref

    job = _job([{"id": "0", "speaker_id": "Speaker 1"}], {})
    assert resolve_consistent_ref(job, "speaker_9") is None


def test_clone_lookup_uses_the_same_portable_speaker_slug_as_profile_ids():
    from api.routers.dub_generate import _find_speaker_clone

    clone = {"ref_audio": "/v/speaker.wav"}
    assert _find_speaker_clone({"SPEAKER_00": clone}, "speaker00") is clone
    assert _find_speaker_clone({"Guest-2!": clone}, "guest_2") is clone


# ── Schema: validation + default ────────────────────────────────────────────


def _minimal_body(**over):
    body = {
        "segments": [{"start": 0.0, "end": 1.0, "text": "hi"}],
        "language": "Auto",
        "language_code": "es",
    }
    body.update(over)
    return body


def test_voice_match_default_is_per_line():
    req = DubRequest(**_minimal_body())
    assert req.voice_match == "per_line"


def test_voice_match_accepts_both_modes_and_rejects_junk():
    assert DubRequest(**_minimal_body(voice_match="consistent")).voice_match == "consistent"
    assert DubRequest(**_minimal_body(voice_match="per_line")).voice_match == "per_line"
    with pytest.raises(Exception):
        DubRequest(**_minimal_body(voice_match="blend"))


# ── Fingerprints: flipping the toggle must read as stale (#281 class) ───────


def test_fingerprint_mixes_in_voice_match_only_when_non_default():
    from services.incremental import segment_fingerprint

    seg = {"text": "hola", "profile_id": "auto:speaker_1"}
    legacy = segment_fingerprint(seg, track_lang="es")
    per_line = segment_fingerprint(seg, track_lang="es", voice_match="per_line")
    consistent = segment_fingerprint(seg, track_lang="es", voice_match="consistent")
    # per_line == legacy: hashes stored by previous builds stay valid.
    assert per_line == legacy
    # consistent differs: flipping the toggle marks segments stale.
    assert consistent != legacy


# ── Generate-time resolution through the real dub_generate path ─────────────


class _RefCapturingModel:
    """Records (ref_audio, ref_text, cache_ref) per call so the test can
    assert which reference the resolver picked and its cache semantics."""

    sampling_rate = SR

    def __init__(self):
        self.refs: list[tuple] = []

    def generate(self, text=None, ref_audio=None, ref_text=None, cache_ref=None, **kwargs):
        self.refs.append((ref_audio, ref_text, cache_ref))
        return [torch.full((1, int(0.5 * SR)), 0.1)]


class _FakeBackend:
    applies_own_mastering = False

    def __init__(self, model):
        self._model = model

    @property
    def sample_rate(self):
        return self._model.sampling_rate

    def generate(self, *a, **kw):
        return self._model.generate(*a, **kw)[0]


# A heuristic-diarized job: NO speaker_clones (extraction is skipped for
# heuristic labels), one per-segment clip per line, single detected speaker.
# dub_core's assignment loop binds every long line to `auto-seg:{its own id}`.
_HEURISTIC_JOB = {
    "duration": 12.0,
    "dubbed_tracks": {},
    "speaker_clones": {},
    "segment_clones": {
        "0": {"ref_audio": "/v/seg0.wav", "ref_text": "seg0 ref", "duration": 3.1},
        "1": {"ref_audio": "/v/seg1.wav", "ref_text": "seg1 ref", "duration": 6.8},
        "2": {"ref_audio": "/v/seg2.wav", "ref_text": "seg2 ref", "duration": 4.0},
        "3": {"ref_audio": "/v/seg3.wav", "ref_text": "seg3 ref", "duration": 2.2},
    },
    "segments": [
        {"id": "0", "speaker_id": "Speaker 1"},
        {"id": "1", "speaker_id": "Speaker 1"},
        {"id": "2", "speaker_id": "Speaker 1"},
        {"id": "3", "speaker_id": "Speaker 1"},
    ],
}

# A diarized job WITH pooled speaker clones + per-segment clips for both segs.
_DIARIZED_JOB = {
    "duration": 6.0,
    "dubbed_tracks": {},
    "speaker_clones": {
        "Speaker 1": {"ref_audio": "/v/spk1.wav", "ref_text": "spk1 ref"},
        "Speaker 2": {"ref_audio": "/v/spk2.wav", "ref_text": "spk2 ref"},
    },
    "segment_clones": {
        "0": {"ref_audio": "/v/seg0.wav", "ref_text": "seg0 ref", "duration": 4.0},
        "1": {"ref_audio": "/v/seg1.wav", "ref_text": "seg1 ref", "duration": 4.0},
    },
    "segments": [
        {"id": "0", "speaker_id": "Speaker 1"},
        {"id": "1", "speaker_id": "Speaker 2"},
    ],
}


@pytest.fixture
def run_dub_async(monkeypatch, tmp_path):
    import api.routers.dub_generate as dg

    model = _RefCapturingModel()

    async def _fake_resolve_generation_backend(**kwargs):
        return _FakeBackend(model)

    job_dir = tmp_path / "jobX"
    job_dir.mkdir()
    state = {"job": None}

    monkeypatch.setattr(dg, "resolve_generation_backend", _fake_resolve_generation_backend)
    monkeypatch.setattr(dg, "_get_job", lambda job_id: state["job"])
    monkeypatch.setattr(dg, "_save_job", lambda job_id, j: None)
    monkeypatch.setattr(dg, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(
        dg, "dub_seg_path",
        lambda job_id, seg_id: str(job_dir / f"seg_{seg_id}.wav"),
    )
    monkeypatch.setattr(dg, "rvc_is_enabled", lambda: False)
    monkeypatch.setattr(dg, "mark_synthetic", lambda wav, sr, **kw: wav)
    monkeypatch.setattr(dg, "apply_mastering", lambda a, sample_rate=None: a)
    monkeypatch.setattr(dg, "get_effect_chain", lambda preset: None)
    monkeypatch.setattr(dg, "apply_effects_chain", lambda a, **k: a)
    monkeypatch.setattr(dg, "normalize_audio", lambda a, target_dBFS=None: a)

    class _StubTaskManager:
        def is_cancelled(self, task_id):
            return False

        async def add_task(self, task_id, task_type, func, *args, **kwargs):
            import json

            async for event in func(*args):
                model.events.append(json.loads(event[6:]))

    monkeypatch.setattr(dg, "task_manager", _StubTaskManager())

    async def run(job: dict, body: dict):
        import copy

        state["job"] = copy.deepcopy(job)
        model.refs.clear()
        model.events = []
        req = DubRequest(**body)
        await dg.dub_generate("jobX", req)
        model.job = state["job"]
        return model

    return run


@pytest.fixture
def patched_generate(run_dub_async):
    return lambda job, body: asyncio.run(run_dub_async(job, body))


def _heuristic_body(**over):
    """4 lines, all server-default bound to their OWN auto-seg clip — the
    exact shape prepare produces for a heuristic-diarized job."""
    body = {
        "segments": [
            {"start": 0.0, "end": 3.0, "text": "uno", "profile_id": "auto-seg:0"},
            {"start": 3.0, "end": 6.0, "text": "dos", "profile_id": "auto-seg:1"},
            {"start": 6.0, "end": 9.0, "text": "tres", "profile_id": "auto-seg:2"},
            {"start": 9.0, "end": 12.0, "text": "cuatro", "profile_id": "auto-seg:3"},
        ],
        "segment_ids": ["0", "1", "2", "3"],
        "language": "Auto",
        "language_code": "es",
        "num_step": 4,
        "timing_strategy": "concise",
    }
    body.update(over)
    return body


def test_per_line_default_unchanged_four_different_refs(patched_generate):
    """DEFAULT (voice_match omitted): the reported behaviour — each of the 4
    lines clones from its own clip. Guards that the default didn't change."""
    model = patched_generate(_HEURISTIC_JOB, _heuristic_body())
    assert [r[0] for r in model.refs] == [
        "/v/seg0.wav", "/v/seg1.wav", "/v/seg2.wav", "/v/seg3.wav",
    ]
    # Per-segment single-use refs bypass the prompt cache (#1132).
    assert [r[2] for r in model.refs] == [False, False, False, False]


def test_consistent_heuristic_job_all_lines_share_one_ref(patched_generate):
    """THE key case (fail-before/pass-after): heuristic diarization has no
    speaker_clones, so consistent mode must unify all 4 lines on ONE
    deterministic pick — the longest clip ≥3 s (seg1, 6.8 s)."""
    model = patched_generate(
        _HEURISTIC_JOB, _heuristic_body(voice_match="consistent")
    )
    assert [r[0] for r in model.refs] == ["/v/seg1.wav"] * 4
    assert [r[1] for r in model.refs] == ["seg1 ref"] * 4
    # The shared pick is multi-use → cache it so segments 2..4 reuse the
    # encoded prompt instead of re-encoding per line (#1132 semantics).
    assert [r[2] for r in model.refs] == [True, True, True, True]


def test_consistent_pick_is_deterministic_across_runs(patched_generate):
    """Same job, two runs → byte-identical reference choice."""
    first = list(
        patched_generate(_HEURISTIC_JOB, _heuristic_body(voice_match="consistent", regen_only=["0", "1", "2", "3"])).refs
    )
    second = list(
        patched_generate(_HEURISTIC_JOB, _heuristic_body(voice_match="consistent", regen_only=["0", "1", "2", "3"])).refs
    )
    assert first and first == second


def test_consistent_auto_binding_uses_speaker_clone_not_segment_clip(patched_generate):
    """With pooled speaker clones, consistent mode ignores the per-segment
    clips (per_line would have preferred them) and multi-uses the clone."""
    body = {
        "segments": [
            {"start": 0.0, "end": 3.0, "text": "hola", "profile_id": "auto:speaker_1"},
            {"start": 3.0, "end": 6.0, "text": "buenas", "profile_id": "auto:speaker_2"},
        ],
        "segment_ids": ["0", "1"],
        "language": "Auto",
        "language_code": "es",
        "num_step": 4,
        "timing_strategy": "concise",
        "voice_match": "consistent",
    }
    model = patched_generate(_DIARIZED_JOB, body)
    assert model.refs[0] == ("/v/spk1.wav", "spk1 ref", True)
    assert model.refs[1] == ("/v/spk2.wav", "spk2 ref", True)


def test_per_line_auto_binding_still_prefers_segment_clip(patched_generate):
    """The #486 contract is untouched in the default mode."""
    body = {
        "segments": [
            {"start": 0.0, "end": 3.0, "text": "hola", "profile_id": "auto:speaker_1"},
        ],
        "segment_ids": ["0"],
        "language": "Auto",
        "language_code": "es",
        "num_step": 4,
        "timing_strategy": "concise",
        "voice_match": "per_line",
    }
    model = patched_generate(_DIARIZED_JOB, body)
    assert model.refs[0] == ("/v/seg0.wav", "seg0 ref", False)


def test_per_line_cross_speaker_cast_uses_the_selected_speaker(patched_generate):
    """Choosing Speaker 2 on Speaker 1's row must not silently keep that
    row's Speaker 1 segment reference."""
    body = {
        "segments": [
            {
                "start": 0.0,
                "end": 3.0,
                "text": "hola",
                "profile_id": "auto:speaker_2",
            },
        ],
        "segment_ids": ["0"],
        "language": "Auto",
        "language_code": "es",
        "num_step": 4,
        "timing_strategy": "concise",
        "voice_match": "per_line",
    }
    model = patched_generate(_DIARIZED_JOB, body)
    assert model.refs[0] == ("/v/spk2.wav", "spk2 ref", True)


def test_per_line_auto_binding_short_line_uses_speakers_best_video_clip(patched_generate):
    """A cast choice applies to short lines too; they must not fall back to
    the engine default merely because that line has no segment reference."""
    job = {
        **_HEURISTIC_JOB,
        "segment_clones": {
            "0": _HEURISTIC_JOB["segment_clones"]["0"],
            "1": _HEURISTIC_JOB["segment_clones"]["1"],
        },
    }
    body = _heuristic_body()
    body["segments"][2]["profile_id"] = "auto:speaker_1"
    model = patched_generate(job, body)
    assert model.refs[2][0:2] == ("/v/seg1.wav", "seg1 ref")


def test_consistent_explicit_cross_auto_seg_binding_is_honoured(patched_generate):
    """An auto-seg binding to ANOTHER segment's clip can only come from an
    explicit request — consistent mode must not override it. Only the
    self-binding (the server default) joins the speaker-consistent pick."""
    body = _heuristic_body(voice_match="consistent")
    # Segment 0 explicitly cross-bound to segment 3's clip.
    body["segments"][0]["profile_id"] = "auto-seg:3"
    model = patched_generate(_HEURISTIC_JOB, body)
    assert model.refs[0] == ("/v/seg3.wav", "seg3 ref", False)  # explicit wins
    assert [r[0] for r in model.refs[1:]] == ["/v/seg1.wav"] * 3  # rest unified


def test_consistent_pick_rejects_oversized_fallback_reference():
    from api.routers.dub_generate import resolve_consistent_ref
    job = _job(
        [{'id': 'too-long', 'speaker_id': 'Speaker 1'}, {'id': 'usable', 'speaker_id': 'Speaker 1'}],
        {'too-long': {'ref_audio': '/v/long.wav', 'ref_text': 'long', 'duration': 20.92},
         'usable': {'ref_audio': '/v/usable.wav', 'ref_text': 'usable', 'duration': 9.0}},
    )
    assert resolve_consistent_ref(job, 'speaker_1')['ref_audio'] == '/v/usable.wav'


@pytest.mark.parametrize("kind", ["clone", "design"])
@pytest.mark.parametrize("locked", [False, True])
def test_saved_profile_instructions_keep_the_reference_for_every_dub_line(
    patched_generate, monkeypatch, tmp_path, kind, locked,
):
    """A style instruction must not discard the saved speaker's identity."""
    import contextlib
    import sqlite3

    import api.routers.dub_generate as dg
    from services.audio_io import atomic_save_wav

    voices = tmp_path / "voices"
    voices.mkdir()
    monkeypatch.setattr(dg, "VOICES_DIR", str(voices))
    with contextlib.closing(sqlite3.connect(":memory:", check_same_thread=False)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE voice_profiles (id TEXT, kind TEXT, instruct TEXT, "
            "is_locked INTEGER, locked_audio_path TEXT, ref_audio_path TEXT, "
            "ref_text TEXT, seed INTEGER, vd_states TEXT)"
        )
        expected = []
        for index in range(2):
            ref = f"voice-{index}.wav"
            take = f"locked-{index}.wav"
            for name in (ref, take):
                atomic_save_wav(str(voices / name), torch.full((1, SR), 0.1), SR)
            conn.execute(
                "INSERT INTO voice_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"saved-{index}", kind, "[gender:female]", int(locked), take,
                 ref, f"Reference for speaker {index}.", 42 + index, "{}"),
            )
            expected.append((str(voices / (take if locked else ref)),
                             f"Reference for speaker {index}.", True))
        monkeypatch.setattr(dg, "db_conn", lambda: contextlib.nullcontext(conn))
        body = {
            "segments": [
                {"start": 0.0, "end": 3.0, "text": "hola", "profile_id": "saved-0"},
                {"start": 3.0, "end": 6.0, "text": "buenas", "profile_id": "saved-1"},
            ],
            "segment_ids": ["0", "1"],
            "language": "Auto",
            "language_code": "es",
            "num_step": 4,
            "timing_strategy": "concise",
        }
        model = patched_generate({"duration": 6.0, "dubbed_tracks": {}}, body)
        assert model.refs == expected


def _write_source_slice(path, seconds=3):
    import wave

    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\x00\x01" * (8000 * seconds))


def test_source_slice_overrides_assigned_voices_with_each_own_clip(patched_generate, tmp_path):
    import copy

    job = copy.deepcopy(_HEURISTIC_JOB)
    body = _heuristic_body(voice_match="source_slice")
    body["segments"] = body["segments"][:2]
    body["segment_ids"] = ["0", "1"]
    body["segments"][0]["profile_id"] = "saved-profile"
    body["segments"][1]["profile_id"] = "auto-seg:0"
    paths = []
    for sid in ("0", "1"):
        clip = tmp_path / f"seg_ref_{sid}.wav"
        _write_source_slice(clip)
        paths.append(str(clip))
        row = body["segments"][int(sid)]
        job["segment_clones"][sid].update(
            ref_audio=str(clip), source_start=row["start"], source_end=row["end"],
        )
    model = patched_generate(job, body)
    assert model.refs == [(paths[0], "seg0 ref", False), (paths[1], "seg1 ref", False)]


@pytest.mark.parametrize("filename,duration,present", [
    ("voice_speaker_1.wav", 9.0, True),  # SRT import can carry a pooled fallback.
    ("seg_ref_0.wav", 1.0, True),
    ("seg_ref_0.wav", 20.0, True),
    ("seg_ref_0.wav", float("nan"), True),
    ("seg_ref_0.wav", 9.0, False),
    ("seg_ref_0.wav", 9.0, True),  # File exists, but the WAV is corrupt.
])
def test_source_slice_refuses_nonown_invalid_or_missing_clips(tmp_path, filename, duration, present):
    from api.routers.dub_generate import _own_source_slice

    clip = tmp_path / filename
    if present:
        clip.touch()
    job = {"segment_clones": {"0": {"ref_audio": str(clip), "duration": duration,
                                   "source_start": 0.0, "source_end": duration}}}
    assert _own_source_slice(job, "0") is None


def _partial_slice_job(tmp_path, usable=("0", "2")):
    """The heuristic 4-line job where only ``usable`` lines have a source clip."""
    import copy

    job = copy.deepcopy(_HEURISTIC_JOB)
    body = _heuristic_body(voice_match="source_slice")
    for sid in usable:
        row = body["segments"][int(sid)]
        clip = tmp_path / f"seg_ref_{sid}.wav"
        _write_source_slice(clip)
        job["segment_clones"][sid].update(
            ref_audio=str(clip), duration=3.0,
            source_start=row["start"], source_end=row["end"],
        )
    return job, body


def _events(model, kind):
    return [event for event in model.events if event["type"] == kind]


def _used_clips(model):
    return [os.path.basename(ref[0]) for ref in model.refs]


def test_source_slice_refuses_before_synthesis_when_no_line_has_a_clip(patched_generate, tmp_path):
    job, body = _partial_slice_job(tmp_path, usable=())
    model = patched_generate(job, body)
    assert model.refs == []
    [error] = _events(model, "error")
    assert [issue["segment_id"] for issue in error["issues"]] == ["0", "1", "2", "3"]
    assert not _events(model, "segment_ready")


def test_source_slice_renders_usable_lines_and_reports_the_rest(patched_generate, tmp_path):
    job, body = _partial_slice_job(tmp_path)
    model = patched_generate(job, body)

    assert _used_clips(model) == ["seg_ref_0.wav", "seg_ref_2.wav"]
    assert [event["segment_id"] for event in _events(model, "segment_ready")] == ["0", "2"]
    [error] = _events(model, "error")
    assert error["error_code"] == "dub_source_slice_missing"
    assert [(i["segment"], i["cue"], i["segment_id"], i["code"]) for i in error["issues"]] == [
        (1, 2, "1", "dub_source_slice_missing"),
        (3, 4, "3", "dub_source_slice_missing"),
    ]
    # Reported after the good lines; no track, no silence for the others.
    assert model.events[-1] is error
    assert not _events(model, "done") and not _events(model, "assembling")
    assert model.job["dubbed_tracks"] == {}
    assert not list((tmp_path / "jobX").glob("dubbed_*"))
    assert not list((tmp_path / "jobX").glob("seg_es_*"))


def test_source_slice_rerun_reuses_good_takes_then_publishes(patched_generate, tmp_path):
    job, body = _partial_slice_job(tmp_path)
    patched_generate(job, body)

    again = patched_generate(job, body)
    assert again.refs == []
    assert [event["segment_id"] for event in _events(again, "segment_ready")] == ["0", "2"]
    assert _events(again, "error")[0]["speech_reused"] == 2

    # An edited line and an explicit regeneration are rendered again.
    edited = dict(body, segments=[dict(row) for row in body["segments"]])
    edited["segments"][0]["text"] = "otro"
    assert _used_clips(patched_generate(job, edited)) == ["seg_ref_0.wav"]
    regen = patched_generate(job, dict(edited, regen_only=["2"]))
    assert _used_clips(regen) == ["seg_ref_2.wav"]

    fixed, _ = _partial_slice_job(tmp_path, usable=("0", "1", "2", "3"))
    complete = patched_generate(fixed, edited)
    assert _used_clips(complete) == ["seg_ref_1.wav", "seg_ref_3.wav"]
    [done] = _events(complete, "done")
    assert done["language_code"] == "es" and not _events(complete, "error")
    assert not (tmp_path / "jobX" / ".resume").exists()


def test_source_slice_rerun_never_mixes_two_models(patched_generate, tmp_path, monkeypatch):
    job, body = _partial_slice_job(tmp_path)
    monkeypatch.setenv("OMNIVOICE_MODEL", "someone/voice-a")
    patched_generate(job, body)
    assert patched_generate(job, body).refs == []

    monkeypatch.setenv("OMNIVOICE_MODEL", "someone/voice-b")
    assert _used_clips(patched_generate(job, body)) == ["seg_ref_0.wav", "seg_ref_2.wav"]


def test_a_refilled_local_model_folder_is_another_model(monkeypatch, tmp_path):
    from services import dub_resume

    weights = tmp_path / "model.safetensors"
    weights.write_bytes(b"one")
    monkeypatch.setenv("OMNIVOICE_MODEL", str(tmp_path))
    before = dub_resume.configured_model("omnivoice", object())
    assert before == dub_resume.configured_model("omnivoice", object())
    weights.write_bytes(b"other weights")
    assert dub_resume.configured_model("omnivoice", object()) != before


def test_source_slice_partial_regen_never_reuses_other_audio_for_missing_line(
    patched_generate, tmp_path,
):
    job, body = _partial_slice_job(tmp_path)
    for sid in ("1", "3"):
        _write_source_slice(tmp_path / "jobX" / f"seg_es_{sid}.wav")
    job["seg_wav_kind_by_lang"] = {"es": "natural"}
    model = patched_generate(job, dict(body, regen_only=["0"]))

    assert _used_clips(model) == ["seg_ref_0.wav", "seg_ref_2.wav"]
    assert [event["segment_id"] for event in _events(model, "segment_ready")] == ["0", "2"]
    assert model.job["dubbed_tracks"] == {}


def test_source_slice_plan_reports_missing_lines_without_refusing(
    run_dub_async, monkeypatch, tmp_path,
):
    from api.routers import dub_generate as dg

    job, body = _partial_slice_job(tmp_path)

    async def plan():
        await run_dub_async(job, body)
        monkeypatch.setattr(dg, "_get_job", lambda _job_id: job)
        return await dg.dub_generation_plan("jobX", DubRequest(**body))

    result = asyncio.run(plan())
    assert (result["synthesize"], result["reuse"]) == (0, 2)
    assert [(i["code"], i["segment_id"]) for i in result["issues"]] == [
        ("dub_source_slice_missing", "1"), ("dub_source_slice_missing", "3"),
    ]


def test_source_slice_invalidates_existing_segment_audio():
    from services.incremental import segment_fingerprint

    seg = {"text": "hola", "profile_id": "auto:speaker_1"}
    assert segment_fingerprint(seg, voice_match="source_slice") != segment_fingerprint(seg)


def test_source_slice_recuts_edited_window_and_rejects_another_speaker(tmp_path):
    import numpy as np
    import soundfile as sf

    from api.routers.dub_generate import _source_slice_for_window

    audio = tmp_path / "source.wav"
    rate = 8000
    sf.write(audio, np.r_[np.full(2 * rate, .1), np.full(4 * rate, .2),
                          np.full(3 * rate, .3)], rate)
    job = {
        "audio_path": str(audio),
        "segments": [{"id": "0", "speaker_id": "A", "start": 0.0, "end": 6.0,
                      "words": [{"text": "old", "start": 0.1, "end": 0.3},
                                {"text": "kept", "start": 3.8, "end": 4.2}]},
                     {"id": "1", "speaker_id": "B", "start": 6.0, "end": 9.0}],
    }
    reference = _source_slice_for_window(job, "0", 2.0, 6.0, str(tmp_path))
    assert reference["ref_text"] == "kept"
    samples, sr = sf.read(reference["ref_audio"])
    assert sr == rate and len(samples) == 4 * rate
    assert np.allclose(samples, .2, atol=1e-4)
    assert _source_slice_for_window(job, "0", 3.0, 7.0, str(tmp_path)) is None



def test_source_slice_merged_cue_keeps_every_covered_word(tmp_path):
    import numpy as np
    import soundfile as sf

    from api.routers.dub_generate import _source_slice_for_window

    audio = tmp_path / "source.wav"
    rate = 8000
    sf.write(audio, np.full(6 * rate, .2), rate)
    job = {
        "audio_path": str(audio),
        "segments": [{"id": "0", "speaker_id": "A", "start": 0.0, "end": 3.0,
                      "words": [{"text": "first", "start": 0.5, "end": 1.0}]},
                     {"id": "1", "speaker_id": "A", "start": 3.0, "end": 6.0,
                      "words": [{"text": "second", "start": 3.5, "end": 4.0}]}],
    }
    # Merging keeps the first id and widens its window over the neighbour.
    assert _source_slice_for_window(job, "0", 0.0, 6.0, str(tmp_path))["ref_text"] == "first second"
    job["segments"][1].pop("words")
    # A covered cue without timed words makes the transcript uncertain.
    assert _source_slice_for_window(job, "0", 0.0, 6.0, str(tmp_path))["ref_text"] is None

def test_source_slice_fingerprint_changes_with_edit_not_numeric_representation():
    from services.incremental import segment_fingerprint

    first = {"text": "Hola", "start": 1, "end": 4}
    equivalent = {**first, "start": 1.0, "end": 4.0}
    edited = {**first, "start": 1.5}
    assert (segment_fingerprint(first, voice_match="source_slice") ==
            segment_fingerprint(equivalent, voice_match="source_slice"))
    assert (segment_fingerprint(first, voice_match="source_slice") !=
            segment_fingerprint(edited, voice_match="source_slice"))
    assert segment_fingerprint(first) == segment_fingerprint(edited)


def test_source_slice_does_not_condition_on_target_only_subtitle_text(tmp_path):
    from api.routers.dub_core import _carry_srt_voice_metadata
    from api.routers.dub_generate import _source_slice_for_window

    audio = tmp_path / "source.wav"
    _write_source_slice(audio)
    # This is the shape the single-file SRT endpoint persists, even when the
    # caller imported a target-language file. Field names are not provenance.
    rows, clones = _carry_srt_voice_metadata(
        [{"start": 0.0, "end": 3.0, "text": "Bonjour, traduction seulement."}],
        [], {},
    )
    job = {"audio_path": str(audio), "segments": rows, "segment_clones": clones}
    reference = _source_slice_for_window(job, "0", 0.0, 3.0, str(tmp_path))
    assert reference is not None
    assert reference["ref_text"] is None


@pytest.mark.parametrize("exit_reason", ["cancel", "timeout"])
def test_source_slice_preview_holds_ref_until_abandoned_gpu_worker_exits(
    tmp_path, monkeypatch, exit_reason,
):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from threading import Event

    from api.routers import dub_generate as dg
    from core import voice_leases
    from services.model_manager import GpuJobTimeoutError, run_on_gpu_pool_guarded

    audio = tmp_path / "source.wav"
    _write_source_slice(audio)
    job = {"audio_path": str(audio), "segments": [{"id": "0", "start": 0.0, "end": 3.0}]}
    allow_read = Event()
    observations = {}

    async def verify():
        entered = asyncio.Event()
        loop = asyncio.get_running_loop()

        class Backend:
            sample_rate = 8000
            applies_own_mastering = True

            def generate(self, *, ref_audio, **kwargs):
                observations["path"] = Path(ref_audio)
                loop.call_soon_threadsafe(entered.set)
                # Model a thread that is still using its inputs after the
                # caller stopped waiting, but cannot block test teardown.
                if allow_read.wait(HELD_WORKER_S):
                    observations["read_while_leased"] = (
                        voice_leases.in_use(ref_audio) and bool(Path(ref_audio).read_bytes())
                    )
                return torch.zeros((1, 80))

        async def resolve_backend(**_kwargs):
            return Backend()

        monkeypatch.setattr(dg, "_get_job", lambda _job_id: job)
        monkeypatch.setattr(dg, "resolve_generation_backend", resolve_backend)
        monkeypatch.setattr(dg, "normalize_audio", lambda audio, **_kwargs: audio)
        monkeypatch.setattr(dg, "mark_synthetic", lambda audio, *_a, **_kw: audio)

        with ThreadPoolExecutor(max_workers=1) as executor:
            async def fast_guard(fn, **kwargs):
                kwargs["timeout"] = 0.1 if exit_reason == "timeout" else 10
                return await run_on_gpu_pool_guarded(fn, executor=executor, **kwargs)

            monkeypatch.setattr(dg, "run_on_gpu_pool_guarded", fast_guard)
            request = asyncio.create_task(dg.preview_segment(
                "test-preview",
                dg.SegmentPreviewRequest(
                    segment_id="0", text="Hello.", voice_match="source_slice", start=0.0, end=3.0,
                ),
            ))
            try:
                await asyncio.wait_for(entered.wait(), 4)
                path = observations["path"]
                if exit_reason == "cancel":
                    request.cancel()
                expected = asyncio.CancelledError if exit_reason == "cancel" else GpuJobTimeoutError
                with pytest.raises(expected):
                    await request
                assert path.is_file()
                assert voice_leases.in_use(str(path))
            finally:
                allow_read.set()
                if not request.done():
                    request.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await request
            # This executor only has one worker, so its next job proves that
            # both the native call and its abandon callback have returned.
            await loop.run_in_executor(executor, lambda: None)
        assert observations["read_while_leased"]
        assert not path.parent.exists()
        assert not voice_leases.in_use(str(path))

    asyncio.run(verify())


def test_cancelled_source_slice_preview_keeps_stage_until_cut_finishes(monkeypatch):
    from pathlib import Path
    from threading import Event

    from api.routers import dub_generate as dg

    release = Event()
    observations = {}

    async def verify():
        entered = asyncio.Event()
        wrote = asyncio.Event()
        loop = asyncio.get_running_loop()

        async def resolve_backend(**_kwargs):
            from types import SimpleNamespace
            return SimpleNamespace(sample_rate=8000)

        def recut(_job, _sid, _start, _end, stage_dir):
            path = Path(stage_dir) / "cut.wav"
            observations["path"] = path
            loop.call_soon_threadsafe(entered.set)
            if release.wait(HELD_WORKER_S):
                if path.parent.is_dir():
                    path.write_bytes(b"fixture")
                    observations["wrote"] = True
                loop.call_soon_threadsafe(wrote.set)
            return {"ref_audio": str(path)}

        monkeypatch.setattr(dg, "_get_job", lambda _job_id: {"segments": []})
        monkeypatch.setattr(dg, "resolve_generation_backend", resolve_backend)
        monkeypatch.setattr(dg, "_source_slice_for_window", recut)
        request = asyncio.create_task(dg.preview_segment(
            "test-preview",
            dg.SegmentPreviewRequest(
                segment_id="0", text="Hello.", voice_match="source_slice", start=0.0, end=3.0,
            ),
        ))
        try:
            await asyncio.wait_for(entered.wait(), 4)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert observations["path"].parent.is_dir()
        finally:
            release.set()
            if not request.done():
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
        await asyncio.wait_for(wrote.wait(), 4)
        assert observations["wrote"]
        async def wait_for_cleanup():
            while observations["path"].parent.exists():
                await asyncio.sleep(.01)
        await asyncio.wait_for(wait_for_cleanup(), 4)

    asyncio.run(verify())


@pytest.mark.parametrize("native", [False, True])
def test_cancelled_full_render_retains_only_recut_inputs(run_dub_async, tmp_path, monkeypatch, native):
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    from threading import Event

    from api.routers import dub_generate as dg
    from core import voice_leases
    from services.model_manager import run_on_gpu_pool_guarded

    audio = tmp_path / "source.wav"
    _write_source_slice(audio, seconds=6)
    body = _heuristic_body(voice_match="source_slice")
    body["segments"] = body["segments"][:2]
    body["segment_ids"] = ["0", "1"]
    job = {
        "duration": 6.0,
        "audio_path": str(audio),
        "dubbed_tracks": {},
        "segments": [
            {"id": sid, "start": row["start"], "end": row["end"]}
            for sid, row in zip(body["segment_ids"], body["segments"])
        ],
    }
    can_read = Event()
    observations = {}

    async def verify():
        entered = asyncio.Event()
        loop = asyncio.get_running_loop()

        class Backend:
            sample_rate = SR
            applies_own_mastering = True

            def _render(self, refs, kind):
                paths = observations["paths"] = tuple(Path(ref) for ref in refs)
                observations["kind"] = kind
                loop.call_soon_threadsafe(entered.set)
                if can_read.wait(HELD_WORKER_S):
                    observations["read_while_leased"] = all(
                        voice_leases.in_use(str(path)) and path.read_bytes() for path in paths
                    )
                return [torch.full((1, SR // 2), 0.1) for _ in paths]

            def generate(self, *, ref_audio, **kwargs):
                return self._render([ref_audio], "line")[0]

            def generate_batch(self, _texts, *, ref_audio, **kwargs):
                return self._render(ref_audio, "batch")

        async def resolve_backend(**_kwargs):
            return Backend()

        monkeypatch.setattr(dg, "resolve_generation_backend", resolve_backend)
        monkeypatch.setattr(dg, "native_batch_width", lambda _backend: 2 if native else 1)

        with ThreadPoolExecutor(max_workers=1) as executor:
            async def local_guard(fn, **kwargs):
                return await run_on_gpu_pool_guarded(fn, executor=executor, **kwargs)

            monkeypatch.setattr(dg, "run_on_gpu_pool_guarded", local_guard)
            request = asyncio.create_task(run_dub_async(job, body))
            try:
                await asyncio.wait_for(entered.wait(), 4)
                paths = observations["paths"]
                assert observations["kind"] == ("batch" if native else "line")
                request.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await request
                assert all(path.is_file() and voice_leases.in_use(str(path)) for path in paths)
                assert not list((tmp_path / "jobX").glob(".render-*"))
            finally:
                can_read.set()
                if not request.done():
                    request.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await request
            await loop.run_in_executor(executor, lambda: None)
        assert observations["read_while_leased"]
        assert all(not path.parent.exists() and not voice_leases.in_use(str(path)) for path in paths)

    asyncio.run(verify())


@pytest.mark.parametrize("prepared", [False, True])
@pytest.mark.parametrize("start,end,frames,accepted", [
    (1.004, 4.004, 24000, True),
    (1.001, 16.001, 120000, True),
    (1.004, 4.003, 23992, False),
    (1.001, 16.002, 120008, False),
])
def test_source_slice_frame_duration_boundaries(tmp_path, prepared, start, end, frames, accepted):
    import wave

    from api.routers.dub_generate import _source_slice_for_window

    job = {"segments": [{"id": "0", "speaker_id": "Speaker 1", "start": start, "end": end}]}
    if prepared:
        clip = tmp_path / "seg_ref_0.wav"
        with wave.open(str(clip), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            stream.writeframes(b"\x00\x01" * frames)
        job["segment_clones"] = {"0": {
            "ref_audio": str(clip), "duration": frames / 8000,
            "source_start": start, "source_end": end,
        }}
    else:
        source = tmp_path / "original.wav"
        _write_source_slice(source, 17)
        job["audio_path"] = str(source)

    result = _source_slice_for_window(job, "0", start, end, str(tmp_path))
    if not accepted:
        assert result is None
        return
    assert result is not None
    if prepared:
        assert result["ref_audio"] == str(clip)
    with wave.open(result["ref_audio"], "rb") as stream:
        assert stream.getnframes() == frames


def test_source_slices_outlive_a_started_worker_when_the_guard_raises_unexpectedly(monkeypatch):
    """Any guard error after the job started leaves cleanup to the worker.

    An exception class run_guarded does not list (a reloaded module's new
    GpuJobTimeoutError, a logging failure) used to delete the slices while
    the worker still read them (#4816 CI).
    """
    from pathlib import Path
    from threading import Event, Thread

    from api.routers import dub_generate as dg

    entered, allow_return = Event(), Event()
    worker = {}

    async def guard(run, **_kwargs):
        worker["thread"] = Thread(target=run)
        worker["thread"].start()
        entered.wait(5)
        raise RuntimeError("guard failed after the job started")

    monkeypatch.setattr(dg, "run_on_gpu_pool_guarded", guard)

    async def verify():
        try:
            with dg._SourceSliceInputs() as slices:
                directory = Path(slices._directory.name)
                (directory / "slice.wav").write_bytes(b"fixture")

                def fn():
                    entered.set()
                    allow_return.wait(HELD_WORKER_S)
                    return (directory / "slice.wav").read_bytes()

                with pytest.raises(RuntimeError, match="after the job started"):
                    await slices.run_guarded(fn, what="test", timeout=1)
            assert directory.is_dir(), "the running worker still owns its slices"
        finally:
            allow_return.set()
            if "thread" in worker:
                worker["thread"].join(5)
        assert not directory.exists()

    asyncio.run(verify())


def _kept_wavs(tmp_path):
    return sorted((tmp_path / "jobX" / ".resume").rglob("*.wav"))


def test_plan_does_not_promise_a_damaged_kept_take(run_dub_async, monkeypatch, tmp_path):
    from api.routers import dub_generate as dg

    job, body = _partial_slice_job(tmp_path)

    async def plan():
        await run_dub_async(job, body)
        damaged = _kept_wavs(tmp_path)[0]
        damaged.write_bytes(damaged.read_bytes()[:100])
        monkeypatch.setattr(dg, "_get_job", lambda _job_id: job)
        return await dg.dub_generation_plan("jobX", DubRequest(**body))

    result = asyncio.run(plan())
    assert (result["synthesize"], result["reuse"]) == (1, 1)
    assert len(_kept_wavs(tmp_path)) == 2  # planning never deletes


def test_kept_takes_of_removed_lines_are_pruned(patched_generate, tmp_path):
    job, body = _partial_slice_job(tmp_path)
    patched_generate(job, body)
    assert len(_kept_wavs(tmp_path)) == 2

    shorter = dict(body, segments=body["segments"][1:], segment_ids=body["segment_ids"][1:])
    patched_generate(job, shorter)
    assert len(_kept_wavs(tmp_path)) == 1


def test_a_kept_take_whose_mark_failed_is_marked_when_reused(patched_generate, monkeypatch, tmp_path):
    from api.routers import dub_generate as dg
    from services import watermark

    async def fails(audio, _rate, **_kw):
        return audio

    marked = []

    async def works(audio, _rate, **_kw):
        marked.append(1)
        return audio.clone()

    for module in (dg, watermark):
        monkeypatch.setattr(module, "will_mark", lambda: True)
    monkeypatch.setattr(dg, "mark_synthetic_async", fails)
    job, body = _partial_slice_job(tmp_path)
    patched_generate(job, body)
    assert len(_kept_wavs(tmp_path)) == 2

    monkeypatch.setattr(dg, "mark_synthetic_async", works)
    assert patched_generate(job, body).refs == []  # reused, not synthesized
    assert len(marked) == 2


def test_cosyvoice_sidecar_weights_are_part_of_the_key(monkeypatch, tmp_path):
    from engines.cosyvoice_subprocess import CosyVoiceSubprocessBackend as Cosy
    from services import dub_resume

    backend = Cosy.__new__(Cosy)
    monkeypatch.delenv("OMNIVOICE_COSYVOICE_MODEL", raising=False)
    monkeypatch.setenv("OMNIVOICE_COSYVOICE_DIR", str(tmp_path))
    weights = tmp_path / "pretrained_models" / "Fun-CosyVoice3-0.5B" / "llm.pt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"one")
    managed = dub_resume.configured_model("cosyvoice", backend)
    weights.write_bytes(b"other weights")
    refilled = dub_resume.configured_model("cosyvoice", backend)
    same_name = tmp_path / "elsewhere" / "Fun-CosyVoice3-0.5B"
    same_name.mkdir(parents=True)
    monkeypatch.setenv("OMNIVOICE_COSYVOICE_MODEL", str(same_name))
    other = dub_resume.configured_model("cosyvoice", backend)
    assert managed != refilled != other != managed


def test_a_sidecar_checkpoint_from_the_environment_is_part_of_the_key(monkeypatch):
    from services import dub_resume

    keys = []
    for model in ("openbmb/VoxCPM2", "someone/VoxCPM2-tuned"):
        monkeypatch.setenv("OMNIVOICE_VOXCPM_MODEL", model)
        keys.append(dub_resume.build_key({"model": dub_resume.configured_model("voxcpm2", object())}))
    assert keys[0] != keys[1]


def test_checked_dub_retries_only_mismatch_and_publishes_counts(patched_generate, monkeypatch):
    from services.narration_check import NarrationCheck

    heard = iter(["uno", "missing", "dos", "tres", "cuatro"])
    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: next(heard))
    model = patched_generate(_HEURISTIC_JOB, _heuristic_body(verify_speech=True))
    assert [r[0] for r in model.refs] == [
        "/v/seg0.wav", "/v/seg1.wav", "/v/seg1.wav", "/v/seg2.wav", "/v/seg3.wav",
    ]
    report = next(event["verification"] for event in model.events if event["type"] == "done")
    assert report["checked"] == 4
    assert report["quality"] == 100
    assert report["replaced"] == 1
    assert "examples" not in report


@pytest.mark.parametrize("native,replace_ref", [(False, False), (True, False), (True, True)])
def test_checked_dub_repairs_voice_from_assigned_speaker_reference(patched_generate, monkeypatch, tmp_path,
                                                                 native, replace_ref):
    import copy
    from pathlib import Path
    from api.routers import dub_generate as dg
    from services.narration_check import NarrationCheck
    from services.speech_quality import SpeakerCheck

    job = copy.deepcopy(_DIARIZED_JOB)
    for clones in (job["speaker_clones"], job["segment_clones"]):
        for ref in clones.values():
            path = tmp_path / os.path.basename(ref["ref_audio"])
            path.write_bytes(b"reference")
            ref["ref_audio"] = str(path)
    heard = iter(["uno", "uno", "dos"])
    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: next(heard))
    scores = iter([.3, .8, .8])
    expected_targets = []

    def compare(self, voice, audio, rate, **kwargs):
        expected_targets.append((os.path.basename(voice), tuple(os.path.basename(p) for p in self.peer_paths)))
        score = next(scores)
        self.conflict = score == .3
        return score

    monkeypatch.setattr(SpeakerCheck, "compare", compare)
    batches = []
    if native:
        def generate_batch(self, texts, *, ref_audio, ref_text, cache_ref, **kwargs):
            batches.append(texts)
            outputs = [self.generate(text, ref_audio=path, ref_text=transcript, cache_ref=cache_ref)
                       for text, path, transcript in zip(texts, ref_audio, ref_text)]
            if replace_ref:
                # Re-recording in place between prefetch and row consumption
                # makes just that old output invalid.
                Path(ref_audio[1]).write_bytes(b"new reference recording")
            return outputs

        monkeypatch.setattr(_FakeBackend, "generate_batch", generate_batch, raising=False)
        monkeypatch.setattr(dg, "native_batch_width", lambda _: 2)

    body = _heuristic_body(verify_speech=True)
    body["segments"] = body["segments"][:2]
    body["segment_ids"] = body["segment_ids"][:2]
    model = patched_generate(job, body)
    assert batches == ([["uno", "dos"]] if native else [])
    expected_refs = (
        ["seg0.wav", "seg1.wav", "spk1.wav"] if native else ["seg0.wav", "spk1.wav", "seg1.wav"]
    )
    if replace_ref:
        expected_refs.append("seg1.wav")
    assert [os.path.basename(ref[0]) for ref in model.refs] == expected_refs
    assert expected_targets == [("spk1.wav", ("spk2.wav",)), ("spk1.wav", ("spk2.wav",)),
                                ("spk2.wav", ("spk1.wav",))]
    report = next(event["verification"] for event in model.events if event["type"] == "done")
    assert report["replaced"] == 1
    assert report["flagged"] == 0


@pytest.mark.parametrize("verify", [False, True])
def test_dub_segment_execution_budget_includes_speech_review(patched_generate, monkeypatch, verify):
    from api.routers import dub_generate as dg
    from core.generate_budget import SPEECH_REVIEW_BUDGET_MULTIPLIER
    from services import model_manager
    from services.narration_check import NarrationCheck

    budgets = []
    actual = dg.run_on_gpu_pool_guarded

    async def capture(fn, *, what, timeout=None, **kwargs):
        if what == "Dub generate":
            budgets.append(timeout)
        return await actual(fn, what=what, timeout=timeout, **kwargs)

    monkeypatch.setattr(dg, "run_on_gpu_pool_guarded", capture)
    monkeypatch.setattr(model_manager, "generate_timeout_s", lambda *a, **kw: 600.0)
    heard = iter(["uno", "dos", "tres", "cuatro"])
    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: next(heard))
    model = patched_generate(_HEURISTIC_JOB, _heuristic_body(verify_speech=verify))
    assert any(event["type"] == "done" for event in model.events)
    assert budgets == [600.0 * (SPEECH_REVIEW_BUDGET_MULTIPLIER if verify else 1)] * 4


def test_checked_dub_compares_words_instead_of_engine_markup(patched_generate, monkeypatch):
    from services import pronunciation
    from services.narration_check import NarrationCheck

    monkeypatch.setattr(_FakeBackend, "phoneme_formats", ("cmu",), raising=False)
    monkeypatch.setattr(pronunciation, "load_entries_from_db", lambda: [
        {"id": "base", "term": "base", "replacement": "B EY1 S", "type": "cmu", "language": "*", "enabled": 1},
    ])
    generated = []
    original = _RefCapturingModel.generate

    def generate(self, text, **kwargs):
        generated.append(text)
        return original(self, text, **kwargs)

    monkeypatch.setattr(_RefCapturingModel, "generate", generate)
    monkeypatch.setattr(NarrationCheck, "_listen", lambda *_: "Use base.")
    body = _heuristic_body(verify_speech=True)
    body["segments"] = [dict(body["segments"][0], text="[laughs] Use base.")]
    body["segment_ids"] = ["0"]
    model = patched_generate(_HEURISTIC_JOB, body)
    assert generated == ["[laughs] Use [B EY1 S]."]
    report = next(event["verification"] for event in model.events if event["type"] == "done")
    assert report["flagged"] == 0
    assert report["quality"] == 100


def test_the_halves_of_a_split_cue_use_the_voice_they_came_from(tmp_path):
    """The editor names them <id>_a and <id>_b and saves them only after a render."""
    import numpy as np
    import soundfile as sf

    from api.routers.dub_generate import _source_slice_for_window

    audio, rate = tmp_path / "source.wav", 8000
    sf.write(audio, np.r_[np.full(4 * rate, .1), np.full(8 * rate, .2)], rate)
    job = {"audio_path": str(audio), "segments": [
        {"id": "7", "speaker_id": "A", "start": 0.0, "end": 9.0},
        {"id": "8", "speaker_id": "B", "start": 9.0, "end": 12.0},
    ]}
    for sid, start, end in (("7_a", 0.0, 4.0), ("7_b", 4.0, 8.0), ("7_b_a", 4.0, 8.0)):
        half = _source_slice_for_window(job, sid, start, end, str(tmp_path))
        assert half, sid
        samples, _ = sf.read(half["ref_audio"])
        assert np.allclose(samples, .1 if start == 0 else .2, atol=1e-4)
    # Still never another speaker's audio, nor a cue that came from nowhere.
    assert _source_slice_for_window(job, "7_b", 6.0, 11.0, str(tmp_path)) is None
    assert _source_slice_for_window(job, "new_a", 4.0, 8.0, str(tmp_path)) is None


# ── A saved voice that was deleted ─────────────────────────────────────────


@pytest.fixture
def saved_voices(monkeypatch, tmp_path):
    """A library that holds only the voice ``kept``."""
    import contextlib
    import sqlite3

    import api.routers.dub_generate as dg

    voices = tmp_path / "voices"
    voices.mkdir()
    _write_source_slice(voices / "kept.wav")
    monkeypatch.setattr(dg, "VOICES_DIR", str(voices))
    with contextlib.closing(sqlite3.connect(":memory:", check_same_thread=False)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE voice_profiles (id TEXT, kind TEXT, instruct TEXT, "
            "is_locked INTEGER, locked_audio_path TEXT, ref_audio_path TEXT, "
            "ref_text TEXT, seed INTEGER, vd_states TEXT)"
        )
        conn.execute("INSERT INTO voice_profiles VALUES "
                     "('kept', 'clone', '', 0, NULL, 'kept.wav', 'hi', 1, '{}')")
        monkeypatch.setattr(dg, "db_conn", lambda: contextlib.nullcontext(conn))
        yield conn


def _voice_body(*profiles, **over):
    body = _heuristic_body(**over)
    for row, profile in zip(body["segments"], profiles):
        row["profile_id"] = profile
    return body


def test_a_deleted_voice_stops_the_dub_before_any_speech(patched_generate, saved_voices):
    model = patched_generate(_HEURISTIC_JOB, _voice_body("kept", "gone", "auto-seg:2", "gone"))
    assert model.refs == []
    [error] = _events(model, "error")
    assert error["error_code"] == "dub_voice_missing"
    assert [(i["cue"], i["segment_id"]) for i in error["issues"]] == [(2, "1"), (4, "3")]
    assert not _events(model, "done")
    assert model.job["dubbed_tracks"] == {}


def test_a_voice_deleted_during_the_dub_never_becomes_the_default(
    patched_generate, saved_voices, monkeypatch, tmp_path,
):
    """Its later lines stop the dub, whether or not the voice was already in use."""
    original = _RefCapturingModel.generate
    remove_file = True

    def generate(self, *args, **kwargs):
        out = original(self, *args, **kwargs)
        saved_voices.execute("DELETE FROM voice_profiles")
        if remove_file:
            (tmp_path / "voices" / "kept.wav").unlink(missing_ok=True)
        return out

    monkeypatch.setattr(_RefCapturingModel, "generate", generate)
    # Windows can refuse to remove a recording that is in use.
    for first, remove_file in (("auto-seg:0", True), ("kept", True), ("kept", False)):
        saved_voices.execute("DELETE FROM voice_profiles")
        saved_voices.execute("INSERT INTO voice_profiles VALUES "
                             "('kept', 'clone', '', 0, NULL, 'kept.wav', 'hi', 1, '{}')")
        _write_source_slice(tmp_path / "voices" / "kept.wav")
        model = patched_generate(_HEURISTIC_JOB, _voice_body(first, "kept", "kept", "kept"))
        assert len(model.refs) == 1, first
        [error] = _events(model, "error")
        assert error["error_code"] == "dub_voice_missing"
        assert [issue["cue"] for issue in error["issues"]] == [2]
        assert not _events(model, "done")


def test_a_dub_that_stops_early_leaves_no_scratch_audio(patched_generate, monkeypatch, tmp_path):
    def generate(self, *args, **kwargs):
        raise RuntimeError("engine stopped")

    monkeypatch.setattr(_RefCapturingModel, "generate", generate)
    body = _heuristic_body()
    body["segments"][0]["text"] = ""  # writes a silent stretch before the failure
    model = patched_generate(_HEURISTIC_JOB, body)
    assert _events(model, "error")
    assert not list((tmp_path / "jobX").rglob("*mix_*"))


def test_a_deleted_voice_on_a_line_without_words_does_not_matter(patched_generate, saved_voices):
    body = _voice_body("kept", "gone", "kept", "kept")
    body["segments"][1]["text"] = ""
    model = patched_generate(_HEURISTIC_JOB, body)
    assert len(model.refs) == 3
    assert not _events(model, "error")


def test_finished_lines_keep_their_audio_after_their_voice_is_deleted(
    run_dub_async, saved_voices, monkeypatch,
):
    from api.routers import dub_generate as dg

    body = _voice_body("kept", "kept", "kept", "auto-seg:3")

    async def scenario():
        job = (await run_dub_async(_HEURISTIC_JOB, body)).job
        saved_voices.execute("DELETE FROM voice_profiles")
        monkeypatch.setattr(dg, "_get_job", lambda _job_id: job)
        partial = await dg.dub_generation_plan("jobX", DubRequest(**body, regen_only=["3"]))
        full = await dg.dub_generation_plan("jobX", DubRequest(**body, regen_only=["1"]))
        model = await run_dub_async(job, {**body, "regen_only": ["3"]})
        return partial, full, model

    partial, full, model = asyncio.run(scenario())
    assert (partial["reuse"], partial["synthesize"], partial["issues"]) == (3, 1, [])
    assert [(i["code"], i["cue"]) for i in full["issues"]] == [("dub_voice_missing", 2)]
    assert len(model.refs) == 1
    assert not _events(model, "error")


def test_an_own_clip_dub_does_not_need_the_deleted_voice(patched_generate, saved_voices, tmp_path):
    job, body = _partial_slice_job(tmp_path, usable=("0", "1", "2", "3"))
    for row in body["segments"]:
        row["profile_id"] = "gone"
    model = patched_generate(job, body)
    assert len(model.refs) == 4
    assert not _events(model, "error")


def test_listening_to_one_line_refuses_a_deleted_voice(run_dub_async, saved_voices, monkeypatch):
    from fastapi import HTTPException

    from api.routers import dub_generate as dg

    monkeypatch.setattr(dg, "_get_job", lambda _job_id: _HEURISTIC_JOB)
    request = dg.SegmentPreviewRequest(text="hola", language="es", profile_id="gone")
    with pytest.raises(HTTPException) as refused:
        asyncio.run(dg.preview_segment("jobX", request))
    assert refused.value.status_code == 422
    assert refused.value.detail["code"] == "dub_voice_missing"


def test_listening_to_one_line_uses_its_own_clip_from_the_video(
    run_dub_async, saved_voices, monkeypatch, tmp_path,
):
    from api.routers import dub_generate as dg

    clip = tmp_path / "seg_ref_1.wav"
    _write_source_slice(clip)
    job = {**_HEURISTIC_JOB, "segment_clones": {
        "1": {"ref_audio": str(clip), "ref_text": "own words", "duration": 3.0}}}
    monkeypatch.setattr(dg, "_get_job", lambda _job_id: job)
    seen = []
    original = _RefCapturingModel.generate

    def generate(self, *args, **kwargs):
        seen.append((kwargs.get("ref_audio"), kwargs.get("ref_text")))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(_RefCapturingModel, "generate", generate)
    request = dg.SegmentPreviewRequest(
        text="hola", language="es", profile_id="auto-seg:1", segment_id="1")
    asyncio.run(dg.preview_segment("jobX", request))
    assert seen == [(str(clip), "own words")]
