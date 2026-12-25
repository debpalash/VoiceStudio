"""Hide log lines in which an engine repeats the user's own text.

Engines print what they are about to speak (CosyVoice every sentence, IndexTTS
its segments), and their output goes into our log, which people share. We know
what we sent, so a line that repeats a stretch of it can be recognised however
the engine words the message.
"""
from __future__ import annotations

import collections
import re

HIDDEN = "(line hidden: it repeats your text)"

_KEY_RE = re.compile(r"(^|_)(text|instruct|prompt|lyrics|caption)$")
_NOT_LETTERS = re.compile(r"[\W_]+")
_SENTENCE_END = re.compile(r"[.!?;:,\n\u3002\uff01\uff1f\uff1b\uff0c\u3001]+")
# Long enough that ordinary log wording rarely matches. A Chinese, Japanese or
# Korean character carries about a word's meaning, so fewer are needed.
_RUN = 12
_WIDE_RUN = 4
# An engine can still be printing about a request after the next one is sent.
_REMEMBERED = 8


def _letters(text: str) -> str:
    return _NOT_LETTERS.sub("", text.casefold())


def _runs(text: str) -> set[str]:
    letters = _letters(text)
    runs = {letters[i:i + _RUN] for i in range(len(letters) - _RUN + 1)}
    for i in range(len(letters) - _WIDE_RUN + 1):
        piece = letters[i:i + _WIDE_RUN]
        if all(ch >= "\u2e80" for ch in piece):
            runs.add(piece)
    return runs


def _short_sentences(text: str) -> set[str]:
    """Whole sentences too short to contain a run ("See you soon.")."""
    found = set()
    for part in _SENTENCE_END.split(text):
        words = " ".join(part.casefold().split())
        if 2 <= len(_letters(words)) < _RUN:
            found.add(words)
    return found


class SpokenText:
    """The text of the last few requests to one engine."""

    def __init__(self) -> None:
        self._requests: collections.deque = collections.deque(maxlen=_REMEMBERED)

    def remember(self, message: dict) -> None:
        texts = [v for k, v in message.items() if isinstance(v, str) and v and _KEY_RE.search(k)]
        if texts:
            self._requests.append((
                frozenset().union(*map(_runs, texts)),
                frozenset().union(*map(_short_sentences, texts)),
            ))

    def hide(self, line: str) -> str:
        """``line``, or a placeholder when it repeats remembered text."""
        requests = tuple(self._requests)
        if not requests:
            return line
        runs = _runs(line)
        spaced = " ".join(line.casefold().split())
        for known_runs, sentences in requests:
            if not runs.isdisjoint(known_runs):
                return HIDDEN
            for sentence in sentences:
                if sentence in spaced and re.search(rf"(?<!\w){re.escape(sentence)}(?!\w)", spaced):
                    return HIDDEN
        return line
