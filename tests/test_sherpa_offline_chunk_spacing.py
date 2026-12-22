"""Chunks of one long recording join the way live dictation joins them."""
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("pieces, expected", [
    (["\u4f60\u597d", "\u4e16\u754c"], "\u4f60\u597d\u4e16\u754c"),
    (["hello there", "world"], "hello there world"),
])
def test_offline_chunks_join_without_spaces_inside_cjk(monkeypatch, pieces, expected):
    from services import asr_backend as ab

    texts = iter(pieces)

    class _Recognizer:
        def create_stream(self):
            return SimpleNamespace(accept_waveform=lambda *_: None, result=SimpleNamespace(text=""))

        def decode_stream(self, stream):
            stream.result.text = next(texts)

    backend = object.__new__(ab.SherpaDictationBackend)
    backend._spec = SimpleNamespace(kind="offline-whisper", streaming=False)
    backend._rec = _Recognizer()
    monkeypatch.setattr(ab, "_split_sherpa_offline_chunks", lambda samples, sr, limit: [samples] * len(pieces))
    assert backend._decode_offline([0.0] * 16000, 16000) == expected


def test_a_cancelled_job_starts_no_further_chunk(monkeypatch):
    from services import asr_backend as ab
    from services.inference_cancellation import InferenceCancellation

    scope = InferenceCancellation()
    decoded = []

    class _Recognizer:
        def create_stream(self):
            return SimpleNamespace(accept_waveform=lambda *_: None, result=SimpleNamespace(text="x"))

        def decode_stream(self, stream):
            decoded.append(stream)
            scope.cancel()

    backend = object.__new__(ab.SherpaDictationBackend)
    backend._spec = SimpleNamespace(kind="offline-whisper", streaming=False)
    backend._rec = _Recognizer()
    monkeypatch.setattr(ab, "_split_sherpa_offline_chunks", lambda samples, sr, limit: [samples] * 3)
    with scope.activate(), pytest.raises(RuntimeError, match="cancelled"):
        backend._decode_offline([0.0] * 16000, 16000)
    assert len(decoded) == 1
