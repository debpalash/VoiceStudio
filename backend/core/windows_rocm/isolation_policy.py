"""Metadata-only isolation policy; safe for engine and pipeline admission."""
import sys
from importlib import metadata


def isolation_required():
    """Keep CTranslate2 out of every Windows ROCm Torch process.

    Torch's ROCm wheels load LLVM OpenMP and CTranslate2 loads Intel OpenMP.
    Both the ROCm 10 and the ROCm 7.2.1 recipes put them in one process when
    CT2 runs in-process, and on ROCm 7.2.1 that froze the whole backend with
    the GIL held during reference transcription (#4706), so every Windows
    ROCm Torch build runs faster-whisper in its separate inference process.
    """
    if sys.platform != "win32":
        return False
    try:
        return "+rocm" in metadata.version("torch").lower()
    except metadata.PackageNotFoundError:
        return False


ARGOS_UNAVAILABLE = (
    "Offline Argos translation is unavailable in the Windows ROCm environment: "
    "it runs CTranslate2 inside the backend process, and Torch and CTranslate2 use "
    "incompatible OpenMP runtimes there. Choose NLLB (local) or an online provider "
    "in the Engine dropdown. See docs/install/windows-rocm.md."
)


def argos_error():
    """Refuse Argos before `argostranslate.translate` loads CTranslate2 beside Torch."""
    return ARGOS_UNAVAILABLE if isolation_required() else None
