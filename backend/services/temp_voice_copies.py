"""Remove copies of people's voices that an earlier run left in the temp folder.

Engines work on temporary copies of a voice clip or a recording. Each run deletes
its own, but one that crashed or was ended by the system could not, and Windows
does not reliably clear its temp folder.
"""
import logging
import os
import re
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


# Settings are written beside the real file and renamed into place. A run that is
# killed in between leaves its copy, which can hold tokens.
_UNFINISHED_SETTINGS = re.compile(r"\.(?:prefs|sentinel|env)\.[a-z0-9_]{8}\.tmp")


def sweep_unfinished_settings() -> int:
    """Delete unfinished settings files older than a day. Returns how many."""
    from core import config, user_env

    cutoff = time.time() - _MIN_AGE_S
    removed = 0
    env_file = user_env.env_file()
    for folder in {config.DATA_DIR, os.path.dirname(env_file)}:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in filter(_UNFINISHED_SETTINGS.fullmatch, names):
            path = os.path.join(folder, name)
            try:
                if os.path.exists(env_file) and os.path.samefile(path, env_file):
                    continue  # the user gave the real file such a name
                if os.lstat(path).st_mtime < cutoff:
                    os.remove(path)
                    removed += 1
            except OSError:
                continue
    return removed
