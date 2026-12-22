"""Cohere Transcribe 2 Nano sidecar engine (issue #4814): offline CI coverage.

The real sidecar runs transformers>=5.27 in its own venv; here the parent-side
adapter and the child's pure shaping logic are covered without importing
transformers: registration, install hints, model-id resolution, the offline
preflight repo, the transcribe frame at the protocol boundary (the child is
faked, never spawned), and Whisper-shaped segment aggregation.

App modules resolve at RUNTIME (inside each test): other suites purge
``services.*`` from ``sys.modules`` for DB isolation, and module-level
imports would hold stale class objects depending on collection/run order.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "backend" / "engines" / "cohere_transcribe" / "main.py"


def _ab():
    from services import asr_backend

    return asr_backend


def _backend_cls():
    from services.subprocess_asr import CohereTranscribeBackend

    return CohereTranscribeBackend


def _make():
    return _backend_cls()()


def _load_sidecar():
    spec = importlib.util.spec_from_file_location("cohere_transcribe_sidecar", SIDECAR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── registration + install hint ──────────────────────────────────────────────


def test_registered_in_picker():
    ids = [b["id"] for b in _ab().list_backends()]
    assert "cohere-transcribe" in ids


def test_entry_reports_subprocess_isolation_and_hint():
    (entry,) = [b for b in _ab().list_backends() if b["id"] == "cohere-transcribe"]
    assert entry["isolation_mode"] == "subprocess"
    assert entry["install_hint"]


def test_entry_reports_one_click_install_capability(monkeypatch):
    """The Electron Install button keys off this field; without it the
    documented one-click path renders no button (tts_backend mirrors it).
    The installer's host gate rejects Intel Macs, so both cases are stubbed
    explicitly instead of following the test machine."""
    import platform as platform_mod
    from services import sidecar_install as si

    monkeypatch.setattr(si.sys, "platform", "darwin")
    monkeypatch.setattr(platform_mod, "machine", lambda: "arm64")
    (entry,) = [b for b in _ab().list_backends() if b["id"] == "cohere-transcribe"]
    assert entry["one_click_install"] is True

    # Intel Mac: the pinned torch has no x86_64 macOS build, so the
    # installer is deliberately disabled and the button must stay off.
    monkeypatch.setattr(platform_mod, "machine", lambda: "x86_64")
    (intel,) = [b for b in _ab().list_backends() if b["id"] == "cohere-transcribe"]
    assert intel["one_click_install"] is False


def test_is_available_reports_install_hint_when_absent(monkeypatch):
    monkeypatch.setenv("OMNIVOICE_COHERE_TRANSCRIBE_DIR", "/nonexistent")
    ok, msg = _backend_cls().is_available()
    assert ok is False
    assert "Model Catalogue" in msg


def test_venv_python_names_the_missing_install():
    if _backend_cls()._own_venv_python() is not None:
        pytest.skip("the engine is installed on this machine")
    with pytest.raises(RuntimeError, match="Model Catalogue"):
        _backend_cls().venv_python()


# ── model id resolution + offline preflight ──────────────────────────────────


def test_default_model_id(monkeypatch):
    monkeypatch.delenv("ASR_MODEL_COHERE_TRANSCRIBE", raising=False)
    assert _ab().cohere_transcribe_model_id() == "CohereLabs/cohere-transcribe-2.0-nano"


def test_env_pin_is_authoritative(monkeypatch):
    monkeypatch.setenv("ASR_MODEL_COHERE_TRANSCRIBE", "example/custom-nano")
    assert _ab().cohere_transcribe_model_id() == "example/custom-nano"
    assert _ab()._offline_asr_repo("cohere-transcribe") == "example/custom-nano"


def test_sidecar_errors_without_the_spawn_env(monkeypatch):
    """No installed snapshot, no Hub fallback: the child fails the frame with
    the typed error op instead of downloading (the app pins curated revisions;
    #2583 documents the unbounded hub-HEAD stall)."""
    from services.subprocess_asr import COHERE_MODEL_PATH_ENV

    sidecar = _load_sidecar()
    assert sidecar.MODEL_PATH_ENV == COHERE_MODEL_PATH_ENV
    monkeypatch.delenv(COHERE_MODEL_PATH_ENV, raising=False)
    with pytest.raises(RuntimeError, match=COHERE_MODEL_PATH_ENV):
        sidecar._load()


def test_preflight_names_the_missing_repo(monkeypatch):
    """A catalogued, not-installed selection yields the typed 409 payload."""
    monkeypatch.delenv("ASR_MODEL_COHERE_TRANSCRIBE", raising=False)
    monkeypatch.setattr(_ab(), "_repo_installed", lambda repo, **kw: False)
    payload = _ab().asr_model_missing_error(backend_id="cohere-transcribe")
    assert payload["error"] == "asr_model_missing"
    assert payload["missing_repo_id"] == "CohereLabs/cohere-transcribe-2.0-nano"


def test_installed_weights_reach_the_sidecar_through_the_spawn_env(monkeypatch):
    from services.subprocess_asr import COHERE_DEVICE_ENV, COHERE_MODEL_PATH_ENV

    monkeypatch.setattr(
        "api.routers.setup.models.installed_snapshot_path",
        lambda repo_id: (
            f"/snapshots/{repo_id}"
            if repo_id == _ab()._COHERE_TRANSCRIBE_DEFAULT else None
        ),
    )
    monkeypatch.setattr("services.model_manager.get_best_device", lambda: "mps")
    backend = _make()
    # The weights path and the parent-resolved device family ride together.
    assert backend.extra_spawn_env() == {
        COHERE_DEVICE_ENV: "mps",
        "HF_HUB_OFFLINE": "1",
        COHERE_MODEL_PATH_ENV: f"/snapshots/{_ab()._COHERE_TRANSCRIBE_DEFAULT}",
    }
    monkeypatch.setattr(
        "api.routers.setup.models.installed_snapshot_path", lambda repo_id: None
    )
    # No snapshot, no path: the env key is absent, not a bogus value. The
    # device family is still resolved and sent.
    assert backend.extra_spawn_env() == {COHERE_DEVICE_ENV: "mps", "HF_HUB_OFFLINE": "1"}


def test_spawn_env_drops_stale_shell_values(monkeypatch):
    """parent_owned_env clears an inherited export exactly when the engine
    omits the key, so a stale value never reaches the child."""
    from services.subprocess_asr import COHERE_DEVICE_ENV, COHERE_MODEL_PATH_ENV

    monkeypatch.setattr(
        "api.routers.setup.models.installed_snapshot_path", lambda repo_id: "/snapshots/x"
    )
    monkeypatch.setattr("services.model_manager.get_best_device", lambda: "mps")
    backend = _make()
    env = {COHERE_MODEL_PATH_ENV: "/stale", COHERE_DEVICE_ENV: "cuda"}
    backend._apply_engine_env(env)
    assert env[COHERE_MODEL_PATH_ENV] == "/snapshots/x"
    assert env[COHERE_DEVICE_ENV] == "mps"
    # No snapshot resolved: the stale path is dropped, not kept.
    monkeypatch.setattr(
        "api.routers.setup.models.installed_snapshot_path", lambda repo_id: None
    )
    env = {COHERE_MODEL_PATH_ENV: "/stale"}
    backend._apply_engine_env(env)
    assert COHERE_MODEL_PATH_ENV not in env

def test_translation_is_refused():
    assert _make().supports_translation() is False


# ── the transcribe op at the protocol boundary (child faked) ─────────────────


class _FakeChild:
    """Stands in for the sidecar: records the frame, replays one reply."""

    def __init__(self, result):
        self.sent = []
        self._result = result

    def install(self, monkeypatch, backend):
        monkeypatch.setattr(backend, "_spawn", lambda: None)
        monkeypatch.setattr(backend, "_make_room_before_first_request", lambda proc: None)
        monkeypatch.setattr(backend, "_send", lambda frame: self.sent.append(frame))
        monkeypatch.setattr(backend, "_recv_with_timeout", lambda timeout_s: {
            "op": "segments", "result": self._result,
        })
        return self


def _backend(monkeypatch, result):
    import numpy as np

    monkeypatch.setattr(_ab(), "_decode_audio_16k_mono", lambda path: np.zeros(160, np.float32))
    backend = _make()
    child = _FakeChild(result).install(monkeypatch, backend)
    return backend, child


def test_transcribe_frame_and_result_shape(monkeypatch, tmp_path):
    result = {
        "segments": [{"text": "ciao", "start": 0.0, "end": 1.0,
                      "words": [{"text": "ciao", "start": 0.0, "end": 1.0}]}],
        "language": "it",
    }
    backend, child = _backend(monkeypatch, result)
    audio = str(tmp_path / "clip.wav")
    out = backend.transcribe(audio, language="it")
    (frame,) = child.sent
    assert frame["op"] == "transcribe"
    assert frame["audio_path"] != audio and frame["audio_path"].endswith(".wav")
    assert not Path(frame["audio_path"]).exists()  # removed after the call
    assert frame["word_timestamps"] is True
    assert frame["request_options"] == {"language": "it"}
    assert out["language"] == "it"
    assert out["segments"] == result["segments"]
    # Dub reads chunks; the base derives them from segments (#2786).
    assert out["chunks"] == [{"text": "ciao", "timestamp": (0.0, 1.0)}]


def test_word_timestamps_flag_propagates(monkeypatch, tmp_path):
    result = {"segments": [{"text": "hi", "start": 0.0, "end": 0.5}], "language": None}
    backend, child = _backend(monkeypatch, result)
    audio = str(tmp_path / "clip.wav")
    backend.transcribe(audio, word_timestamps=False)
    (frame,) = child.sent
    assert frame["word_timestamps"] is False


def test_auto_language_stays_unset_in_the_frame(monkeypatch, tmp_path):
    result = {"segments": [{"text": "ciao"}], "language": None}
    backend, child = _backend(monkeypatch, result)
    audio = str(tmp_path / "clip.wav")
    out = backend.transcribe(audio)
    (frame,) = child.sent
    assert "request_options" not in frame
    assert out["language"] is None


# ── child-side pure logic (no transformers) ──────────────────────────────────


def _stub_probe(cuda, mps):
    return SimpleNamespace(
        float16="fp16",
        float32="fp32",
        cuda=SimpleNamespace(is_available=lambda: cuda),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
    )


def test_pick_device_honours_an_explicit_cpu():
    sidecar = _load_sidecar()
    assert sidecar._pick_device("cpu", _stub_probe(True, True)) == ("cpu", "fp32")


def test_pick_device_verifies_the_env_family_in_this_torch():
    """The parent's answer names the PARENT's host; this venv's torch may not
    be built for it (CPU-only on Windows AMD), so "cuda"/"mps" are honoured
    only when torch confirms them here and the probe decides otherwise."""
    sidecar = _load_sidecar()
    # Supported by this torch: honoured.
    assert sidecar._pick_device("cuda", _stub_probe(True, False)) == ("cuda", "fp16")
    assert sidecar._pick_device("mps", _stub_probe(False, True)) == ("mps", "fp16")
    # Not supported by this torch: fall through to the probe.
    assert sidecar._pick_device("cuda", _stub_probe(False, False)) == ("cpu", "fp32")
    assert sidecar._pick_device("mps", _stub_probe(False, False)) == ("cpu", "fp32")
    # The parent said cuda on an MPS-only child: the child's own mps wins.
    assert sidecar._pick_device("cuda", _stub_probe(False, True)) == ("mps", "fp16")
    # Unknown family: the probe decides.
    assert sidecar._pick_device(None, _stub_probe(True, False)) == ("cuda", "fp16")
    assert sidecar._pick_device(None, _stub_probe(False, True)) == ("mps", "fp16")
    assert sidecar._pick_device(None, _stub_probe(False, False)) == ("cpu", "fp32")
    # xpu or a DirectML device string is not a family the child maps.
    assert sidecar._pick_device("xpu", _stub_probe(True, False)) == ("cuda", "fp16")


def _stub_decode_sidecar(monkeypatch, aligned):
    """A sidecar whose _load answers stubs shaped like transformers 5.27: the
    processor aggregates chunks itself and returns one per-audio alignment."""
    sidecar = _load_sidecar()
    calls = {}
    inputs = {
        "audio_chunk_index": [(0, None)],
        "attention_mask": object(),
    }
    processor = SimpleNamespace(
        apply_transcription_request=lambda audio_path, language=None: SimpleNamespace(
            to=lambda device, dtype: inputs
        ),
        decode=lambda sequences, skip_special_tokens, audio_chunk_index=None: (
            calls.setdefault("decode", []).append(audio_chunk_index) or [aligned["text"]]
        ),
        align_word_timestamps=lambda *args, **kwargs: (
            calls.setdefault("align", []).append(kwargs) or [aligned]
        ),
    )
    model = SimpleNamespace(
        device="cpu", dtype="fp32",
        generate=lambda **kwargs: (
            calls.setdefault("generate", []).append(kwargs)
            or SimpleNamespace(sequences="", alignment_logits=object())
        ),
    )
    monkeypatch.setattr(sidecar, "_load", lambda: (processor, model))
    monkeypatch.setattr(sidecar, "_read_wav", lambda path: "samples")
    return sidecar, calls


def test_num_beams_is_never_sent(monkeypatch, tmp_path):
    """Beam widths are unsupported in this engine by design: the model card
    requires greedy decoding wherever timestamps come from alignment logits
    (Transformers 5.27 rejects return_alignment_logits=True with num_beams>1),
    so no decode option maps and a decode_options beam_size is ignored."""
    sidecar, calls = _stub_decode_sidecar(monkeypatch, {
        "text": "ciao", "chunks": [{"text": "ciao", "timestamp": (0.0, 1.0)}],
        "unaligned_words": [], "alignment_error": None,
    })
    sidecar._transcribe(
        str(tmp_path / "a.wav"), False, "it", {"beam_size": 4, "best_of": 5}
    )
    sidecar._transcribe(str(tmp_path / "a.wav"), False, "it", {})
    for kwargs in calls["generate"]:
        assert "num_beams" not in kwargs
        assert kwargs["return_alignment_logits"] is True


def test_processor_aggregation_shapes_the_whisper_segment(monkeypatch, tmp_path):
    """The processor's documented aggregation (audio_chunk_index) does the
    chunk-offset work itself; the child only shapes its per-audio alignment
    into the Whisper segment the parent reads."""
    sidecar, calls = _stub_decode_sidecar(monkeypatch, {
        "text": "hello world. ancora",
        "chunks": [
            {"text": "hello", "timestamp": (0.0, 0.3)},
            {"text": "world.", "timestamp": (0.4, 0.8)},
            # The processor already shifted this chunk's words by its start.
            {"text": "ancora", "timestamp": (1.1, 1.5)},
        ],
        "unaligned_words": [],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, "it")
    # Both aggregation entry points receive the chunk index from the inputs.
    assert calls["decode"][0] == [(0, None)]
    assert calls["align"][0]["audio_chunk_index"] == [(0, None)]
    # Sentence-terminal punctuation splits the joined text into cue-sized
    # segments; Dub QC matches cues against segments, so one spanning
    # segment would score every cue at full drift.
    first, second = result["segments"]
    assert first["text"] == "hello world."
    assert first["start"] == 0.0 and first["end"] == 0.8
    assert [w["text"] for w in first["words"]] == ["hello", "world."]
    assert second["text"] == "ancora"
    assert second["start"] == 1.1 and second["end"] == 1.5
    assert [w["text"] for w in second["words"]] == ["ancora"]
    # The Whisper contract: every spoken cue carries real ASR timing.
    assert _ab().has_recognition_timestamps({"segments": result["segments"]}) is True


def test_unaligned_words_stay_in_the_transcript(monkeypatch, tmp_path):
    """The aligner leaves the words it cannot time out of chunks ({"text",
    "index"}): they are interleaved back at their index so the transcript
    keeps speaking order, per the language's join rule, and every entry in
    the per-word list carries interpolated bounds (consumers rebuild the
    transcript from that list, so an untimed entry would vanish)."""
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "hello world. ancora forse",
        "chunks": [
            {"text": "hello", "timestamp": (0.0, 0.3)},
            {"text": "world.", "timestamp": (0.4, 0.8)},
            {"text": "ancora", "timestamp": (1.1, 1.5)},
        ],
        "unaligned_words": [{"text": "forse", "index": 3}],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, "it")
    first, second = result["segments"]
    assert first["text"] == "hello world."
    assert second["text"] == "ancora forse"
    # The trailing untimed word lands at the last timed end (no duration
    # in the request frame): zero-width at 1.5, after ancora's own bound.
    assert second["words"] == [
        {"text": "ancora", "start": 1.1, "end": 1.5},
        {"text": "forse", "start": 1.5, "end": 1.5},
    ]

    # A middle word keeps its speaking position instead of moving to the end.
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "we really need help",
        "chunks": [
            {"text": "we", "timestamp": (0.0, 0.2)},
            {"text": "need", "timestamp": (0.5, 0.7)},
            {"text": "help", "timestamp": (0.9, 1.2)},
        ],
        "unaligned_words": [{"text": "really", "index": 1}],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, "it")
    (segment,) = result["segments"]
    assert segment["text"] == "we really need help"
    # The midpoint between "we" (end 0.2) and "need" (start 0.5) anchors the
    # untimed word: zero-width at 0.35, in speaking order.
    assert segment["words"] == [
        {"text": "we", "start": 0.0, "end": 0.2},
        {"text": "really", "start": 0.35, "end": 0.35},
        {"text": "need", "start": 0.5, "end": 0.7},
        {"text": "help", "start": 0.9, "end": 1.2},
    ]

    # A sentence terminal before an untimed word still splits: the terminal
    # flag outlives the interleaved word instead of being masked by it.
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "hello world. pero ancora",
        "chunks": [
            {"text": "hello", "timestamp": (0.0, 0.3)},
            {"text": "world.", "timestamp": (0.4, 0.8)},
            {"text": "ancora", "timestamp": (1.1, 1.5)},
        ],
        "unaligned_words": [{"text": "pero", "index": 2}],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, "it")
    first, second = result["segments"]
    assert first["text"] == "hello world."
    assert second["text"] == "pero ancora"
    # A leading untimed word (no timed word precedes it in its group) gets
    # the next timed word's start: zero-width at 1.1.
    assert second["words"] == [
        {"text": "pero", "start": 1.1, "end": 1.1},
        {"text": "ancora", "start": 1.1, "end": 1.5},
    ]

    # An index beyond every chunk slot degrades to the end instead of
    # failing the frame (defensive against a future 5.x indexing change).
    merged = sidecar._merge_unaligned(
        [{"text": "a", "start": 0.0, "end": 0.2}], [{"text": "x", "index": 9}]
    )
    assert merged == [{"text": "a", "start": 0.0, "end": 0.2}, {"text": "x"}]

    # zh glues without a space, like the segment text it sits in.
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "今天天气很好。我们",
        "chunks": [
            {"text": "今天", "timestamp": (0.0, 0.3)},
            {"text": "天气", "timestamp": (0.4, 0.6)},
            {"text": "很好。", "timestamp": (0.7, 0.9)},
        ],
        "unaligned_words": [{"text": "我们", "index": 3}],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, "zh")
    # The CJK terminal 。 splits; the trailing unaligned word folds into the
    # bounded sentence segment so every segment keeps the timing contract.
    (segment,) = result["segments"]
    assert segment["text"] == "今天天气很好。我们"
    assert segment["words"] == [
        {"text": "今天", "start": 0.0, "end": 0.3},
        {"text": "天气", "start": 0.4, "end": 0.6},
        {"text": "很好。", "start": 0.7, "end": 0.9},
        {"text": "我们", "start": 0.9, "end": 0.9},
    ]
    assert segment["start"] == 0.0 and segment["end"] == 0.9
    assert _ab().has_recognition_timestamps(result) is True


def test_split_words_into_segments_pure_cases():
    """Punctuation and silence gaps split; neither present means no split;
    zh/ja word texts join without spaces, every other language with them."""
    sidecar = _load_sidecar()

    def word(text, start, end):
        return {"text": text, "start": start, "end": end}

    # Punctuation split: the terminal word closes its segment.
    segments = sidecar._split_words_into_segments(
        [word("hello", 0.0, 0.3), word("world.", 0.4, 0.8), word("ancora", 1.1, 1.5)]
    )
    assert segments == [
        {"text": "hello world.", "start": 0.0, "end": 0.8,
         "words": [word("hello", 0.0, 0.3), word("world.", 0.4, 0.8)]},
        {"text": "ancora", "start": 1.1, "end": 1.5, "words": [word("ancora", 1.1, 1.5)]},
    ]

    # Gap split: more than 0.8 s of silence starts a new segment.
    segments = sidecar._split_words_into_segments(
        [word("hello", 0.0, 0.3), word("world", 1.2, 1.5)]
    )
    assert [s["text"] for s in segments] == ["hello", "world"]
    assert segments[1]["start"] == 1.2

    # No split: no terminal punctuation, gap at or under 0.8 s.
    segments = sidecar._split_words_into_segments(
        [word("hello", 0.0, 0.3), word("world", 1.1, 1.5)]
    )
    assert segments == [
        {"text": "hello world", "start": 0.0, "end": 1.5,
         "words": [word("hello", 0.0, 0.3), word("world", 1.1, 1.5)]},
    ]

    # zh/ja: the model times token by token and the language is written
    # without spaces, so no space is inserted anywhere in the joined text.
    segments = sidecar._split_words_into_segments(
        [word("今天", 0.0, 0.3), word("天气", 0.4, 0.6), word("很好。", 0.7, 0.9),
         word("我们", 1.8, 2.0)],
        "zh",
    )
    assert [s["text"] for s in segments] == ["今天天气很好。", "我们"]

    # A spaced language asked explicitly joins the same way as None.
    segments = sidecar._split_words_into_segments(
        [word("ciao", 0.0, 0.3), word("mondo", 0.4, 0.6)], "it"
    )
    assert segments[0]["text"] == "ciao mondo"


def test_interpolate_unaligned_bounds():
    """Untimed words get zero-width interpolated bounds: the midpoint between
    the neighbouring timed words (mid word, or the next timed start when none
    precedes), the midpoint with the audio duration when a word trails the
    last timed word, else the last timed end. Interpolation runs after the
    group split, so gap splitting still reads only real timing."""
    sidecar = _load_sidecar()

    def word(text, start, end):
        return {"text": text, "start": start, "end": end}

    def unaligned(text):
        return {"text": text}

    # Mid word: midpoint between the previous end (0.2) and next start (0.5).
    # Consecutive untimed words share the same midpoint, in speaking order.
    group = [
        word("we", 0.0, 0.2), unaligned("really"), unaligned("truly"),
        word("need", 0.5, 0.7),
    ]
    assert sidecar._interpolate_unaligned(group) == [
        word("we", 0.0, 0.2),
        {"text": "really", "start": 0.35, "end": 0.35},
        {"text": "truly", "start": 0.35, "end": 0.35},
        word("need", 0.5, 0.7),
    ]

    # Leading word: no timed word precedes it, so it rides at the next
    # timed word's start instead of inventing an earlier bound.
    group = [unaligned("pero"), word("ancora", 1.1, 1.5)]
    assert sidecar._interpolate_unaligned(group) == [
        {"text": "pero", "start": 1.1, "end": 1.1},
        word("ancora", 1.1, 1.5),
    ]

    # Trailing word: zero-width at the last timed end.
    assert sidecar._interpolate_unaligned(
        [word("ancora", 1.1, 1.5), unaligned("forse")]
    ) == [word("ancora", 1.1, 1.5), {"text": "forse", "start": 1.5, "end": 1.5}]

    # No timed anchor on either side: the word stays untimed (an all-untimed
    # group, which _transcribe never produces for a non-empty chunks list).
    assert sidecar._interpolate_unaligned([unaligned("…")]) == [{"text": "…"}]


def test_untimed_request_keeps_segment_bounds_and_omits_the_words_list(monkeypatch, tmp_path):
    """word_timestamps=False drops the per-word detail but never the segment
    timing: SRT/VTT export (openai_compat) and Dub QC drift scoring read the
    start/end bounds, and zero bounds would score 1.0 drift on every segment."""
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "hello world",
        "chunks": [
            {"text": "hello", "timestamp": (0.0, 0.3)},
            {"text": "world", "timestamp": (0.4, 0.8)},
        ],
        "unaligned_words": [],
        "alignment_error": None,
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), False, "it")
    (segment,) = result["segments"]
    assert segment == {"text": "hello world", "start": 0.0, "end": 0.8}
    assert _ab().has_recognition_timestamps({"segments": result["segments"]}) is True


def test_untimed_alignment_keeps_text_and_names_the_error(monkeypatch, tmp_path):
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": "…",
        "chunks": [],
        "unaligned_words": [{"text": "…", "index": 0}],
        "alignment_error": "no placement of the word boundaries keeps the words in order",
    })
    result = sidecar._transcribe(str(tmp_path / "clip.wav"), True, None)
    (segment,) = result["segments"]
    assert segment == {
        "text": "…",
        "alignment_error": "no placement of the word boundaries keeps the words in order",
    }
    assert _ab().has_recognition_timestamps({"segments": result["segments"]}) is False


# ── provisioning spec ────────────────────────────────────────────────────────


def test_sidecar_spec_installs_dependencies_not_weights():
    from services import sidecar_install as si

    spec = si.get_spec("cohere-transcribe")
    assert spec is not None
    assert spec.has_source is False
    assert spec.probe_module == "transformers"
    # Weights ride the Model Catalogue snapshot; the installer must not
    # double-download them.
    assert spec.weights_repo_id is None
    requirements = Path(si._COHERE_TRANSCRIBE_REQUIREMENTS)
    assert requirements.is_file()
    text = requirements.read_text(encoding="utf-8")
    assert "transformers[torch,audio]==5.27.1" in text
    assert "torchcodec\n" not in text.replace("No torchcodec:", "")


# ── review hardening: pins, decode, cue text, cancellation ───────────────────


def test_model_revision_is_one_pin_everywhere():
    from services.hf_revisions import revision_for

    sidecar = _load_sidecar()
    assert sidecar.MODEL_REVISION == revision_for(_ab()._COHERE_TRANSCRIBE_DEFAULT)


def test_weights_load_pinned_and_local_only(monkeypatch):
    sidecar = _load_sidecar()
    calls = []

    class _Loader:
        def __init__(self, *a, **k):
            self.a = a

        @classmethod
        def from_pretrained(cls, source, **kwargs):
            calls.append((source, kwargs))
            return SimpleNamespace(to=lambda *a, **k: SimpleNamespace(eval=lambda: None))

    monkeypatch.setitem(sys.modules, "torch", _stub_probe(False, False))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        AutoProcessor=_Loader, AutoModelForSpeechSeq2Seq=_Loader))
    monkeypatch.setenv("OMNIVOICE_COHERE_MODEL_PATH", "/snap")
    sidecar._load()
    assert calls == [("/snap", {"revision": sidecar.MODEL_REVISION, "local_files_only": True})] * 2


def test_m4a_is_decoded_by_the_app_into_pcm(monkeypatch, tmp_path):
    """The child gets 16 kHz mono PCM whatever container the user picked."""
    import wave

    import numpy as np

    backend, child = _backend(monkeypatch, {"segments": [], "language": None})
    decoded = []
    monkeypatch.setattr(_ab(), "_decode_audio_16k_mono", lambda path: (
        decoded.append(path) or np.array([0.0, 0.5, -1.0], np.float32)))
    seen = {}

    def send(frame):
        with wave.open(frame["audio_path"], "rb") as wav:
            seen["format"] = (wav.getframerate(), wav.getnchannels(), wav.getsampwidth())
        seen["samples"] = _load_sidecar()._read_wav(frame["audio_path"]).tolist()

    monkeypatch.setattr(backend, "_send", send)
    backend.transcribe(str(tmp_path / "memo.m4a"))
    assert decoded == [str(tmp_path / "memo.m4a")]
    assert seen == {"format": (16000, 1, 2), "samples": [0.0, 0.5, -1.0]}


def test_cancelling_stops_the_child_and_is_not_a_crash(monkeypatch, tmp_path):
    import threading

    from services import inference_cancellation as ic

    backend, child = _backend(monkeypatch, {"segments": []})
    killed = threading.Event()
    backend._proc = SimpleNamespace(pid=0, poll=lambda: None, kill=killed.set,
                                    wait=lambda timeout=None: 0)
    control = ic.InferenceCancellation()

    def wait_for_reply(timeout_s):
        control.cancel()
        assert killed.wait(5), "the child outlived the cancelled request"
        raise RuntimeError("sidecar closed")

    monkeypatch.setattr(backend, "_recv_with_timeout", wait_for_reply)
    with control.activate(), pytest.raises(ic.InferenceCancelled):
        backend.transcribe(str(tmp_path / "a.wav"))


def _cues(monkeypatch, tmp_path, text, chunks, language=None, unaligned=(), words=False):
    sidecar, _ = _stub_decode_sidecar(monkeypatch, {
        "text": text,
        "chunks": [{"text": t, "timestamp": (s, e)} for t, s, e in chunks],
        "unaligned_words": [{"text": t, "index": i} for t, i in unaligned],
        "alignment_error": None,
    })
    return sidecar._transcribe(str(tmp_path / "a.wav"), words, language)["segments"]


@pytest.mark.parametrize("language", [None, "auto", "zh-CN", "ja"])
def test_cjk_text_is_never_spaced_apart(monkeypatch, tmp_path, language):
    """Auto and regional codes must not put spaces between Chinese tokens, and
    punctuation the aligner leaves out of its words stays in the cue."""
    (first, second) = _cues(monkeypatch, tmp_path, "今天好。我们走", [
        ("今天", 0.0, 0.4), ("好", 0.4, 0.8), ("我们", 0.9, 1.3), ("走", 1.3, 1.6),
    ], language)
    assert (first["text"], second["text"]) == ("今天好。", "我们走")
    assert (first["start"], first["end"], second["start"]) == (0.0, 0.8, 0.9)


def test_text_that_cannot_be_located_still_joins_cjk_without_spaces(monkeypatch, tmp_path):
    (segment,) = _cues(monkeypatch, tmp_path, "", [("今天", 0.0, 0.4), ("好", 0.4, 0.8)])
    assert segment["text"] == "今天好"


def test_no_cue_runs_past_the_length_cap(monkeypatch, tmp_path):
    """Unpunctuated, gapless speech must not reach Dub QC as one segment."""
    words = [(f"w{i}", float(i), i + 1.0) for i in range(35)]
    segments = _cues(monkeypatch, tmp_path, " ".join(w for w, _, _ in words), words)
    assert len(segments) == 4
    assert all(s["end"] - s["start"] <= 10.0 for s in segments)
    assert " ".join(s["text"] for s in segments) == " ".join(w for w, _, _ in words)


def test_a_decimal_point_does_not_end_a_cue(monkeypatch, tmp_path):
    (segment,) = _cues(monkeypatch, tmp_path, "version 3.5 shipped", [
        ("version", 0.0, 0.3), ("3", 0.3, 0.5), ("5", 0.5, 0.7), ("shipped", 0.7, 1.0),
    ], words=True)
    assert segment["text"] == "version 3.5 shipped"
    assert [w["text"] for w in segment["words"]] == ["version", "3.5", "shipped"]
    assert (segment["words"][1]["start"], segment["words"][1]["end"]) == (0.3, 0.7)


@pytest.mark.parametrize("text, chunks, spoken", [
    ("Well-known, it's 3.5.", ["Well", "known", "it's", "3", "5"], ["Well-known,", "it's", "3.5."]),
    ("Dijo: \u00abhola\u00bb. \u00bfQu\u00e9 tal?", ["Dijo", "hola", "Qu\u00e9", "tal"],
     ["Dijo:", "\u00abhola\u00bb.", "\u00bfQu\u00e9", "tal?"]),
    ("a - b", ["a", "b"], ["a -", "b"]),
    ("\u4eca\u5929\u597d\u3002\u6211\u4eec\u8d70", ["\u4eca\u5929", "\u597d", "\u6211\u4eec", "\u8d70"],
     ["\u4eca\u5929", "\u597d\u3002", "\u6211\u4eec", "\u8d70"]),
])
def test_a_transcript_rebuilt_from_words_keeps_its_punctuation(monkeypatch, tmp_path, text, chunks, spoken):
    """Dub rebuilds its text from the words, not from the segment text."""
    from services.segmentation import _join_text

    segments = _cues(monkeypatch, tmp_path, text,
                     [(t, i * 0.2, i * 0.2 + 0.2) for i, t in enumerate(chunks)], words=True)
    words = [w["text"] for s in segments for w in s["words"]]
    assert words == spoken
    assert _join_text(words) == text


def test_silence_yields_no_segments(monkeypatch, tmp_path):
    assert _cues(monkeypatch, tmp_path, "", []) == []


def test_the_model_is_never_a_recommended_download():
    from services.model_catalogue import _load_models_from_yaml

    (row,) = [m for m in _load_models_from_yaml() if m["repo_id"] == _ab()._COHERE_TRANSCRIBE_DEFAULT]
    assert not row.get("curated_on") and not row.get("required")


def test_the_callers_option_filter_keeps_an_explicit_language():
    from services.asr_backend import transcribe_request_kwargs
    from services.subprocess_asr import CohereTranscribeBackend

    backend = CohereTranscribeBackend.__new__(CohereTranscribeBackend)
    assert transcribe_request_kwargs(backend, {"language": "fr", "task": "translate"}) == {"language": "fr"}
