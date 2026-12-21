"""faster-whisper decodes segment by segment; a cancelled request stops between them."""
import pytest

from services.asr_backend import _collect_segments
from services.inference_cancellation import InferenceCancellation, InferenceCancelled


def test_cancelled_request_stops_draining_segments():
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
    assert _collect_segments(iter(range(5))) == [0, 1, 2, 3, 4]
    with InferenceCancellation().activate():
        assert _collect_segments(iter(range(3))) == [0, 1, 2]
