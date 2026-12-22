"""Engine + broker wiring for ``omnivoice-mlx`` (fake mlx-audio model)."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

pytest.importorskip("mlx_audio")

from engines.omnivoice_mlx import backend as mod  # noqa: E402
from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402
from services import mlx_batch_broker, tts_backend  # noqa: E402


class _Res:
    def __init__(self, idx, n=2400):
        self.segment_idx, self.sample_rate = idx, 24000
        self.audio = np.full(n, idx + 1.0, dtype=np.float32)


class _Model:
    """Records which thread calls it; can be held busy with ``gate``."""

    def __init__(self):
        self.audio_tokenizer = object()
        self.calls, self.threads = [], set()
        self.gate = threading.Event(); self.gate.set()
        self.entered = threading.Event()

    def _enter(self, kind, kw):
        self.threads.add(threading.get_ident())
        self.calls.append((kind, kw)); self.entered.set(); self.gate.wait(5)

    def generate(self, **kw):
        self._enter("generate", kw)
        yield _Res(0)

    def generate_batch(self, **kw):
        self._enter("generate_batch", kw)
        return [_Res(i) for i in reversed(range(len(kw["text"])))]


@pytest.fixture
def be(monkeypatch):
    b = OmniVoiceMLXBackend(); m = _Model()
    monkeypatch.setattr(b, "_ensure_loaded", lambda: m)
    monkeypatch.setattr(
        "mlx_audio.tts.models.omnivoice.utils.create_voice_clone_prompt",
        lambda path, tokenizer=None, ref_text=None, **k: np.zeros((50, 8), np.int32))
    b.asr_threads = []

    def inline(a, t):
        b.asr_threads.append(threading.get_ident())
        return a, t or "words", None

    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference", inline)
    b.m = m
    yield b
    b.shutdown_broker()


@pytest.fixture
def ref(tmp_path):
    p = tmp_path / "r.wav"; p.write_bytes(b"RIFF"); return str(p)


def _hold(be):
    """Block the broker inside the model so later submits pile up."""
    be.m.gate.clear(); be.m.entered.clear()
    f = be.submit_speech("first")
    assert be.m.entered.wait(3)
    return f


def test_n1_only_the_broker_thread_calls_the_model(be, ref):
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda i: be.generate(f"t{i}", ref_audio=ref), range(6)))
    be.generate_batch(["a", "b"], ref_audio=ref)
    assert len(be.m.threads) == 1
    assert threading.get_ident() not in be.m.threads


def test_n1_ensure_ready_loads_on_the_broker_thread(monkeypatch):
    b = OmniVoiceMLXBackend(); seen = []
    monkeypatch.setattr(b, "_ensure_loaded",
                        lambda: seen.append(threading.get_ident()) or object())
    b.ensure_ready()
    assert seen and threading.get_ident() not in seen
    b.shutdown_broker()


def test_n2_reference_asr_runs_in_the_request_thread(be, ref):
    be.generate("hello", ref_audio=ref, ref_text=None)
    assert be.asr_threads == [threading.get_ident()]
    assert be.asr_threads[0] not in be.m.threads


def test_cached_reference_skips_asr_entirely(be, ref):
    be.generate("one", ref_audio=ref, ref_text="t")
    be.generate("two", ref_audio=ref, ref_text="t")
    assert len(be.asr_threads) == 1


def test_n3_piled_requests_batch_incompatible_and_seeded_split(be, monkeypatch):
    seeds = []
    monkeypatch.setattr("mlx.core.random.seed", lambda s: seeds.append(s))
    first = _hold(be)
    fs = [be.submit_speech(f"s{i}") for i in range(4)]
    fs.append(be.submit_speech("steps8", num_step=8))
    fs.append(be.submit_speech("seeded", seed=7))
    be.m.gate.set()
    [f.result(5) for f in [first] + fs]
    kinds = [(k, len(kw["text"]) if k == "generate_batch" else 1)
             for k, kw in be.m.calls]
    assert kinds == [("generate", 1), ("generate_batch", 4),
                     ("generate", 1), ("generate", 1)]
    assert seeds == [7]  # mx.random.seed once, for the seeded run only
    assert be.m.calls[2][1]["num_steps"] == 8


def test_n5_results_map_to_futures_by_segment_idx(be):
    first = _hold(be)
    fs = [be.submit_speech(f"s{i}") for i in range(3)]
    be.m.gate.set(); first.result(5)
    # the fake returns results reversed; item i must still get segment i
    assert [float(f.result(5)[0, 0]) for f in fs] == [1.0, 2.0, 3.0]


def test_n7_one_batch_constant_for_engine_and_broker(be):
    assert be._get_broker().max_batch == mod._MAX_BATCH_SIZE == 8


def test_n4_bad_reference_fails_only_its_own_future(be, ref, tmp_path, monkeypatch):
    bad = tmp_path / "bad.wav"; bad.write_bytes(b"RIFF")
    real = "mlx_audio.tts.models.omnivoice.utils.create_voice_clone_prompt"

    def prompt(path, tokenizer=None, ref_text=None, **k):
        if "bad.wav" in str(path):
            raise RuntimeError("cannot encode")
        return np.zeros((50, 8), np.int32)

    monkeypatch.setattr(real, prompt)
    first = _hold(be)
    good = [be.submit_speech("g1", ref_audio=ref), be.submit_speech("g2", ref_audio=ref)]
    broken = be.submit_speech("b", ref_audio=str(bad))
    be.m.gate.set(); first.result(5)
    assert all(f.result(5).shape[0] == 1 for f in good)
    with pytest.raises(RuntimeError, match="cannot encode"):
        broken.result(5)
    assert [len(kw["text"]) for k, kw in be.m.calls if k == "generate_batch"] == [2]


def test_n4_unreadable_reference_rejected_before_queueing(be):
    with pytest.raises(ValueError, match="not readable"):
        be.submit_speech("x", ref_audio="/no/such/file.wav")
    assert be.m.calls == []


def test_batch_level_model_error_retries_items_singly_once(be):
    state = {"n": 0}
    orig = be.m.generate_batch

    def flaky(**kw):
        state["n"] += 1
        raise RuntimeError("metal OOM")

    be.m.generate_batch = flaky
    first = _hold(be)
    fs = [be.submit_speech(f"s{i}") for i in range(3)]
    be.m.gate.set(); first.result(5)
    assert all(f.result(5).shape == (1, 2400) for f in fs)
    assert state["n"] == 1
    assert [k for k, _ in be.m.calls].count("generate") == 4  # first + 3 retries


def test_generate_batch_shared_seed_seeds_once_and_stays_one_call(be, monkeypatch):
    seeds = []
    monkeypatch.setattr("mlx.core.random.seed", lambda s: seeds.append(s))
    out = be.generate_batch(["a", "b", "c"], seed=11)
    assert len(out) == 3 and seeds == [11]
    assert [k for k, _ in be.m.calls] == ["generate_batch"]


def test_instruct_degraded_is_explicit_none_string(be):
    be.generate_batch(["a", "b"], instruct=["female", "unsupported prose here"])
    ins = be.m.calls[-1][1]["instruct"]
    assert all(isinstance(v, str) for v in ins) and ins[1] == "None"


def test_explicit_batch_goes_in_as_one_bundle_even_when_idle(be):
    be.generate_batch(["a", "b", "c", "d"])
    assert [(k, len(kw["text"])) for k, kw in be.m.calls] == [("generate_batch", 4)]


def test_s2_duplicate_cache_miss_frees_its_temp_window(be, tmp_path, monkeypatch):
    made = []

    def inline(path, text):
        w = tmp_path / f"win{len(made)}.wav"; w.write_bytes(b"RIFF")
        made.append(w)
        return path, text or "words", str(w)

    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference", inline)
    ref = tmp_path / "long.wav"; ref.write_bytes(b"RIFF")
    p1 = be._prepare_ref(str(ref), "t")
    p2 = be._prepare_ref(str(ref), "t")  # same key, both missed the cache
    assert len(made) == 2
    be._tokens_for(p1)
    be._tokens_for(p2)  # LRU hit: must still free its own window
    assert [w.exists() for w in made] == [False, False]
    assert p1.owned is None and p2.owned is None


def test_n1_load_failure_is_per_item_without_retry(be, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("load failed")

    monkeypatch.setattr(be, "_ensure_loaded", boom)
    futs = be._get_broker().submit_many(
        [be._make_item("a", {}), be._make_item("b", {})], [("k",), ("k",)])
    for f in futs:
        with pytest.raises(RuntimeError, match="load failed"):
            f.result(5)
    assert len(calls) == 1  # no singly retry, no reload per item
