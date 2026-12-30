"""Karaoke word-highlight caption burn-in (Export → Video → Hardsub → Karaoke).

Pure/unit tier — no GPU, no ffmpeg run:

  - ``services.karaoke_ass.build_ass``: header/style shape, ``\\k``/``\\kf``
    tag timing from persisted words, even-split fallback (old jobs and
    translated tracks whose persisted ASR words no longer spell the display
    text), escaping, and the dual-layout contract (unsupported → ValueError);
  - word persistence at transcribe time (``services.segmentation``): segments
    carry ``words`` [{text, start, end}], merges CONCATENATE word lists, the
    speaker re-split gives each piece only its own words;
  - ``scale_words`` linear mapping for Smart Fit fitted cues;
  - ``/dub/download?burn_subs=1&karaoke=1``: the mocked ffmpeg argv burns via
    the ``ass=`` filter AFTER the same graph position the SRT burn uses, the
    temp basename is plain ASCII, and the line path stays byte-identical when
    karaoke is off (or when dual forces the line layout).
"""
from __future__ import annotations

import os
import re
import uuid

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")

from services.karaoke_ass import (
    _ass_escape,
    build_ass,
    even_split_words,
    scale_words,
)


# ---------------------------------------------------------------------------
# build_ass — script shape
# ---------------------------------------------------------------------------

def _cues():
    return [
        {"id": "a", "start": 0.0, "end": 2.0, "text": "Hello world",
         "words": [{"text": "Hello", "start": 0.0, "end": 0.8},
                   {"text": "world", "start": 1.0, "end": 2.0}]},
        {"id": "b", "start": 3.0, "end": 5.0, "text": "General Kenobi"},
    ]


class TestBuildAssShape:
    def test_header_has_one_default_style_and_play_res(self):
        script = build_ass(_cues())
        assert script.startswith("[Script Info]")
        assert "PlayResX: 1920" in script and "PlayResY: 1080" in script
        assert script.count("Style: Default,") == 1
        assert "[V4+ Styles]" in script and "[Events]" in script

    def test_custom_play_res(self):
        script = build_ass(_cues(), play_res=(1280, 720))
        assert "PlayResX: 1280" in script and "PlayResY: 720" in script

    def test_one_dialogue_per_cue_with_ass_times(self):
        script = build_ass(_cues())
        dialogues = [l for l in script.splitlines() if l.startswith("Dialogue:")]
        assert len(dialogues) == 2
        assert dialogues[0].startswith("Dialogue: 0,0:00:00.00,0:00:02.00,Default,")
        assert dialogues[1].startswith("Dialogue: 0,0:00:03.00,0:00:05.00,Default,")

    def test_empty_and_blank_cues_skipped(self):
        script = build_ass([{"start": 0, "end": 1, "text": "  "}, {"start": 1, "end": 2, "text": ""}])
        assert "Dialogue:" not in script

    def test_dual_layout_is_a_contract_violation(self):
        # Dual karaoke is out of scope — callers must keep the SRT line burn.
        with pytest.raises(ValueError):
            build_ass(_cues(), dual=True)


# ---------------------------------------------------------------------------
# build_ass — karaoke tag timing
# ---------------------------------------------------------------------------

class TestKaraokeTags:
    def test_persisted_words_drive_kf_durations(self):
        script = build_ass(_cues())
        line = next(l for l in script.splitlines() if "Hello" in l)
        # word "Hello": sweep until "world" starts (1.0 - 0.0 = 100 cs);
        # word "world": sweep to the cue end (2.0 - 1.0 = 100 cs).
        assert "{\\kf100}Hello {\\kf100}world" in line

    def test_lead_in_gap_gets_plain_k_tag(self):
        cue = {"start": 0.0, "end": 2.0, "text": "Hi there",
               "words": [{"text": "Hi", "start": 0.5, "end": 1.0},
                         {"text": "there", "start": 1.0, "end": 2.0}]}
        script = build_ass([cue])
        assert "{\\k50}{\\kf50}Hi {\\kf100}there" in script

    def test_even_split_fallback_without_words(self):
        script = build_ass([{"start": 3.0, "end": 5.0, "text": "General Kenobi"}])
        assert "{\\kf100}General {\\kf100}Kenobi" in script

    def test_translated_cue_falls_back_to_even_split(self):
        # Persisted ASR words are SOURCE-language tokens; after translation
        # they no longer spell the display text — display text must win.
        cue = {"start": 0.0, "end": 2.0, "text": "Hallo Welt",
               "words": [{"text": "Hello", "start": 0.0, "end": 0.5},
                         {"text": "world", "start": 0.5, "end": 2.0}]}
        script = build_ass([cue])
        assert "Hello" not in script
        assert "{\\kf100}Hallo {\\kf100}Welt" in script

    @pytest.mark.parametrize("text, words, expected", [
        # Chinese and Thai are written unspaced; every word keeps its own time.
        ("\u4eca\u5929\u5929\u6c14\u5f88\u597d\u3002",
         ["\u4eca\u5929", "\u5929\u6c14", "\u5f88\u597d\u3002"],
         "{\\kf20}\u4eca\u5929{\\kf30}\u5929\u6c14{\\kf150}\u5f88\u597d\u3002"),
        ("\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35\u0e04\u0e23\u0e31\u0e1a\u0e04\u0e38\u0e13",
         ["\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35", "\u0e04\u0e23\u0e31\u0e1a", "\u0e04\u0e38\u0e13"],
         "{\\kf20}\u0e2a\u0e27\u0e31\u0e2a\u0e14\u0e35{\\kf30}\u0e04\u0e23\u0e31\u0e1a{\\kf150}\u0e04\u0e38\u0e13"),
        # Mixed scripts: only the spaces in the display text are drawn.
        ("\u6211\u7528 iPhone", ["\u6211", "\u7528", "iPhone"],
         "{\\kf20}\u6211{\\kf30}\u7528 {\\kf150}iPhone"),
    ])
    def test_unspaced_scripts_use_persisted_words(self, text, words, expected):
        times = [0.0, 0.2, 0.5, 2.0]
        cue = {"start": 0.0, "end": 2.0, "text": text,
               "words": [{"text": w, "start": times[i], "end": times[i + 1]}
                         for i, w in enumerate(words)]}
        assert build_ass([cue]).splitlines()[-1].endswith("," + expected)

    def test_words_missing_the_end_of_the_text_fall_back_to_even_split(self):
        cue = {"start": 0.0, "end": 3.0, "text": "one two three",
               "words": [{"text": "one", "start": 0.0, "end": 0.2},
                         {"text": "two", "start": 0.2, "end": 0.4}]}
        assert "{\\kf100}one {\\kf100}two {\\kf100}three" in build_ass([cue])

    def test_malformed_words_fall_back_to_even_split(self):
        cue = {"start": 0.0, "end": 1.0, "text": "Hi there",
               "words": [{"text": "Hi"}, {"text": "there", "start": "x", "end": None}]}
        script = build_ass([cue])
        assert "{\\kf50}Hi {\\kf50}there" in script

    def test_words_clamped_into_cue_span(self):
        cue = {"start": 1.0, "end": 2.0, "text": "Hi there",
               "words": [{"text": "Hi", "start": 0.0, "end": 0.5},
                         {"text": "there", "start": 9.0, "end": 9.5}]}
        script = build_ass([cue])
        line = next(l for l in script.splitlines() if l.startswith("Dialogue:"))
        # No karaoke duration may exceed the 1 s cue.
        assert all(int(cs) <= 100 for cs in re.findall(r"\\kf?(\d+)", line))

    def test_tags_add_up_to_the_cue_length_on_a_long_cue(self):
        # 30 words evenly over 10 s are 33.33 cs each. Rounding every tag on
        # its own gave 30 x 33 = 990 cs, so the sweep ended 0.1 s before the
        # cue did and ran further ahead of the audio with every word.
        text = " ".join(f"w{i}" for i in range(30))
        script = build_ass([{"start": 1.0, "end": 11.0, "text": text}])
        line = next(l for l in script.splitlines() if l.startswith("Dialogue:"))
        durations = [int(cs) for cs in re.findall(r"\\kf?(\d+)", line)]
        assert len(durations) == 30
        assert sum(durations) == 1000
        # Word 15 starts 5 s into the cue on the rounded timeline.
        assert sum(durations[:15]) == 500

    def test_words_starting_in_the_same_centisecond_keep_the_cue_length(self):
        # w1 and w2 both round to 1.50 s. w1 still gets a 1 cs tag, and w2
        # gives that centisecond back, so the tags still end at the cue end.
        cue = {"start": 1.0, "end": 2.0, "text": "w0 w1 w2",
               "words": [{"text": "w0", "start": 1.0, "end": 1.5},
                         {"text": "w1", "start": 1.501, "end": 1.502},
                         {"text": "w2", "start": 1.503, "end": 2.0}]}
        line = next(l for l in build_ass([cue]).splitlines()
                    if l.startswith("Dialogue:"))
        assert "{\\kf50}w0 {\\kf1}w1 {\\kf49}w2" in line

    def test_lead_in_follows_the_rounded_word_start(self):
        # 0.015 s rounds to 2 cs, 1 cs after the 0.01 s cue start, so the
        # sweep waits 1 cs before the first word.
        cue = {"start": 0.01, "end": 1.0, "text": "hi",
               "words": [{"text": "hi", "start": 0.015, "end": 1.0}]}
        line = next(l for l in build_ass([cue]).splitlines()
                    if l.startswith("Dialogue:"))
        assert line.endswith("{\\k1}{\\kf98}hi")

    def test_braces_and_newlines_escaped(self):
        cue = {"start": 0.0, "end": 1.0, "text": "{\\b1}bold\nnext"}
        script = build_ass([cue])
        assert "{\\b1}" not in script.split("[Events]")[1].replace("\\{", "")
        assert "\\{" in script and "\\}" in script
        line = next(l for l in script.splitlines() if l.startswith("Dialogue:"))
        assert "\n" not in line

    @pytest.mark.parametrize("text, expected", [
        # \n, \N and \h are line break and hard space codes in ASS.
        (r"C:\new\hello\Notes", "C:\\\u2060new\\\u2060hello\\\u2060Notes"),
        # No code, so nothing to break up.
        (r"C:\temp\Users", r"C:\temp\Users"),
        (r"\{x\}", r"\\{x\\}"),
    ])
    def test_typed_backslashes_never_form_ass_codes(self, text, expected):
        script = build_ass([{"start": 0.0, "end": 1.0, "text": text}])
        assert script.splitlines()[-1].endswith("{\\kf100}" + expected)

    def test_backslash_before_a_line_break_keeps_the_break(self):
        assert _ass_escape("a\\\nb") == "a\\\\Nb"

    def test_word_ending_in_a_backslash_does_not_expose_the_next_tag(self):
        # Unspaced scripts put the next word's tag right after the backslash;
        # "\{" is a literal brace, so the tag was drawn as text.
        words = ["\u4fa1\u683c\u306f", "\\", "100"]
        cue = {"start": 0.0, "end": 3.0, "text": "".join(words),
               "words": [{"text": w, "start": float(i), "end": float(i + 1)}
                         for i, w in enumerate(words)]}
        assert build_ass([cue]).splitlines()[-1].endswith(
            "{\\kf100}\u4fa1\u683c\u306f{\\kf100}\\\u2060{\\kf100}100")


# ---------------------------------------------------------------------------
# Helpers — even split + Smart Fit word scaling
# ---------------------------------------------------------------------------

class TestWordHelpers:
    def test_even_split_uniform(self):
        words = even_split_words("a b c d", 2.0, 4.0)
        assert [w["text"] for w in words] == ["a", "b", "c", "d"]
        assert words[0]["start"] == pytest.approx(2.0)
        assert words[1]["start"] == pytest.approx(2.5)
        assert words[-1]["end"] == pytest.approx(4.0)

    def test_even_split_empty_text(self):
        assert even_split_words("   ", 0.0, 1.0) == []

    def test_scale_words_linear(self):
        words = [{"text": "a", "start": 1.0, "end": 2.0},
                 {"text": "b", "start": 2.0, "end": 3.0}]
        out = scale_words(words, 1.0, 3.0, 1.0, 3.75)
        assert out[0] == {"text": "a", "start": 1.0, "end": 2.375}
        assert out[1] == {"text": "b", "start": 2.375, "end": 3.75}

    def test_scale_words_degenerate_span_returns_none(self):
        words = [{"text": "a", "start": 1.0, "end": 2.0}]
        assert scale_words(words, 1.0, 1.0, 0.0, 2.0) is None
        assert scale_words(words, 0.0, 2.0, 2.0, 2.0) is None


# ---------------------------------------------------------------------------
# Word persistence at transcribe time (services.segmentation)
# ---------------------------------------------------------------------------

class TestSegmentWordPersistence:
    def test_segment_transcript_persists_words(self):
        from services.segmentation import segment_transcript
        result = {"segments": [{
            "start": 0.0, "end": 2.4,
            "words": [
                {"word": "Hello", "start": 0.0, "end": 0.5},
                {"word": "there", "start": 0.5, "end": 1.0},
                {"word": "General", "start": 1.0, "end": 1.7},
                {"word": "Kenobi.", "start": 1.7, "end": 2.4},
            ],
        }]}
        segs = segment_transcript(result, duration=2.4)
        assert len(segs) == 1
        seg = segs[0]
        assert seg["text"] == "Hello there General Kenobi."
        assert [w["text"] for w in seg["words"]] == ["Hello", "there", "General", "Kenobi."]
        assert seg["words"][0] == {"text": "Hello", "start": 0.0, "end": 0.5}
        # Joined word texts spell the display text — build_ass can use them.
        script = build_ass(segs)
        assert "{\\kf" in script and "Kenobi." in script

    def test_merge_concatenates_word_lists(self):
        from services.segmentation import clean_up_segments
        segs = [
            {"id": "a", "start": 0.0, "end": 1.0, "text": "Hi there",
             "speaker_id": "Speaker 1",
             "words": [{"text": "Hi", "start": 0.0, "end": 0.5},
                       {"text": "there", "start": 0.5, "end": 1.0}]},
            {"id": "b", "start": 1.1, "end": 2.6, "text": "my good friend",
             "speaker_id": "Speaker 1",
             "words": [{"text": "my", "start": 1.1, "end": 1.5},
                       {"text": "good", "start": 1.5, "end": 2.0},
                       {"text": "friend", "start": 2.0, "end": 2.6}]},
        ]
        out = clean_up_segments(segs)
        assert len(out) == 1
        merged = out[0]
        assert merged["text"] == "Hi there my good friend"
        assert [w["text"] for w in merged["words"]] == ["Hi", "there", "my", "good", "friend"]

    def test_merge_with_one_sided_words_never_duplicates(self):
        from services.segmentation import clean_up_segments
        segs = [
            {"id": "a", "start": 0.0, "end": 1.0, "text": "Hi there",
             "speaker_id": "Speaker 1",
             "words": [{"text": "Hi", "start": 0.0, "end": 0.5},
                       {"text": "there", "start": 0.5, "end": 1.0}]},
            {"id": "b", "start": 1.1, "end": 2.6, "text": "my good friend",
             "speaker_id": "Speaker 1"},
        ]
        out = clean_up_segments(segs)
        assert len(out) == 1
        assert [w["text"] for w in out[0]["words"]] == ["Hi", "there"]

    def test_resplit_pieces_carry_only_their_own_words(self):
        from services.segmentation import Word, resplit_segments_by_turns
        seg = {"id": "s1", "start": 0.0, "end": 4.0, "text": "hey you come here",
               "speaker_id": "Speaker 1",
               "words": [{"text": "hey", "start": 0.0, "end": 1.0},
                         {"text": "you", "start": 1.0, "end": 2.0},
                         {"text": "come", "start": 2.0, "end": 3.0},
                         {"text": "here", "start": 3.0, "end": 4.0}]}
        words = [Word(0.0, 1.0, "hey"), Word(1.0, 2.0, "you"),
                 Word(2.0, 3.0, "come"), Word(3.0, 4.0, "here")]
        turns = [{"start": 0.0, "end": 2.0, "speaker": "Speaker 1"},
                 {"start": 2.0, "end": 4.0, "speaker": "Speaker 2"}]
        out = resplit_segments_by_turns([seg], words, turns)
        assert len(out) == 2
        assert [w["text"] for w in out[0]["words"]] == ["hey", "you"]
        assert [w["text"] for w in out[1]["words"]] == ["come", "here"]


# ---------------------------------------------------------------------------
# Export endpoint — karaoke=1 burns via the ass filter (ffmpeg mocked)
# ---------------------------------------------------------------------------

@pytest.fixture()
def burn_env(tmp_path, monkeypatch):
    """A seeded plain (no-retime) dub job + mocked ffmpeg for /dub/download."""
    from api.routers import dub_export as dx
    from services.dub_pipeline import _dub_jobs

    monkeypatch.setattr(dx, "DUB_DIR", str(tmp_path))
    monkeypatch.setattr(dx, "find_ffmpeg", lambda: "ffmpeg")

    calls: list[list[str]] = []

    async def fake_run_ffmpeg(cmd, timeout=0.0, job_id=None):
        calls.append(list(cmd))
        # cmd ends [..., output_path, "-y"] — satisfy the size check.
        with open(cmd[-2], "wb") as f:
            f.write(b"x" * 16)
        return 0, b"", b""

    monkeypatch.setattr(dx, "run_ffmpeg", fake_run_ffmpeg)

    job_id = f"kar_{uuid.uuid4().hex[:8]}"
    job_dir = tmp_path / job_id
    job_dir.mkdir(parents=True)
    video = job_dir / "source.mp4"
    video.write_bytes(b"v" * 16)
    track = job_dir / "dubbed_de.wav"
    track.write_bytes(b"a" * 16)
    job = {
        "video_path": str(video),
        "duration": 4.0,
        "filename": "clip.mp4",
        "segments": [
            {"id": "a", "start": 0.0, "end": 2.0, "text": "Hello world",
             "speaker_id": "Speaker 1",
             "words": [{"text": "Hello", "start": 0.0, "end": 0.9},
                       {"text": "world", "start": 1.0, "end": 2.0}]},
            {"id": "b", "start": 2.0, "end": 4.0, "text": "General Kenobi",
             "text_original": "general kenobi", "speaker_id": "Speaker 1"},
        ],
        "dubbed_tracks": {
            "de": {"path": str(track), "language": "German", "language_code": "de"},
        },
    }
    _dub_jobs[job_id] = job

    from fastapi.testclient import TestClient
    from main import app
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        yield client, job_id, job_dir, calls
    _dub_jobs.pop(job_id, None)


def _filter_graph(cmd: list) -> str:
    assert "-filter_complex" in cmd
    return cmd[cmd.index("-filter_complex") + 1]


class TestKaraokeBurnEndpoint:
    def test_karaoke_burn_uses_ass_filter_and_ascii_temp(self, burn_env):
        client, job_id, job_dir, calls = burn_env
        res = client.get(
            f"/dub/download/{job_id}",
            params={"default_track": "de", "include_tracks": "de",
                    "preserve_bg": 0, "burn_subs": 1, "karaoke": 1},
        )
        assert res.status_code == 200, res.text[:500]
        graph = _filter_graph(calls[-1])
        assert "[0:v]pad=ceil(iw/2)*2:ceil(ih/2)*2,ass='" in graph and ".ass'[vsub]" in graph
        assert "subtitles=" not in graph
        # Windows job dirs are C:\...; doubled backslashes in the quoted
        # filter value are a path ffmpeg cannot open.
        assert "\\\\" not in graph
        ass_files = list((job_dir / "exports").glob("burn_subs_*.ass"))
        assert len(ass_files) == 1
        assert ass_files[0].name.isascii()
        content = ass_files[0].read_text(encoding="utf-8")
        # Persisted words drive segment a; segment b even-splits (old-job path).
        assert "{\\kf100}Hello {\\kf100}world" in content
        assert "{\\kf100}General {\\kf100}Kenobi" in content

    def test_line_burn_stays_srt_when_karaoke_off(self, burn_env):
        client, job_id, job_dir, calls = burn_env
        res = client.get(
            f"/dub/download/{job_id}",
            params={"default_track": "de", "include_tracks": "de",
                    "preserve_bg": 0, "burn_subs": 1},
        )
        assert res.status_code == 200, res.text[:500]
        graph = _filter_graph(calls[-1])
        assert "[0:v]pad=ceil(iw/2)*2:ceil(ih/2)*2,subtitles='" in graph and ".srt'[vsub]" in graph
        assert "ass='" not in graph
        assert list((job_dir / "exports").glob("burn_subs_*.ass")) == []

    def test_dual_forces_line_burn_even_with_karaoke_flag(self, burn_env):
        client, job_id, job_dir, calls = burn_env
        res = client.get(
            f"/dub/download/{job_id}",
            params={"default_track": "de", "include_tracks": "de",
                    "preserve_bg": 0, "burn_subs": 1, "karaoke": 1, "dual": 1},
        )
        assert res.status_code == 200, res.text[:500]
        graph = _filter_graph(calls[-1])
        assert "subtitles='" in graph
        assert "ass='" not in graph

    def test_ass_sidecar_endpoint(self, burn_env):
        client, job_id, _, _ = burn_env
        res = client.get(f"/dub/ass/{job_id}", params={"lang": "de"})
        assert res.status_code == 200
        assert res.text.startswith("[Script Info]")
        assert "{\\kf" in res.text
        disposition = res.headers.get("content-disposition", "")
        assert disposition.startswith("attachment;") and ".ass" in disposition


@pytest.mark.parametrize("bad_time", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("field", ["start", "end"])
def test_nonfinite_word_times_use_even_karaoke_timing(bad_time, field):
    cue = {"text": "Hello world", "start": 0.0, "end": 2.0}
    words = [
        {"text": "Hello", "start": 0.5, "end": 1.0},
        {"text": "world", "start": 1.5, "end": 2.0},
    ]
    words[0][field] = bad_time
    assert build_ass([{**cue, "words": words}]) == build_ass([cue])
