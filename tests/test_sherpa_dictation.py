"""
Tests for the sherpa-onnx live-dictation backend (services/sherpa_dictation.py
+ services/asr_backend.SherpaDictationBackend).

sherpa_onnx is mocked end-to-end so these run in CI without downloading any
model: we assert the dispatch/wiring (right recognizer factory per kind, right
CPU provider) and the output-shape normalisation to OmniVoice's
{chunks, segments, language, text} contract.

Also pins the verified ONNX asset filenames so a silent registry typo (the
streaming zipformer repos use plain `encoder-epoch-99-avg-1.int8.onnx`, NOT a
`-chunk-16-left-64` variant) fails loudly.
"""
import builtins
import os
import sys
import types

import numpy as np
import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")


# ── A fake sherpa_onnx module ────────────────────────────────────────────────


class _FakeStream:
    def __init__(self, owner):
        self._owner = owner
        self._fed = 0
        self._finished = False

    def accept_waveform(self, sr, samples):
        self._fed += len(samples)

    def input_finished(self):
        self._finished = True

    @property
    def result(self):
        # OfflineStream.result.text
        return types.SimpleNamespace(text="hello world", tokens=[], timestamps=[])


class _FakeOfflineRecognizer:
    last_kwargs = None
    factory = None

    def __init__(self, kwargs, factory):
        type(self).last_kwargs = kwargs
        type(self).factory = factory

    @classmethod
    def from_transducer(cls, **kw):
        return cls(kw, "from_transducer")

    @classmethod
    def from_whisper(cls, **kw):
        return cls(kw, "from_whisper")

    def create_stream(self):
        return _FakeStream(self)

    def decode_stream(self, s):
        pass


class _FakeOnlineRecognizer:
    last_kwargs = None
    factory = None

    def __init__(self, kwargs, factory):
        type(self).last_kwargs = kwargs
        type(self).factory = factory
        self._decodes = 0

    @classmethod
    def from_transducer(cls, **kw):
        return cls(kw, "from_transducer")

    @classmethod
    def from_paraformer(cls, **kw):
        return cls(kw, "from_paraformer")

    def create_stream(self):
        return _FakeStream(self)

    def is_ready(self, s):
        # Become "not ready" after one decode pass so loops terminate.
        self._decodes += 1
        return self._decodes <= 1

    def decode_stream(self, s):
        pass

    def get_result(self, s):
        return "hello world"

    def is_endpoint(self, s):
        return False

    def reset(self, s):
        self._decodes = 0


@pytest.fixture
def fake_sherpa(monkeypatch):
    mod = types.ModuleType("sherpa_onnx")
    mod.OfflineRecognizer = _FakeOfflineRecognizer
    mod.OnlineRecognizer = _FakeOnlineRecognizer
    monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)
    # Reset captured state between tests.
    _FakeOfflineRecognizer.last_kwargs = None
    _FakeOnlineRecognizer.last_kwargs = None
    return mod


@pytest.fixture
def no_download(monkeypatch):
    """Make _resolve_model_dir return a fake dir without touching HF."""
    from services import sherpa_dictation as sd
    monkeypatch.setattr(sd, "_resolve_model_dir", lambda spec, download=True: "/fake/model/dir")
    return sd


# ── Registry / filename pinning ──────────────────────────────────────────────


def test_seven_models_registered():
    from services import sherpa_dictation as sd
    specs = sd.list_specs()
    assert len(specs) == 7
    ids = {s.id for s in specs}
    assert ids == {
        "sherpa-parakeet-tdt-v3", "sherpa-parakeet-tdt-v2",
        "sherpa-zipformer-bilingual-zh-en", "sherpa-paraformer-bilingual-zh-en",
        "sherpa-zipformer-en-20m", "sherpa-zipformer-zh-14m", "sherpa-whisper-tiny",
    }
    # Exactly one recommended default.
    rec = [s for s in specs if s.recommended]
    assert [s.id for s in rec] == ["sherpa-parakeet-tdt-v3"]
    assert sd.DEFAULT_MODEL_ID == "sherpa-parakeet-tdt-v3"


def test_verified_filenames_pinned():
    from services import sherpa_dictation as sd
    g = sd.get_spec
    # Offline transducers — int8 triplet.
    assert g("sherpa-parakeet-tdt-v3").files == {
        "encoder": "encoder.int8.onnx", "decoder": "decoder.int8.onnx",
        "joiner": "joiner.int8.onnx", "tokens": "tokens.txt"}
    # Streaming zipformer — VERIFIED epoch naming (NOT -chunk-16-left-64).
    assert g("sherpa-zipformer-bilingual-zh-en").files["encoder"] == \
        "encoder-epoch-99-avg-1.int8.onnx"
    assert g("sherpa-zipformer-en-20m").files["joiner"] == \
        "joiner-epoch-99-avg-1.int8.onnx"
    assert g("sherpa-zipformer-zh-14m").files["decoder"] == \
        "decoder-epoch-99-avg-1.int8.onnx"
    # Streaming paraformer — NO joiner.
    assert "joiner" not in g("sherpa-paraformer-bilingual-zh-en").files
    # Whisper tiny — tiny-prefixed assets.
    assert g("sherpa-whisper-tiny").files == {
        "encoder": "tiny-encoder.int8.onnx", "decoder": "tiny-decoder.int8.onnx",
        "tokens": "tiny-tokens.txt"}


def test_get_spec_accepts_repo_id():
    from services import sherpa_dictation as sd
    spec = sd.get_spec("csukuangfj/sherpa-onnx-whisper-tiny")
    assert spec is not None and spec.id == "sherpa-whisper-tiny"
    assert sd.is_sherpa_model("sherpa-whisper-tiny")
    assert not sd.is_sherpa_model("Systran/faster-whisper-large-v3")
    assert not sd.is_sherpa_model(None)


@pytest.mark.parametrize(
    "native_error",
    [
        OSError("native library could not be loaded"),
        RuntimeError("native runtime initialization failed"),
    ],
)
def test_sherpa_available_degrades_native_loader_failures(monkeypatch, native_error):
    """A broken platform DLL/dylib/so disables Sherpa without crashing APIs."""
    from services import sherpa_dictation as sd

    real_import = builtins.__import__

    def import_with_broken_native(name, *args, **kwargs):
        if name == "sherpa_onnx":
            raise native_error
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_with_broken_native)

    available, reason = sd.sherpa_available()
    assert available is False
    assert type(native_error).__name__ in reason


def test_model_resolution_pins_offline_probe_and_download(monkeypatch, tmp_path):
    from services import hf_revisions, sherpa_dictation as sd
    import huggingface_hub

    spec = sd.get_spec("sherpa-whisper-tiny")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    calls = []

    downloaded = tmp_path / "downloaded"

    def fake_snapshot(**kwargs):
        calls.append(kwargs)
        downloaded.mkdir()
        for filename in spec.files.values():
            (downloaded / filename).write_bytes(b"model")
        return str(downloaded)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    assert sd._resolve_model_dir(spec) == str(downloaded)
    assert calls == [{
        "repo_id": spec.repo_id,
        "revision": hf_revisions.revision_for(spec.repo_id),
        "allow_patterns": list(spec.files.values()),
        "cache_dir": str(tmp_path),
    }]


def test_model_resolution_repairs_broken_snapshot_before_loading(monkeypatch, tmp_path):
    """A zero-byte ONNX entry must be repaired before sherpa receives it (#1733)."""
    from services import hf_cache_repair, sherpa_dictation as sd
    import huggingface_hub

    spec = sd.get_spec("sherpa-whisper-tiny")
    revision = "6" * 40
    repo = tmp_path / "models--csukuangfj--sherpa-onnx-whisper-tiny"
    ref = repo / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text(revision + "\n", encoding="ascii")
    snapshot = repo / "snapshots" / revision
    snapshot.mkdir(parents=True)
    broken = snapshot / spec.files["encoder"]
    broken.write_bytes(b"")
    for role in ("decoder", "tokens"):
        (snapshot / spec.files[role]).write_bytes(b"model")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))

    repairs = []

    def fake_repair(repo_id, cache_dir):
        repairs.append((repo_id, cache_dir))
        broken.write_bytes(b"restored model")
        return {"ok": True, "outcome": "healed_with_copies", "error": ""}

    monkeypatch.setattr(hf_cache_repair, "repair_repo_cache", fake_repair)
    monkeypatch.setattr(
        huggingface_hub,
        "snapshot_download",
        lambda **_kwargs: pytest.fail("a repaired snapshot must be reused"),
    )

    assert sd._resolve_model_dir(spec) == str(snapshot)
    assert repairs == [(spec.repo_id, str(tmp_path))]
    assert broken.read_bytes() == b"restored model"


def test_model_resolution_probes_preserved_legacy_snapshot(monkeypatch, tmp_path):
    from services import hf_revisions, sherpa_dictation as sd
    import huggingface_hub

    spec = sd.get_spec("sherpa-whisper-tiny")
    legacy_revision = "e" * 40
    repo = tmp_path / "models--csukuangfj--sherpa-onnx-whisper-tiny"
    ref = repo / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text(legacy_revision + "\n", encoding="ascii")
    snapshot = repo / "snapshots" / legacy_revision
    snapshot.mkdir(parents=True)
    for filename in spec.files.values():
        target = snapshot / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"model")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    calls = []

    def fake_snapshot(**kwargs):
        calls.append(kwargs)
        return "/cache/legacy"

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    assert sd._resolve_model_dir(spec) == str(snapshot)
    assert calls == []
    assert legacy_revision != hf_revisions.revision_for(spec.repo_id)


# ── The 4 recognizer kinds construct + transcribe ───────────────────────────


@pytest.mark.parametrize("model_id,kind,factory,is_online", [
    ("sherpa-parakeet-tdt-v3", "offline-transducer", "from_transducer", False),
    ("sherpa-whisper-tiny", "offline-whisper", "from_whisper", False),
    ("sherpa-zipformer-en-20m", "online-transducer", "from_transducer", True),
    ("sherpa-paraformer-bilingual-zh-en", "online-paraformer", "from_paraformer", True),
])
def test_recognizer_kind_constructs_and_transcribes(
    fake_sherpa, no_download, monkeypatch, tmp_path, model_id, kind, factory, is_online,
):
    from services import asr_backend as ab
    from services import sherpa_dictation as sd

    # Feed a fixed waveform so transcribe() doesn't read a real file.
    monkeypatch.setattr(
        ab, "_load_audio_16k_mono_f32",
        lambda path: (np.zeros(16000, dtype=np.float32), 16000),
    )

    spec = sd.get_spec(model_id)
    assert spec.kind == kind

    backend = ab.SherpaDictationBackend(model_id=model_id)
    out = backend.transcribe(str(tmp_path / "x.wav"))

    # Right factory on the right recognizer class + CPU provider.
    cls = fake_sherpa.OnlineRecognizer if is_online else fake_sherpa.OfflineRecognizer
    assert cls.factory == factory
    assert cls.last_kwargs["provider"] == "cpu"
    # The thread count is per-model now (the 0.6B Parakeets get more than the
    # 2-thread base default, capped at the host's cores). What this test owns
    # is that the recognizer is built with whatever the policy resolved — the
    # policy's own rules are pinned in tests/test_sherpa_model_sizes.py.
    assert cls.last_kwargs["num_threads"] == sd._threads_for(spec)
    assert cls.last_kwargs["num_threads"] >= 2
    if kind == "offline-transducer":
        assert cls.last_kwargs["model_type"] == "nemo_transducer"
    if kind == "offline-whisper":
        assert cls.last_kwargs["language"] == ""
        assert cls.last_kwargs["task"] == "transcribe"

    # Output-shape normalisation.
    assert out["text"] == "hello world"
    assert out["chunks"][0]["text"] == "hello world"
    assert out["chunks"][0]["timestamp"][0] == 0.0
    assert out["segments"][0]["text"] == "hello world"
    assert "language" in out


def test_backend_streaming_flag(fake_sherpa, no_download):
    from services import asr_backend as ab
    assert ab.SherpaDictationBackend(model_id="sherpa-zipformer-en-20m").streaming
    assert not ab.SherpaDictationBackend(model_id="sherpa-parakeet-tdt-v3").streaming


@pytest.mark.parametrize("model_id,is_online", [
    ("sherpa-parakeet-tdt-v3", False),
    ("sherpa-zipformer-en-20m", True),
])
def test_transducer_performance_profile_controls_decode_search(
    fake_sherpa, no_download, monkeypatch, model_id, is_online,
):
    from services import performance_profiles as profiles
    from services import sherpa_dictation as sd

    monkeypatch.setattr(profiles, "requested_tier", lambda family: "quality")
    spec = sd.get_spec(model_id)
    if is_online:
        sd.build_online_recognizer(spec)
        kwargs = fake_sherpa.OnlineRecognizer.last_kwargs
    else:
        sd.build_offline_recognizer(spec)
        kwargs = fake_sherpa.OfflineRecognizer.last_kwargs

    assert kwargs["decoding_method"] == "modified_beam_search"
    assert kwargs["max_active_paths"] == 4


def test_unknown_model_id_raises(fake_sherpa):
    from services import asr_backend as ab
    with pytest.raises(ValueError):
        ab.SherpaDictationBackend(model_id="nope")


def test_registered_in_asr_registry():
    from services import asr_backend as ab
    assert "sherpa-onnx-asr" in ab._REGISTRY
    assert ab._REGISTRY["sherpa-onnx-asr"] is ab.SherpaDictationBackend
    assert "sherpa-onnx-asr" in ab._INSTALL_HINTS


# ── get_capture_asr_backend() honors dictation.model_id ─────────────────────


def test_capture_backend_honors_dictation_model_id(fake_sherpa, no_download, monkeypatch):
    from services import asr_backend as ab

    # Reset the cached singleton + force sherpa "available".
    ab._capture_backend = None
    ab._capture_backend_key = None
    monkeypatch.setattr(ab.SherpaDictationBackend, "is_available",
                        classmethod(lambda cls: (True, "ready")))

    prefs_store = {"dictation.enabled": True, "dictation.model_id": "sherpa-parakeet-tdt-v3"}
    from core import prefs as _prefs
    monkeypatch.setattr(_prefs, "get", lambda k, d=None: prefs_store.get(k, d))
    monkeypatch.delenv("OMNIVOICE_SHERPA_ASR_MODEL", raising=False)

    b = ab.get_capture_asr_backend()
    assert isinstance(b, ab.SherpaDictationBackend)
    assert b.spec.id == "sherpa-parakeet-tdt-v3"

    # Switching the pref rebuilds the singleton for the new model.
    prefs_store["dictation.model_id"] = "sherpa-parakeet-tdt-v3"
    ab._capture_backend = None
    ab._capture_backend_key = None
    b2 = ab.get_capture_asr_backend()
    assert b2.spec.id == "sherpa-parakeet-tdt-v3"


# ── #888: warmup builds the recognizer; WS sessions reuse it ────────────────


def test_sherpa_warmup_builds_recognizer(fake_sherpa, no_download):
    """warmup() eagerly builds the recognizer so the first live session doesn't
    pay the ONNX-session load. Before the fix SherpaDictationBackend had no
    warmup(), so the #888 preload's `if hasattr(backend, 'warmup')` was a no-op
    and the recognizer stayed cold until the first dictation."""
    from services import asr_backend as ab

    b = ab.SherpaDictationBackend(model_id="sherpa-whisper-tiny")
    assert hasattr(b, "warmup")
    assert b._rec is None
    b.warmup()
    assert b._rec is not None  # recognizer built eagerly
    # Idempotent — a second warmup keeps the SAME recognizer (no rebuild).
    rec = b._rec
    b.warmup()
    assert b._rec is rec


def test_get_sherpa_dictation_backend_reuses_warm_singleton(fake_sherpa, no_download, monkeypatch):
    """A second WS session for the same model reuses the warm backend instead
    of rebuilding the recognizer (1.3–2.5s) per connect — the reuse that makes
    the #888 preload actually pay off. A model switch rebuilds (same
    invalidation as the get_capture_asr_backend singleton)."""
    from services import asr_backend as ab

    ab._capture_backend = None
    ab._capture_backend_key = None
    monkeypatch.setattr(ab.SherpaDictationBackend, "is_available",
                        classmethod(lambda cls: (True, "ready")))

    b1 = ab.get_sherpa_dictation_backend("sherpa-whisper-tiny")
    b1.warmup()
    rec = b1._rec

    b2 = ab.get_sherpa_dictation_backend("sherpa-whisper-tiny")
    assert b2 is b1, "same-model session rebuilt the backend instead of reusing"
    assert b2._rec is rec, "recognizer was rebuilt on reuse"

    # Switching the model rebuilds and rebinds the shared singleton.
    b3 = ab.get_sherpa_dictation_backend("sherpa-parakeet-tdt-v3")
    assert b3 is not b1
    assert b3.spec.id == "sherpa-parakeet-tdt-v3"

    ab._capture_backend = None
    ab._capture_backend_key = None


def test_performance_tier_change_rebuilds_warm_dictation_backend(
    fake_sherpa, no_download, monkeypatch,
):
    from core import prefs as _prefs
    from services import asr_backend as ab

    stored = {"performance_profile": {"dictation": "balanced"}}
    monkeypatch.setattr(_prefs, "get", lambda key, default=None: stored.get(key, default))
    ab._capture_backend = None
    ab._capture_backend_key = None

    balanced = ab.get_sherpa_dictation_backend("sherpa-parakeet-tdt-v3")
    stored["performance_profile"]["dictation"] = "quality"
    quality = ab.get_sherpa_dictation_backend("sherpa-parakeet-tdt-v3")

    assert quality is not balanced
    assert quality.performance_tier == "quality"
    ab._capture_backend = None
    ab._capture_backend_key = None


def test_capture_backend_falls_back_when_dictation_disabled(monkeypatch):
    from services import asr_backend as ab
    ab._capture_backend = None
    ab._capture_backend_key = None

    prefs_store = {"dictation.enabled": False, "dictation.model_id": "sherpa-whisper-tiny"}
    from core import prefs as _prefs
    monkeypatch.setattr(_prefs, "get", lambda k, d=None: prefs_store.get(k, d))
    monkeypatch.delenv("OMNIVOICE_SHERPA_ASR_MODEL", raising=False)

    # dictation_model_id() returns None → not a sherpa backend.
    assert ab.dictation_model_id() is None
    b = ab.get_capture_asr_backend()
    assert not isinstance(b, ab.SherpaDictationBackend)
    # cleanup singleton so other tests start clean
    ab._capture_backend = None
    ab._capture_backend_key = None


@pytest.mark.parametrize("bundled", [False, True])
def test_sherpa_engine_defaults_to_dictation_model_pref(fake_sherpa, no_download, monkeypatch, tmp_path, bundled):
    """The ``sherpa-onnx-asr`` *engine* (dub/batch transcription, and the
    no-arg constructor) must load the model the user picked for dictation —
    not silently fall back to Whisper Tiny while the Voice panel / Engines
    menu shows Parakeet selected. Env pin still wins; a demoted or unknown
    pref falls through to the catalogue default; ``dictation.enabled`` is
    irrelevant to the engine."""
    from services import asr_backend as ab
    from services import sherpa_dictation as sd

    # A prior desktop build may have left the bundled ASR worker on disk.
    worker = tmp_path / "vs-asr"
    if bundled:
        worker.touch()
    monkeypatch.setattr("services.speech_gguf.executable", lambda: worker)
    monkeypatch.setattr(sd, "is_installed", lambda spec: False)
    expected_default = "asr-parakeet-v3" if bundled else sd.DEFAULT_MODEL_ID
    prefs_store = {"dictation.enabled": False, "dictation.model_id": "sherpa-parakeet-tdt-v3"}
    from core import prefs as _prefs
    monkeypatch.setattr(_prefs, "get", lambda k, d=None: prefs_store.get(k, d))
    monkeypatch.delenv("OMNIVOICE_SHERPA_ASR_MODEL", raising=False)
    monkeypatch.setattr(sd, "is_demoted", lambda mid: False)

    assert ab.sherpa_engine_model_id() == "sherpa-parakeet-tdt-v3"
    assert ab.SherpaDictationBackend().spec.id == "sherpa-parakeet-tdt-v3"
    assert ab._offline_asr_repo("sherpa-onnx-asr") == sd.get_spec("sherpa-parakeet-tdt-v3").repo_id

    # A demoted preference falls through to the catalogue default.
    monkeypatch.setattr(sd, "is_demoted", lambda mid: mid == "sherpa-parakeet-tdt-v3")
    assert ab.sherpa_engine_model_id() == expected_default

    # Unknown / stale pref → default.
    monkeypatch.setattr(sd, "is_demoted", lambda mid: False)
    prefs_store["dictation.model_id"] = "not-a-model"
    assert ab.sherpa_engine_model_id() == expected_default

    # Explicit env pin beats the pref.
    prefs_store["dictation.model_id"] = "sherpa-parakeet-tdt-v3"
    monkeypatch.setenv("OMNIVOICE_SHERPA_ASR_MODEL", "sherpa-zipformer-en-20m")
    assert ab.SherpaDictationBackend().spec.id == "sherpa-zipformer-en-20m"


def test_picker_skips_demoted_preferred_model(monkeypatch, tmp_path):
    from services import sherpa_dictation as sd, speech_gguf

    monkeypatch.setattr(speech_gguf, "executable", lambda: tmp_path / "missing")
    monkeypatch.setattr(sd, "is_installed", lambda spec: True)
    monkeypatch.setattr(sd, "is_demoted", lambda mid: mid == sd.DEFAULT_MODEL_ID)
    assert sd.picker_default() == "sherpa-whisper-tiny"


# ── #4885: bounded offline decode chunks (no whole-file encoder pass) ────────


class _RecordingOfflineRecognizer:
    def __init__(self, texts=None):
        self.calls = []
        self._texts = list(texts) if texts is not None else None

    def create_stream(self):
        return _RecordingStream(self)

    def decode_stream(self, s):
        self.calls.append((s._sr, s._len))
        if self._texts is not None:
            idx = len(self.calls) - 1
            s._text = self._texts[idx] if idx < len(self._texts) else ""
        else:
            s._text = f"chunk{len(self.calls)}"


class _RecordingStream:
    def __init__(self, owner):
        self._owner = owner
        self._sr = None
        self._len = 0
        self._text = ""

    def accept_waveform(self, sr, samples):
        self._sr = sr
        self._len += len(samples)

    @property
    def result(self):
        return types.SimpleNamespace(text=self._text, tokens=[], timestamps=[])


def test_offline_transducer_bounds_long_audio_and_preserves_duration(
    no_download, monkeypatch, tmp_path,
):
    """44:55 at 16 kHz must decode in <=120s chunks instead of one 43M-sample stream (#4885)."""
    from services import asr_backend as ab

    sr = 16000
    total_s = 44 * 60 + 55  # 2695 s (43,120,000 samples)
    samples = np.zeros(total_s * sr, dtype=np.float32)
    monkeypatch.setattr(ab, "_load_audio_16k_mono_f32", lambda _path: (samples, sr))

    rec = _RecordingOfflineRecognizer(
        texts=["first", "", "  third  "] + [f"part{i}" for i in range(4, 24)]
    )
    backend = ab.SherpaDictationBackend(model_id="sherpa-parakeet-tdt-v3")
    backend._rec = rec

    out = backend.transcribe(str(tmp_path / "long.m4a"))

    assert len(rec.calls) == 23
    assert all(call_sr == sr for call_sr, _ in rec.calls)
    assert all(0 < n <= 120 * sr for _, n in rec.calls)
    assert sum(n for _, n in rec.calls) == total_s * sr
    # Empty chunk text is skipped cleanly without extra whitespace.
    assert "  " not in out["text"]
    assert out["text"].startswith("first third part4 ")
    assert out["text"].endswith("part23")
    # Total duration preserved; no fabricated word timestamps.
    assert out["segments"][0]["start"] == 0.0
    assert out["segments"][0]["end"] == float(total_s)
    assert out["timestamps_available"] is False


def test_offline_short_audio_uses_single_stream(no_download):
    """Audio within the chunk budget takes the single-stream path unchanged."""
    from services import asr_backend as ab

    sr = 16000
    samples = np.zeros(5 * sr, dtype=np.float32)
    rec = _RecordingOfflineRecognizer(texts=["hello"])
    backend = ab.SherpaDictationBackend(model_id="sherpa-parakeet-tdt-v3")
    backend._rec = rec

    assert backend._decode_offline(samples, sr) == "hello"
    assert rec.calls == [(sr, 5 * sr)]


def test_offline_whisper_bounds_chunks_to_30s(no_download):
    """Offline Whisper models decode in <=30s chunks matching the encoder window."""
    from services import asr_backend as ab

    sr = 16000
    samples = np.zeros(75 * sr, dtype=np.float32)
    rec = _RecordingOfflineRecognizer()
    backend = ab.SherpaDictationBackend(model_id="sherpa-whisper-tiny")
    backend._rec = rec

    text = backend._decode_offline(samples, sr)

    assert len(rec.calls) == 3
    assert all(0 < n <= 30 * sr for _, n in rec.calls)
    assert sum(n for _, n in rec.calls) == 75 * sr
    assert text == "chunk1 chunk2 chunk3"


def test_offline_chunk_split_prefers_quiet_boundary():
    """Long audio cuts inside a quiet pause near the end of the window, losing no samples."""
    from services import asr_backend as ab

    sr = 16000
    samples = np.full(150 * sr, 0.5, dtype=np.float32)
    pause_start = 110 * sr
    pause_end = pause_start + sr // 2  # 0.5s silence at 110.0-110.5s
    samples[pause_start:pause_end] = 0.0

    chunks = ab._split_sherpa_offline_chunks(samples, sr, 120.0)

    assert len(chunks) == 2
    assert pause_start <= len(chunks[0]) <= pause_end
    assert np.array_equal(np.concatenate(chunks), samples)


def test_offline_decode_empty_audio_returns_empty_without_stream(no_download):
    from services import asr_backend as ab

    rec = _RecordingOfflineRecognizer()
    backend = ab.SherpaDictationBackend(model_id="sherpa-parakeet-tdt-v3")
    backend._rec = rec

    assert backend._decode_offline(np.zeros(0, dtype=np.float32), 16000) == ""
    assert rec.calls == []


def test_offline_chunk_split_avoids_sub_second_terminal_chunk():
    """Audio just past the chunk limit must not leave a 1-sample tail stream."""
    from services import asr_backend as ab

    sr = 16000
    max_samples = 120 * sr
    samples = np.zeros(max_samples + 1, dtype=np.float32)

    chunks = ab._split_sherpa_offline_chunks(samples, sr, 120.0)

    assert len(chunks) == 2
    assert len(chunks[0]) <= max_samples
    assert len(chunks[1]) >= sr
    assert sum(len(c) for c in chunks) == len(samples)


def test_offline_chunk_split_keeps_minimum_tail_even_with_late_pause():
    """A pause near the end of the chunk must not strand a sub-second tail."""
    from services import asr_backend as ab

    sr = 16000
    samples = np.full(120 * sr + sr // 2, 0.5, dtype=np.float32)
    samples[int(119.8 * sr) : int(120.0 * sr)] = 0.0

    chunks = ab._split_sherpa_offline_chunks(samples, sr, 120.0)

    assert len(chunks) == 2
    assert len(chunks[0]) <= 120 * sr
    assert len(chunks[1]) >= sr
    assert np.array_equal(np.concatenate(chunks), samples)
