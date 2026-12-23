"""Make speechbrain's lazy-import guard work on Windows (#630/#611/#647).

speechbrain 1.x keeps optional integrations (``k2_fsa``, ``numba`` losses,
``spacy``/``flair``) in ``sys.modules`` as ``LazyModule`` redirects. Stray
introspection, such as PyTorch's operator registration walking ``sys.modules``
through the stdlib ``inspect`` module, touches them. speechbrain ignores those
accesses with ``filename.endswith("/inspect.py")``, which never matches a
Windows path, so the redirect really imports the absent package and raises
``ImportError: Lazy import of LazyModule(...k2_fsa...) failed`` inside whatever
import happened to be running: WhisperX transcription, or OmniVoice, which then
reports itself as not installed.

Any import can be the one that trips it, so the fix must not depend on which
feature loads speechbrain first. :func:`install` patches the module at once when
it is already loaded and otherwise the moment it loads. It never imports
speechbrain itself (that costs seconds). A real access from user code with the
optional package missing still raises ImportError.
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import inspect
import logging
import sys
import warnings

logger = logging.getLogger("omnivoice.speechbrain_compat")

_TARGET = "speechbrain.utils.importutils"
_MARKER = "_omnivoice_xplat_guard"


def _ensure_module(self, stacklevel):
    """``LazyModule.ensure_module`` with a separator-agnostic inspect.py check."""
    importer_frame = None
    try:
        importer_frame = inspect.getframeinfo(sys._getframe(stacklevel + 1))
    except AttributeError:
        warnings.warn(
            "Failed to inspect frame to check if we should ignore importing a "
            "module lazily (VoiceStudio cross-platform guard)."
        )
    if importer_frame is not None:
        # Not os.path.basename: that only knows the host's own separator.
        base = importer_frame.filename.replace("\\", "/").rsplit("/", 1)[-1]
        if base == "inspect.py":
            raise AttributeError()
    if self.lazy_module is None:
        try:
            if self.package is None:
                self.lazy_module = importlib.import_module(self.target)
            else:
                self.lazy_module = importlib.import_module(f".{self.target}", self.package)
        except Exception as e:  # noqa: BLE001 — match upstream: wrap as ImportError
            raise ImportError(f"Lazy import of {repr(self)} failed") from e
    return self.lazy_module


def _patch(module) -> None:
    lazy = getattr(module, "LazyModule", None)
    if lazy is None or getattr(lazy, _MARKER, False):
        return
    lazy.ensure_module = _ensure_module
    setattr(lazy, _MARKER, True)
    logger.debug("speechbrain LazyModule guard hardened for cross-platform inspect.py check")


class _PatchOnImport(importlib.abc.MetaPathFinder):
    """Patch ``speechbrain.utils.importutils`` right after it executes."""

    def find_spec(self, name, path=None, target=None):
        if name != _TARGET:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None or spec.loader is None:
            return spec
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            _patch(module)

        spec.loader.exec_module = exec_module
        return spec


def install() -> None:
    """Harden speechbrain now if loaded, else when it loads. Safe to repeat."""
    module = sys.modules.get(_TARGET)
    if module is not None:
        _patch(module)
    elif not any(isinstance(finder, _PatchOnImport) for finder in sys.meta_path):
        sys.meta_path.insert(0, _PatchOnImport())
