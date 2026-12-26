"""Cut a line into sentences for a translator that only handles one at a time.

NLLB was trained on single sentences. Given three or four it often translates the
first ones and stops, with no error, so that speech was missing from the dub.
"""
from __future__ import annotations

import re

#: Shorter sentences ("Really?") stay with a neighbour: alone they lack context.
SHORT_SENTENCE = 16
_DENSE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_ENDS_WITHOUT_SPACE = ("\u3002", "\uff01", "\uff1f")


def _length(text: str) -> int:
    """Characters, counting Chinese, Japanese and Korean ones twice."""
    return len(text) + len(_DENSE.findall(text))


def split_sentences(text: str) -> list[str]:
    from services.argos_sentences import sentences

    pieces: list[str] = []
    for sentence in sentences(text):
        if pieces and min(_length(pieces[-1]), _length(sentence)) < SHORT_SENTENCE:
            pieces[-1] += " " + sentence
        else:
            pieces.append(sentence)
    return pieces


def join_sentences(sentences: list[str]) -> str:
    joined = ""
    for sentence in sentences:
        joined += sentence if not joined or joined.endswith(_ENDS_WITHOUT_SPACE) else " " + sentence
    return joined
