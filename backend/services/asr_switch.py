"""The user's speech-to-text switch (#4959), readable without loading any engine."""
from __future__ import annotations

#: Settings → Models → Speech to text. Absent means on.
ASR_ENABLED_PREF = "asr_enabled"


def asr_enabled() -> bool:
    """False only when the user turned speech to text off."""
    from core import prefs

    return prefs.get(ASR_ENABLED_PREF, True) is not False
