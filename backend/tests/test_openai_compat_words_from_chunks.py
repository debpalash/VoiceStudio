"""#18: word-level chunks must reach the OpenAI top-level `words` array.

On the default pytorch-whisper backend the transformers pipeline returns one
word-level chunk per token. `_result_segments` copied them into segments but
never attached `seg["words"]`, so `_openai_words` produced `[]` and
`/elevenlabs/.../with-timestamps` reported `X-OmniVoice-Alignment: estimated`.
"""
from __future__ import annotations


def test_result_segments_attach_words_from_chunks():
    from api.routers.openai_compat import _openai_words, _result_segments

    result = {
        "text": "The brass compass",
        "chunks": [
            {"text": " The", "timestamp": (0.0, 0.14)},
            {"text": " brass", "timestamp": (0.14, 0.42)},
            {"text": " compass", "timestamp": (0.42, 0.91)},
        ],
    }

    segments = _result_segments(result)
    assert [s["text"] for s in segments] == [" The", " brass", " compass"]
    assert _openai_words(segments) == [
        {"word": "The", "start": 0.0, "end": 0.14},
        {"word": "brass", "start": 0.14, "end": 0.42},
        {"word": "compass", "start": 0.42, "end": 0.91},
    ]


def test_result_segments_omit_untimed_and_blank_chunks_from_words():
    from api.routers.openai_compat import _openai_words, _result_segments

    segments = _result_segments({
        "chunks": [
            {"text": " hello", "timestamp": (None, None)},
            {"text": "   ", "timestamp": (0.0, 0.1)},
            {"text": None, "timestamp": (0.1, 0.2)},
        ],
    })
    assert segments[0]["words"] == []
    assert segments[1]["words"] == []
    assert segments[2]["words"] == []
    assert _openai_words(segments) == []
