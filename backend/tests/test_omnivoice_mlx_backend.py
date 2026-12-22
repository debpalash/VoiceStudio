"""Tests for the OmniVoice MLX engine (``omnivoice-mlx``).

Model-free tests use a fake mlx-audio model; the real-model tests at the end
skip off Apple Silicon (or when no OmniVoice MLX snapshot is configured).
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

mlx_audio = pytest.importorskip("mlx_audio")

from engines.omnivoice_mlx.backend import MODEL_ENV, OmniVoiceMLXBackend  # noqa: E402
from services import tts_backend  # noqa: E402


class _FakeResult:
    def __init__(self, idx, n):
        self.segment_idx = idx
        self.audio = np.full(n, float(idx + 1), dtype=np.float32)
        self.sample_rate = 24000


class _FakeModel:
    def __init__(self):
        self.audio_tokenizer = object()
        self.calls = []

    def generate(self, **kw):
        self.calls.append(("generate", kw))
        yield _FakeResult(0, 2400)

    def generate_batch(self, **kw):
        self.calls.append(("generate_batch", kw))
        n = len(kw["text"])
        # Deliberately out of order: the backend must restore input order.
        return [_FakeResult(i, 2400 * (i + 1)) for i in reversed(range(n))]


@pytest.fixture
def backend(monkeypatch):
    b = OmniVoiceMLXBackend()
    fake = _FakeModel()
    monkeypatch.setattr(b, "_ensure_loaded", lambda: fake)
    b._fake = fake
    built = []

    def fake_prompt(path, tokenizer=None, ref_text=None, **kw):
        built.append((path, ref_text))
        return np.zeros((100, 8), dtype=np.int32)

    monkeypatch.setattr(
        "mlx_audio.tts.models.omnivoice.utils.create_voice_clone_prompt", fake_prompt
    )
    monkeypatch.setattr(
        tts_backend, "omnivoice_inline_reference", lambda a, t: (a, t or "ref words", None)
    )
    b._built = built
    return b


@pytest.fixture
def ref_wav(tmp_path):
    p = tmp_path / "ref.wav"
    p.write_bytes(b"RIFF")
    return str(p)


# ── Registration ─────────────────────────────────────────────────────────

def test_registered_and_listed():
    assert tts_backend.get_backend_class("omnivoice-mlx") is OmniVoiceMLXBackend
    ids = [b["id"] for b in tts_backend.list_backends(include_hidden=True)]
    assert "omnivoice-mlx" in ids
    assert "omnivoice-mlx" in tts_backend._INSTALL_HINTS
    assert tts_backend._ENGINE_DOCS["omnivoice-mlx"] == "docs/engines/omnivoice-mlx.md"


def test_unavailable_off_apple_silicon(monkeypatch):
    monkeypatch.setattr(
        "core.device_caps.mlx_supported", lambda: (False, "not Apple Silicon")
    )
    ok, why = OmniVoiceMLXBackend.is_available()
    assert ok is False and "Apple" in why


def test_pytorch_engine_untouched():
    from services.tts_backend import OmniVoiceBackend

    # The raw registry entry is unchanged; get_backend_class("omnivoice") may
    # swap in the MPS sidecar variant per host, but never the MLX engine.
    assert tts_backend._REGISTRY["omnivoice"] is OmniVoiceBackend
    assert tts_backend.get_backend_class("omnivoice") is not OmniVoiceMLXBackend
    assert OmniVoiceBackend.id == "omnivoice"
    assert OmniVoiceBackend is not OmniVoiceMLXBackend
    assert not issubclass(OmniVoiceBackend, OmniVoiceMLXBackend)


# ── Reference cache ──────────────────────────────────────────────────────

def test_ref_cache_hit_and_miss(backend, ref_wav):
    backend.generate("hello there", ref_audio=ref_wav, ref_text="abc")
    backend.generate("again", ref_audio=ref_wav, ref_text="abc")
    assert len(backend._built) == 1  # second call = cache hit
    backend.generate("again", ref_audio=ref_wav, ref_text="different")
    assert len(backend._built) == 2  # new transcript = miss
    os.utime(ref_wav, (1, 1))  # edited clip (mtime) = miss
    backend.generate("again", ref_audio=ref_wav, ref_text="abc")
    assert len(backend._built) == 3


def test_ref_cache_is_bounded(backend, tmp_path, monkeypatch):
    monkeypatch.setattr("engines.omnivoice_mlx.backend._REF_CACHE_MAX", 3)
    for i in range(6):
        p = tmp_path / f"r{i}.wav"
        p.write_bytes(b"RIFF")
        backend.generate("x", ref_audio=str(p), ref_text="t")
    assert len(backend._ref_cache) == 3


# ── Generation and batch ─────────────────────────────────────────────────

def test_generate_passes_ref_text_and_duration(backend, ref_wav):
    wav = backend.generate("hello there", ref_audio=ref_wav, ref_text="abc", num_step=8)
    assert wav.shape[0] == 1
    kind, kw = backend._fake.calls[-1]
    assert kind == "generate" and kw["num_steps"] == 8
    assert kw["ref_text"] == "abc" and kw["ref_tokens"] is not None
    assert kw["duration_s"] > 0 and "speed" not in kw


def test_explicit_duration_wins_and_speed_scales_estimate(backend, ref_wav):
    backend.generate("one two three four", ref_audio=ref_wav, ref_text="abc")
    base = backend._fake.calls[-1][1]["duration_s"]
    backend.generate("one two three four", ref_audio=ref_wav, ref_text="abc", speed=2.0)
    assert backend._fake.calls[-1][1]["duration_s"] < base
    backend.generate("x", ref_audio=ref_wav, ref_text="abc", duration=3.5, speed=2.0)
    assert backend._fake.calls[-1][1]["duration_s"] == 3.5


def test_batch_returns_n_clips_in_input_order(backend, tmp_path):
    refs = []
    for name in ("a", "b", "a"):
        p = tmp_path / f"{name}.wav"
        p.write_bytes(b"RIFF")
        refs.append(str(p))
    out = backend.generate_batch(["t1", "t2", "t3"], ref_audio=refs, ref_text=["x", "y", "x"])
    assert len(out) == 3
    # Fake returns reversed; clip i has value i+1 and length 2400*(i+1).
    assert [int(w.shape[-1]) for w in out] == [2400, 4800, 7200]
    assert [float(w[0, 0]) for w in out] == [1.0, 2.0, 3.0]
    kind, kw = backend._fake.calls[-1]
    assert kind == "generate_batch" and len(kw["ref_tokens"]) == 3
    assert len(backend._built) == 2  # repeated voice "a" built once


def test_batch_empty():
    assert OmniVoiceMLXBackend().generate_batch([]) == []


# ── Review fixes ───────────────────────────────────────────────

def test_batch_list_arg_length_mismatch_raises(backend, ref_wav):
    with pytest.raises(ValueError, match="ref_text"):
        backend.generate_batch(["a", "b", "c"], ref_audio=[ref_wav] * 3, ref_text=["x"])
    with pytest.raises(ValueError, match="ref_audio"):
        backend.generate_batch(["a", "b"], ref_audio=[ref_wav], ref_text="x")
    with pytest.raises(ValueError, match="speed"):
        backend.generate_batch(["a", "b"], speed=[1.0, 1.0, 1.0])
    assert not backend._fake.calls  # nothing reached the model


# -- Per-item lists, language names, segment_idx order --

def test_batch_dub_call_shape_all_lists(backend, ref_wav):
    out = backend.generate_batch(
        ["a", "b"], ref_audio=[ref_wav] * 2, ref_text=["x", "y"],
        language=["English", "French"], instruct=["female", None],
        duration=[2.0, 3.5], speed=[1.0, 1.2],
    )
    assert len(out) == 2
    kw = backend._fake.calls[-1][1]
    assert kw["language"] == ["en", "fr"]
    assert kw["duration_s"] == [2.0, 3.5]
    from services.instruct_safety import tag_safe_instruct
    # W2: the positive item is asserted, W1: the degraded one is an explicit "None".
    assert kw["instruct"][0] == tag_safe_instruct("female") != "None"
    assert kw["instruct"][1] == "None" and isinstance(kw["instruct"][1], str)


def test_batch_batchpy_call_shape_scalar_language_list_duration(backend, ref_wav):
    backend.generate_batch(
        ["a", "b", "c"], ref_audio=ref_wav, ref_text="x",
        language="English", duration=[1.0, 2.0, 3.0],
    )
    kw = backend._fake.calls[-1][1]
    assert kw["language"] == ["en"] * 3
    assert kw["duration_s"] == [1.0, 2.0, 3.0]


def test_batch_list_length_mismatch_for_language_duration_instruct(backend):
    for name in ("language", "duration", "instruct"):
        with pytest.raises(ValueError, match=name):
            backend.generate_batch(["a", "b"], **{name: ["x"]})
    assert not backend._fake.calls


def test_language_names_resolve_like_pytorch(backend):
    assert backend._lang_id("English") == "en"
    assert backend._lang_id("french") == "fr"
    assert backend._lang_id("en") == "en"
    for v in (None, "", "Auto", "auto", "AUTO", "none", "Klingonish"):
        assert backend._lang_id(v) == "None"
    backend.generate("hi", language="English")
    assert backend._fake.calls[-1][1]["language"] == "en"
    backend.generate("hi", language="Auto")
    assert "language" not in backend._fake.calls[-1][1]


def test_batch_auto_and_none_language_map_to_none(backend):
    backend.generate_batch(["a", "b", "c"], language=["Auto", None, "German"])
    assert backend._fake.calls[-1][1]["language"] == ["None", "None", "de"]


def test_batch_order_restored_from_shuffled_segment_idx(backend):
    out = backend.generate_batch(["a", "b", "c", "d"])
    assert len(out) == 4
    assert [float(w[0, 0]) for w in out] == [1.0, 2.0, 3.0, 4.0]


def test_batch_passes_ref_text_with_ref_tokens(backend, ref_wav):
    backend.generate_batch(["a", "b"], ref_audio=[ref_wav] * 2, ref_text=["x", "y"])
    kw = backend._fake.calls[-1][1]
    assert kw["ref_text"] == ["x", "y"] and all(t is not None for t in kw["ref_tokens"])


def test_speed_none_is_normal_speed(backend, ref_wav):
    backend.generate("one two three four", ref_audio=ref_wav, ref_text="abc")
    base = backend._fake.calls[-1][1]["duration_s"]
    backend.generate("one two three four", ref_audio=ref_wav, ref_text="abc", speed=None)
    assert backend._fake.calls[-1][1]["duration_s"] == base
    backend.generate_batch(["one two three four"] * 2, ref_audio=ref_wav,
                           ref_text="abc", speed=[None, 1.0])
    assert backend._fake.calls[-1][1]["duration_s"] == [base, base]


def test_non_path_ref_audio_raises(backend):
    with pytest.raises(ValueError, match="file path"):
        backend.generate("x", ref_audio=np.zeros(24000, dtype=np.float32), ref_text="t")
    assert not backend._fake.calls


def test_missing_ref_file_raises(backend, tmp_path):
    with pytest.raises(ValueError, match="not readable"):
        backend.generate("x", ref_audio=str(tmp_path / "nope.wav"), ref_text="t")
    assert not backend._fake.calls


def test_no_ref_audio_drops_ref_text(backend):
    backend.generate("hello", ref_text="orphan transcript")
    kw = backend._fake.calls[-1][1]
    assert kw["ref_tokens"] is None and kw["ref_text"] is None


def test_instruct_without_reference_reaches_model(backend):
    backend.generate("hello", instruct="female, low pitch")
    kw = backend._fake.calls[-1][1]
    assert kw["ref_tokens"] is None and "female" in kw["instruct"]


def test_to_tensor_resamples_non_native_rate(monkeypatch):
    seen = {}

    def fake_resample(arr, src, dst, axis=-1):
        seen["args"] = (src, dst, axis)
        return np.repeat(arr, 2, axis=-1) if (src, dst) == (12000, 24000) else arr

    monkeypatch.setattr("mlx_audio.utils.resample_audio", fake_resample)
    res = SimpleNamespace(audio=np.ones(1000, dtype=np.float32), sample_rate=12000)
    out = OmniVoiceMLXBackend._to_tensor(res, 24000)
    assert seen["args"] == (12000, 24000, -1)
    assert tuple(out.shape) == (1, 2000) and out.dtype.is_floating_point
    native = OmniVoiceMLXBackend._to_tensor(
        SimpleNamespace(audio=np.ones(10, dtype=np.float32), sample_rate=24000), 24000)
    assert tuple(native.shape) == (1, 10)


# ── No global patching of mlx_audio ──────────────────────────────────────

def _model_class():
    mod = pytest.importorskip("mlx_audio.tts.models.omnivoice.omnivoice")
    return mod.Model


@pytest.mark.parametrize("name", ["generate", "generate_batch"])
def test_mlx_audio_model_is_not_globally_patched(name):
    """Fails if anything wraps/replaces Model.generate[_batch] process-wide
    (Model.generate[_batch] must be called exactly as shipped)."""
    fn = getattr(_model_class(), name)
    assert not hasattr(fn, "__wrapped__"), f"Model.{name} is wrapped"
    assert fn.__module__.startswith("mlx_audio."), f"Model.{name} replaced: {fn.__module__}"
    assert fn.__qualname__ == f"Model.{name}", fn.__qualname__
    assert "functools" not in repr(type(fn)) and not hasattr(fn, "func")


def test_backend_never_patches_mlx_audio(backend, ref_wav):
    before = {n: getattr(_model_class(), n) for n in ("generate", "generate_batch")}
    backend.generate("x", ref_audio=ref_wav, ref_text="t")
    backend.generate_batch(["x", "y"], ref_audio=[ref_wav] * 2, ref_text=["t"] * 2)
    for n, fn in before.items():
        assert getattr(_model_class(), n) is fn
    assert "mlx_audio.server" not in sys.modules


# ── Real model (Apple Silicon only) ──────────────────────────────────────

def _real_model_ready():
    import platform

    if sys.platform != "darwin" or platform.machine() != "arm64":
        return False
    target = os.environ.get(MODEL_ENV, "")
    return bool(target) and os.path.isdir(target)


real_model = pytest.mark.skipif(
    not _real_model_ready(),
    reason="needs Apple Silicon and OMNIVOICE_MLX_OMNIVOICE_MODEL=<local snapshot dir>",
)


@pytest.fixture
def sine_ref(tmp_path):
    import soundfile as sf

    t = np.arange(24000 * 3) / 24000
    p = tmp_path / "sine.wav"
    sf.write(str(p), (0.2 * np.sin(2 * np.pi * 180 * t)).astype(np.float32), 24000)
    return str(p)


@real_model
def test_real_generate_and_batch_order(sine_ref):
    b = OmniVoiceMLXBackend()
    single = b.generate("Hello there.", ref_audio=sine_ref, ref_text="A steady tone.")
    assert single.shape[0] == 1 and single.shape[-1] > 2400
    texts = ["Hi.", "This sentence is clearly a good deal longer than the first one."]
    out = b.generate_batch(texts, ref_audio=[sine_ref] * 2, ref_text=["A steady tone."] * 2)
    assert len(out) == 2
    assert out[1].shape[-1] > out[0].shape[-1]  # order preserved (longer text second)
