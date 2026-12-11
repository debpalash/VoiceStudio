"""Mixed EN/FR: per-item language reaches the model aligned with the texts."""
import threading

import numpy as np
import pytest

pytest.importorskip("mlx_audio")
from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402
from services import tts_backend  # noqa: E402


class _Res:
    def __init__(self, i):
        self.segment_idx, self.sample_rate = i, 24000
        self.audio = np.full(2400, i + 1.0, dtype=np.float32)


class _Spy:
    audio_tokenizer = object()

    def __init__(self):
        self.calls = []

    def generate(self, **kw):
        self.calls.append(("generate", kw))
        yield _Res(0)

    def generate_batch(self, **kw):
        self.calls.append(("generate_batch", kw))
        return [_Res(i) for i in reversed(range(len(kw["text"])))]


@pytest.fixture
def be(monkeypatch, tmp_path):
    b, spy = OmniVoiceMLXBackend(), _Spy()
    monkeypatch.setattr(b, "_ensure_loaded", lambda: spy)
    monkeypatch.setattr("mlx_audio.tts.models.omnivoice.utils.create_voice_clone_prompt",
                        lambda *a, **k: np.zeros((50, 8), dtype=np.int32))
    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference", lambda a, t: (a, t or "ref", None))
    ref = tmp_path / "r.wav"
    ref.write_bytes(b"RIFF")
    b._spy, b._ref = spy, str(ref)
    yield b
    b.shutdown_broker()


def test_solo_fr_language_reaches_generate(be):
    be.generate("Bonjour tout le monde.", language="fr", ref_audio=be._ref, ref_text="x")
    name, kw = be._spy.calls[-1]
    assert name == "generate" and kw["language"] == "fr"


def test_explicit_mixed_batch_language_list_matches_texts(be):
    texts = ["Hello there.", "Bonjour tout le monde.", "Good morning.", "Merci beaucoup."]
    langs = ["en", "fr", "English", "French"]
    be.generate_batch(texts, language=langs, ref_audio=be._ref, ref_text="x")
    name, kw = be._spy.calls[-1]
    assert name == "generate_batch"
    assert kw["text"] == texts and kw["language"] == ["en", "fr", "en", "fr"]


def test_concurrent_requests_group_with_aligned_languages(be):
    pairs = [("Hello.", "en"), ("Bonjour.", "fr"), ("Hi again.", "en"), ("Salut.", "fr")]
    barrier, out = threading.Barrier(len(pairs)), {}

    def go(t, l):
        barrier.wait()
        out[t] = be.generate(t, language=l, ref_audio=be._ref, ref_text="x")

    ths = [threading.Thread(target=go, args=p) for p in pairs]
    [t.start() for t in ths], [t.join(30) for t in ths]
    assert len(out) == len(pairs)
    want = dict(pairs)
    seen = 0  # every request must be seen exactly once
    for name, kw in be._spy.calls:
        langs = kw["language"] if isinstance(kw["language"], list) else [kw["language"]]
        texts = kw["text"] if isinstance(kw["text"], list) else [kw["text"]]
        assert [want[t] for t in texts] == langs   # same index, same language
        seen += len(texts)
    assert seen == len(pairs)


def test_forced_single_group_alignment(be, monkeypatch):
    pairs = [("Hello.", "en"), ("Bonjour.", "fr"), ("Hi again.", "en"), ("Salut.", "fr")]
    broker = be._get_broker()
    monkeypatch.setattr(broker, "_ensure_thread", lambda: None)   # worker never starts
    futs = [be.submit_speech(t, language=l, ref_audio=be._ref, ref_text="x") for t, l in pairs]
    assert broker._waiting == len(pairs)
    batch = [broker._pull(True) for _ in pairs]
    broker._run(batch)                                            # one forced group, no timing race
    [f.result(5) for f in futs]
    calls = [kw for name, kw in be._spy.calls if name == "generate_batch"]
    assert len(calls) == 1
    want = dict(pairs)
    assert [want[t] for t in calls[0]["text"]] == calls[0]["language"]
