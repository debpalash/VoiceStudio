"""A sentence the engine renders to nothing gets one more try (#1330 class).

It used to be dropped at once, so a long take came back short. The retry must
not change the speaker, and must never cost the audio that did render.
"""

import importlib
import io
import json
import wave

import pytest

torch = pytest.importorskip("torch")

SR = 24_000
LOST = "the tail that vanished."


def _reference() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SR)
        tone = (torch.sin(torch.arange(SR * 4) * 0.05) * 12000).to(torch.int16)
        wav.writeframes(tone.numpy().tobytes())
    return out.getvalue()


@pytest.fixture()
def generate(monkeypatch):
    """POST /generate on a fake engine; returns (dropped text count, seeds per lost piece)."""
    from fastapi.testclient import TestClient

    tts = importlib.import_module("services.tts_backend")
    main = importlib.import_module("main")
    seeds = []

    def run(*, stream, reference, second):
        class _Engine(tts.TTSBackend):
            id = "forgetful-engine"
            display_name = "Forgetful Engine (test)"
            gpu_compat = ("cpu",)
            sample_rate = SR
            supported_languages = ["multi"]

            @classmethod
            def is_available(cls):
                return True, "ready"

            def generate(self, text, **kw):
                if LOST not in text:
                    return torch.ones(1, SR) * 0.1
                seeds.append(torch.initial_seed())
                if len(seeds) == 1:
                    return torch.zeros(1, 0)
                if isinstance(second, Exception):
                    raise second
                return second

        monkeypatch.setitem(tts._REGISTRY, _Engine.id, _Engine)
        monkeypatch.delenv("OMNIVOICE_TTS_BACKEND", raising=False)
        response = TestClient(main.app, client=("127.0.0.1", 50000)).post(
            "/generate",
            data={"text": f"A sentence that renders fine. {LOST}", "engine": _Engine.id,
                  "max_chunk_chars": "31", "seed": "7", "stream": str(stream).lower(),
                  **({"ref_text": "A reference."} if reference else {})},
            files={"ref_audio": ("ref.wav", _reference(), "audio/wav")} if reference else None,
        )
        assert response.status_code == 200, response.text
        if not stream:
            return int(response.headers.get("X-OmniVoice-Dropped-Chunks") or 0), seeds
        frames = [json.loads(line) for line in response.text.splitlines() if line.startswith("{")]
        done = [frame for frame in frames if frame.get("type") == "done"]
        assert done, response.text[:500]
        return done[0]["dropped_chunks"], seeds

    return run


@pytest.mark.parametrize("stream", [False, True])
def test_a_retry_with_another_seed_recovers_the_sentence(generate, stream):
    dropped, seeds = generate(stream=stream, reference=True, second=torch.ones(1, SR) * 0.1)
    assert (dropped, seeds) == (0, [7, 8])


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("second", [torch.zeros(1, 0), RuntimeError("engine hiccup")])
def test_a_failed_retry_keeps_the_rest_of_the_take(generate, stream, second):
    dropped, seeds = generate(stream=stream, reference=True, second=second)
    assert (dropped, seeds) == (1, [7, 8])


@pytest.mark.parametrize("stream", [False, True])
def test_a_voice_defined_by_its_seed_is_not_retried(generate, stream):
    dropped, seeds = generate(stream=stream, reference=False, second=torch.ones(1, SR) * 0.1)
    assert (dropped, seeds) == (1, [7])


@pytest.mark.parametrize("recovers", [True, False])
def test_an_audiobook_piece_is_rendered_again(recovers):
    book = importlib.import_module("services.audiobook")
    calls = []

    def synth(text, voice_id, speed=None, *, retake=False):
        calls.append(retake)
        return torch.ones(1, SR) if retake and recovers else torch.zeros(1, 0)

    lines = [book.Span(voice_id=None, text=LOST)]
    _audio, seconds = book.synthesize_chapter(lines, synth, SR)
    assert calls == [False, True]
    assert (seconds > 0.9) is recovers


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_cancelled_retry_is_not_a_short_take(when):
    """Returning the empty piece would let the audiobook cache the gap."""
    from services import inference_cancellation as cancellation

    chunked = importlib.import_module("services.chunked_tts")
    scope = cancellation.InferenceCancellation()
    calls = []

    def again():
        calls.append(1)
        scope.cancelled.set()
        raise RuntimeError("the engine was stopped")

    def render():
        if when == "before":
            scope.cancelled.set()
        return chunked.retry_empty_take(torch.zeros(1, 0), again, voice_is_fixed=True)

    with scope.activate(), pytest.raises(cancellation.InferenceCancelled):
        render()
    assert calls == ([] if when == "before" else [1])


def test_recovered_audio_is_reviewed_and_not_retaken_again():
    chunked = importlib.import_module("services.chunked_tts")
    review = importlib.import_module("services.narration_check").GenerationReview.__new__(
        importlib.import_module("services.narration_check").GenerationReview)
    seeds, reviewed = [], []

    def generate(seed):
        seeds.append(seed)
        return torch.zeros(1, 0) if len(seeds) == 1 else torch.ones(1, SR)

    class _Check:
        sample_rate = SR
        speaker = importlib.import_module("types").SimpleNamespace(peer_paths=())

        def review(self, expected, first, retry, **_kw):
            reviewed.append(first.shape[-1])
            assert retry() is None
            return first

    review.check = _Check()
    review._expected = lambda text: text
    attempt = chunked.recovering_generate(generate, 7, voice_is_fixed=True)
    assert review.render(LOST, SR, "ref.wav", 7, 1.0, attempt).shape[-1] == SR
    assert (seeds, reviewed) == ([7, 8], [SR])
