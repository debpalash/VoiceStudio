"""Remove copies of people's voices that an earlier run left in the temp folder.

Engines work on temporary copies of a voice clip or a recording. Each run deletes
its own, but one that crashed or was ended by the system could not, and Windows
does not reliably clear its temp folder.
"""
import logging
import os
import tempfile
import time
from pathlib import Path

logger = logging.getLogger("omnivoice.temp_voice_copies")

# Only names VoiceStudio itself gives out.
_PATTERNS = ("voxcpm_ref_*.wav", "cosyvoice_ref_*.wav", "gptsovits_ref_*.wav", "moss-tts-nano-*/last.wav")
# Another VoiceStudio may be running: leave anything it could still be using.
_MIN_AGE_S = 24 * 3600


def sweep_leftover_voice_copies() -> int:
    """Delete leftovers older than a day. Returns how many files were removed."""
    folder = Path(tempfile.gettempdir())
    cutoff = time.time() - _MIN_AGE_S
    removed = 0
    for pattern in _PATTERNS:
        for path in folder.glob(pattern):
            try:
                if path.parent.is_symlink():
                    continue  # a shared temp folder must not lead us elsewhere
                if path.lstat().st_mtime < cutoff:
                    os.remove(path)
                    removed += 1
            except OSError:
                continue  # in use, or another user's: try again on a later start
    return removed
