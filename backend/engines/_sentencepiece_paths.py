"""Windows: let SentencePiece open its vocabulary from any folder.

Its native code opens files through the narrow Windows API, so a path with a
single non-English letter ("C:\\Users\\Jose" with an accent) fails with "No such
file or directory" (0.2.0 to 0.2.2). transformers then hands back ``False`` as
the tokenizer. Reading the file in Python and passing the bytes works.

The app calls ``install()``. Engines run in their own Python, which must not
import the app, so this file is also their launcher: ``python <this> main.py``.
"""
from __future__ import annotations

import importlib.abc
import os
import runpy
import sys


def _patch(module) -> None:
    processor = module.SentencePieceProcessor
    original = processor.LoadFromFile

    def load_from_file(self, filename):
        if isinstance(filename, str) and not filename.isascii() and os.path.isfile(filename):
            with open(filename, "rb") as file:
                return self.LoadFromSerializedProto(file.read())
        return original(self, filename)

    processor.LoadFromFile = load_from_file


class _Finder(importlib.abc.MetaPathFinder):
    """Patch sentencepiece when something imports it; never import it ourselves."""

    def find_spec(self, name, path=None, target=None):
        if name != "sentencepiece":
            return None
        later = sys.meta_path[sys.meta_path.index(self) + 1:]
        spec = next((s for f in later if (s := f.find_spec(name, path, target))), None)
        if spec is None or spec.loader is None:
            return spec
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            _patch(module)

        spec.loader.exec_module = exec_module
        return spec


def install() -> None:
    if not any(type(finder).__name__ == "_Finder" and type(finder).__module__ == __name__ for finder in sys.meta_path):
        sys.meta_path.insert(0, _Finder())


if __name__ == "__main__":
    install()
    # From here on, exactly as `python main.py` would have started.
    sys.argv = sys.argv[1:]
    sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))
    runpy.run_path(sys.argv[0], run_name="__main__")
