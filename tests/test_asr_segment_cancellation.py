"""faster-whisper decodes segment by segment; a cancelled request stops between them."""
import pytest

# App modules are imported inside each test: other suites purge and re-import
# ``services.*``, which leaves a module-level import stale.


def test_cancelled_request_stops_draining_segments():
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


def test_a_cancelled_reference_pass_starts_no_further_recognizer():
    from services.asr_backend import _try_reference_candidates
    from services.inference_cancellation import InferenceCancelled

    tried = []

    class Recognizer:
        def __init__(self, name):
            self.id = name

        def transcribe(self, *_args, **_kwargs):
            tried.append(self.id)
            raise InferenceCancelled('cancelled')

    with pytest.raises(InferenceCancelled):
        _try_reference_candidates(
            [Recognizer('first'), Recognizer('second')], 'a.wav', release_after=False)
    assert tried == ['first']


@pytest.mark.parametrize('cancel_during', ['decode', 'before'])
def test_mlx_whisper_stops_around_its_single_decode_call(monkeypatch, cancel_during):
    import sys
    import types

    from services import asr_backend
    from services.inference_cancellation import InferenceCancellation, InferenceCancelled

    calls = []
    cancellation = InferenceCancellation()

    def decode(*_args, **_kwargs):
        calls.append('decode')
        cancellation.cancel()
        return {'segments': [{'text': 'a', 'start': 0, 'end': 1}], 'language': 'en'}

    monkeypatch.setitem(sys.modules, 'mlx_whisper', types.SimpleNamespace(transcribe=decode))
    monkeypatch.setattr(asr_backend, '_decode_audio_16k_mono', lambda _path: b'')
    monkeypatch.setattr(asr_backend, '_local_model_source', lambda name: name)
    monkeypatch.setattr(asr_backend, 'forced_align', lambda *_a: calls.append('align'))
    backend = asr_backend.MLXWhisperBackend('model')
    with cancellation.activate(), pytest.raises(InferenceCancelled):
        if cancel_during == 'before':
            cancellation.cancel()
        backend.transcribe('a.wav')
    assert calls == ([] if cancel_during == 'before' else ['decode'])
