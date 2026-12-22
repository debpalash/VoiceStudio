"""faster-whisper decodes segment by segment; a cancelled request stops between them."""
import pytest


def test_cancelled_request_stops_draining_segments():
    # Resolved at run time: another test may have reloaded `services.*`.
    from services.asr_backend import _collect_segments
    from services.inference_cancellation import InferenceCancellation, InferenceCancelled

    decoded = []
    cancellation = InferenceCancellation()

    def segments():
        for index in range(50):
            decoded.append(index)  # each next() is one native decode
            if index == 1:
                cancellation.cancel()
            yield index

    with cancellation.activate(), pytest.raises(InferenceCancelled):
        _collect_segments(segments())
    assert decoded == [0, 1]


def test_segments_drain_fully_without_cancellation():
    from services.asr_backend import _collect_segments
    from services.inference_cancellation import InferenceCancellation

    assert _collect_segments(iter(range(5))) == [0, 1, 2, 3, 4]
    with InferenceCancellation().activate():
        assert _collect_segments(iter(range(3))) == [0, 1, 2]


def test_cancelled_batched_decode_resets_the_cached_pipeline(monkeypatch):
    """The batched pipeline resets its word-timing state only at its generator's
    end; a cancelled decode must not carry it into the next file."""
    from services import asr_backend
    from services.inference_cancellation import InferenceCancellation, InferenceCancelled

    cancellation = InferenceCancellation()

    class Pipeline:
        last_speech_timestamp = 0.0

        def transcribe(self, *_args, **_kwargs):
            def segments():
                self.last_speech_timestamp = 42.0  # mid-file timing state
                cancellation.cancel()
                yield object()
                yield object()
            return segments(), None

    pipeline = Pipeline()
    backend = asr_backend.FasterWhisperBackend.__new__(asr_backend.FasterWhisperBackend)
    monkeypatch.setattr(backend, "_ensure_model", lambda: None, raising=False)
    monkeypatch.setattr(backend, "_batched_pipeline", lambda: pipeline, raising=False)
    with cancellation.activate(), pytest.raises(InferenceCancelled):
        backend.transcribe("a.wav")
    assert pipeline.last_speech_timestamp == 0.0


def test_a_cancelled_reference_transcription_tries_no_other_engine(monkeypatch):
    from services import asr_backend
    from services.inference_cancellation import InferenceCancelled

    calls = []

    class Engine:
        def __init__(self, name, error=None):
            self.id, self.error = name, error

        def transcribe(self, *_args, **_kwargs):
            calls.append(self.id)
            if self.error:
                raise self.error
            return {"text": "fallback"}

    monkeypatch.setattr(asr_backend, "ensure_backend_licence", lambda _backend: None)
    with pytest.raises(InferenceCancelled):
        asr_backend._try_reference_candidates(
            [Engine("first", InferenceCancelled()), Engine("second")], "a.wav", release_after=True)
    assert calls == ["first"]
