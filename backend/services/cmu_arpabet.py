"""The CMU ARPABET grammar shared by the dictionary, chunker and transcripts.

Stdlib-only. Both patterns are linear: tokens are separated by a mandatory
space, so the alternation cannot backtrack across tokens.
"""
from __future__ import annotations

import re

_PHONEME = (
    r"(?:(?:AA|AE|AH|AO|AW|AY|EH|ER|EY|IH|IY|OW|OY|UH|UW)[0-2]?|"
    r"B|CH|D|DH|F|G|HH|JH|K|L|M|N|NG|P|R|S|SH|T|TH|V|W|Y|Z|ZH)"
)

#: One saved phoneme, any case. ASCII-only: Unicode case folding would let
#: ``İH1`` pass as ``IH1`` and reach the engine as a different character.
CMU_TOKEN = re.compile(rf"^{_PHONEME}$", re.IGNORECASE | re.ASCII)

#: Inline engine markup such as ``[B EY1 S]`` (upper case, as it is lowered).
CMU_TAG_RE = re.compile(rf"\[{_PHONEME}(?: {_PHONEME})*\]")
