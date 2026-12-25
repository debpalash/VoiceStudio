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
_MIN_SHORT_LETTERS = 6
_NUMBER = r"\S+(?:\s+\S+){0,5}?"
_MAX_NUMBERS = 2
# How the engines we install introduce the text itself. Certain, so no
# comparison is needed however little of the text there is.
_LABEL_RE = re.compile(
    r"\b(?:synthesis|origin|input|prompt) text\b(?! ?(?:len|token|shape))"
    r"|\btext after normalization\b|\binto \d+ segments: \[",
    re.IGNORECASE,
)
# A fault's own words ("No such file") can equal a short sentence.
_FAULT_RE = re.compile(r"\w(?:Error|Exception|Warning)\b|^\s*File \"|^Traceback|\b(?:ERROR|CRITICAL)\b")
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


def _sentence_pattern(words: list[str]) -> re.Pattern | None:
    """Find a sentence inside a line, with its numbers perhaps spelled out.

    None when it is too ordinary ("No.") to tell from an engine's own wording.
    """
    parts, letters, numbers = [], 0, 0
    for word in words:
        if any(ch.isdigit() for ch in word):
            # Neighbouring numbers share one gap, and a few gaps are enough:
            # each one multiplies the work on a line that does not match.
            if parts and parts[-1] == _NUMBER:
                continue
            if numbers == _MAX_NUMBERS:
                break
            parts.append(_NUMBER)
            numbers += 1
        else:
            parts.append(re.escape(word))
            letters += len(_letters(word))
    if len(words) < 2 or letters < _MIN_SHORT_LETTERS:
        return None
    return re.compile(r"(?<!\w)" + r"\s+".join(parts) + r"(?!\w)")


def _short_sentences(text: str) -> dict[str, re.Pattern | None]:
    """Sentences the runs can miss: short ones, and those broken up by numbers."""
    found = {}
    whole = _letters(text)
    if 0 < len(whole) < _RUN:
        found[whole] = None  # "No. Yes." printed as one line
    for part in _SENTENCE_END.split(text):
        words = part.casefold().split()
        letters = _letters("".join(words))
        if 0 < len(letters) < _RUN or any(ch.isdigit() for ch in letters):
            found[letters] = _sentence_pattern(words)
    return found


def silence_prints(function: object) -> None:
    """Stop a library in our own process from printing the user's text.

    The module ``function`` was written in gets its own ``print``, so nothing
    else is affected, including other threads, which redirecting stdout would
    catch.
    """
    module_globals = getattr(function, "__globals__", None)
    if module_globals is not None:
        module_globals["print"] = lambda *args, **kwargs: None


class SpokenText:
    """The text of the last few requests to one engine."""

    def __init__(self) -> None:
        self._requests: collections.deque = collections.deque(maxlen=_REMEMBERED)

    def remember(self, message: dict) -> None:
        texts = [v for k, v in message.items() if isinstance(v, str) and v and _KEY_RE.search(k)]
        if texts:
            self._requests.append((
                frozenset().union(*map(_runs, texts)),
                {k: v for text in texts for k, v in _short_sentences(text).items()},
            ))

    def hide(self, line: str) -> str:
        """``line``, or a placeholder when it repeats remembered text."""
        requests = tuple(self._requests)
        if not requests:
            return line
        if _LABEL_RE.search(line):
            return HIDDEN
        runs = _runs(line)
        letters = _letters(line)
        folded = line.casefold()
        fault = _FAULT_RE.search(line)
        for known_runs, sentences in requests:
            if not runs.isdisjoint(known_runs) or letters in sentences:
                return HIDDEN
            if not fault and any(p.search(folded) for p in sentences.values() if p):
                return HIDDEN
        return line
