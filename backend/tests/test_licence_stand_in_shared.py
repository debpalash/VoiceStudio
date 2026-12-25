"""Both test folders' licence stand-ins must work when loaded together.

Each conftest puts a finder on ``sys.meta_path``. The first one used to skip the
finders after it, so running both folders in one go failed with "Licence not
accepted" depending on the order.
"""
import ast
import importlib.abc
import importlib.machinery
import sys
from pathlib import Path

import pytest

import services

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("conftest", ["tests/conftest.py", "backend/tests/conftest.py"])
def test_the_stand_in_passes_on_to_the_next_one(conftest, monkeypatch):
    tree = ast.parse((REPO / conftest).read_text(encoding="utf-8"))
    [cls] = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_LicenceDefaultFinder"]
    scope = {"importlib": importlib, "sys": sys, "_LICENCE_STUB": {"active": False}}
    exec(compile(ast.Module([cls], []), conftest, "exec"), scope)  # nosec B102 - our own conftest
    asked = []

    class OtherFolder(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            asked.append(name)
            return importlib.machinery.PathFinder.find_spec(name, path)

    first = scope["_LicenceDefaultFinder"]()
    monkeypatch.setattr(sys, "meta_path", [first, OtherFolder(), *sys.meta_path])
    assert first.find_spec("services.model_acceptance", services.__path__) is not None
    assert asked == ["services.model_acceptance"]
