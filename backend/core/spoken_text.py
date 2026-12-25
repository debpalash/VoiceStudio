"""Hide log lines in which an engine repeats the user's own text.

Engines print what they are about to speak (CosyVoice every sentence, IndexTTS
its segments), and their output goes into our log, which people share. We know
what we sent, so a line that repeats a stretch of it can be recognised however
the engine words the message.
"""
from __future__ import annotations

import collections
import re
from itertools import chain

HIDDEN = "(line hidden: it repeats your text)"

_KEY_RE = re.compile(r"(^|_)(text|instruct|prompt|lyrics|caption)$")
_NOT_LETTERS = re.compile(r"[\W_]+")
_WORD = re.compile(r"[^\W_]+")
# Not the marks inside a number: "1,234", "3.5", "10:30".
_SENTENCE_END = re.compile(
    r"(?:(?<!\d)[.,:]|[.,:](?!\d)|[!?;\n\u3002\uff01\uff1f\uff1b\uff0c\u3001])+"
)
# Long enough that ordinary log wording rarely matches. A Chinese, Japanese or
# Korean character carries about a word's meaning, so fewer are needed.
_RUN = 12
_WIDE_RUN = 4
_MIN_SHORT_LETTERS = 6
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


class _Sentence:
    """A sentence to look for in a line, with its numbers perhaps spelled out.

    Kept as blocks of ordinary words. Between two blocks stood a number, which
    may have become many words. Checked in one pass over the line per block.
    """

    def __init__(self, words: list[str]) -> None:
        self.blocks: list[list[str]] = [[]]
        self.gaps: list[int] = []  # most words the number before block i + 1 can take
        leading = 0
        for word in words:
            digits = sum(ch.isdigit() for ch in word)
            if not digits:
                self.blocks[-1].append(word)
                continue
            room = 2 + 3 * digits  # "seventy seven thousand" for 77000
            if self.blocks[-1]:
                self.blocks.append([])
                self.gaps.append(room)
            elif self.gaps:
                self.gaps[-1] += room
            else:
                leading = 1
        if not self.blocks[-1] and self.gaps:
            self.blocks.pop()
            self.gaps.pop()
        self.first = leading
        self.needed = {word for block in self.blocks for word in block}
        # Too ordinary ("No.") to tell from an engine's own wording.
        self.ordinary = len(words) < 2 or sum(map(len, chain(*self.blocks))) < _MIN_SHORT_LETTERS

    def is_in(self, line: list[str], line_words: set[str]) -> bool:
        if self.ordinary or not self.needed <= line_words:
            return False
        ends: list[int] = []
        for number, block in enumerate(self.blocks):
            size = len(block)
            found, last, waiting = [], -1, iter(ends)
            upcoming = next(waiting, None)
            for at in range(self.first if number == 0 else 0, len(line) - size + 1):
                # The nearest earlier end leaves the smallest gap.
                while upcoming is not None and upcoming < at:
                    last, upcoming = upcoming, next(waiting, None)
                if number and (last < 0 or at - last > self.gaps[number - 1]):
                    continue
                if line[at:at + size] == block:
                    found.append(at + size)
            if not found:
                return False
            ends = found
        return True


def _sentences(text: str) -> dict[str, _Sentence]:
    """Sentences the runs can miss: short ones, and those broken up by numbers."""
    found = {}
    for part in _SENTENCE_END.split(text):
        letters = _letters(part)
        if 0 < len(letters) < _RUN or any(ch.isdigit() for ch in letters):
            found[letters] = _Sentence(_WORD.findall(part.casefold()))
    whole = _letters(text)
    if 0 < len(whole) < _RUN:  # "No. Yes." printed as one line
        found.setdefault(whole, _Sentence(_WORD.findall(text.casefold())))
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
                {k: v for text in texts for k, v in _sentences(text).items()},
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
        words = _WORD.findall(line.casefold())
        line_words = set(words)
        fault = _FAULT_RE.search(line)
        for known_runs, sentences in requests:
            if not runs.isdisjoint(known_runs) or letters in sentences:
                return HIDDEN
            if not fault and any(s.is_in(words, line_words) for s in sentences.values()):
                return HIDDEN
        return line
