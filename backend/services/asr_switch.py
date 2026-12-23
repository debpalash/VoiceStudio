"""The user's speech-to-text switch (#4959), readable without loading any engine."""
from __future__ import annotations

import os

#: Settings → Models → Speech to text. Absent means on.
ASR_ENABLED_PREF = "asr_enabled"


def asr_enabled() -> bool:
    """False only when the user turned speech to text off."""
    from core import prefs

    return prefs.get(ASR_ENABLED_PREF, True) is not False


def tts_asr_preload_requested() -> bool:
    """Whether OMNIVOICE_PRELOAD_TTS_ASR keeps a recognizer beside the TTS model."""
    value = os.environ.get("OMNIVOICE_PRELOAD_TTS_ASR", "")
    return value.strip().casefold() in {"1", "true", "yes", "on"}
