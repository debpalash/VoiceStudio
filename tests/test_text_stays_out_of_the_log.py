"""A translator's or language model's error can quote the text it was given.

Bug reports include the backend log and promise not to hold the user's text, so
these modules log the kind of error, never the message.
"""
import ast
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
#: Failures of the local model itself (loading it, moving it between devices).
_LOCAL_MODEL = ("NLLB", "MPS generate", "CTranslate2")


@pytest.mark.parametrize("name", [
    "api/routers/dub_translate.py", "api/routers/glossary.py", "services/translator.py",
    "services/translation_quality.py", "services/speech_rate.py", "services/refinement.py",
])
def test_no_log_line_holds_a_provider_message(name):
    tree = ast.parse((BACKEND / name).read_text(encoding="utf-8"))
    found = []
    for handler in (n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.name):
        for call in (n for n in ast.walk(handler) if isinstance(n, ast.Call)):
            target = call.func
            if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                    and target.value.id == "logger"):
                continue
            text = call.args[0].value if isinstance(call.args[0], ast.Constant) else ""
            if str(text).startswith(_LOCAL_MODEL):
                continue
            for arg in call.args[1:]:
                bare = arg.args[0] if isinstance(arg, ast.Call) and arg.args and getattr(
                    arg.func, "id", "") in ("str", "repr", "log_safe") else arg
                if isinstance(bare, ast.Name) and bare.id in (handler.name, "last_err"):
                    found.append(f"{name}:{call.lineno}: {text}")
    assert not found, "log the error's type instead: " + "; ".join(found)
