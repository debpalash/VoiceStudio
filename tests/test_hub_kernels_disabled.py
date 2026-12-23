"""#4686: Hub kernels bind layers to the load device and break CPU placement.

With the optional ``kernels`` package installed, Transformers replaced GELU
with a CUDA-only Hub kernel. After the post-generation offload (or a failed
restore under low VRAM) left the shared TTS model on CPU, every generate failed
with ``NotImplementedError ... only available for these backends: [CUDA]``.
The backend turns Hub kernels off before Transformers is imported.
"""
import ast
import os
import subprocess
import sys
from pathlib import Path

# core/utils helpers imported earlier do not load Transformers.
_PROJECT_ROOTS = {"transformers", "services", "api", "omnivoice", "engines"}
MAIN = Path(__file__).resolve().parents[1] / "backend" / "main.py"


def _setdefault_line(tree, key):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "setdefault"
                and node.args and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == key):
            return node.lineno, node.args[1].value
    return None, None


def test_backend_disables_hub_kernels_before_importing_model_code():
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    line, value = _setdefault_line(tree, "USE_HUB_KERNELS")
    assert line is not None, "backend/main.py must default USE_HUB_KERNELS"
    assert value == "0"
    first_model_import = min(
        node.lineno for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
        and any(
            (getattr(node, "module", None) or "").split(".")[0] in _PROJECT_ROOTS
            or alias.name.split(".")[0] in _PROJECT_ROOTS
            for alias in node.names
        )
    )
    assert line < first_model_import
    # After .env / saved settings load, so a user's USE_HUB_KERNELS=1 wins
    # (setdefault before load_startup_env(override=False) would shadow it).
    env_load = min(
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_load_startup_env"
    )
    assert env_load < line


def test_transformers_honours_the_switch():
    """The env var is the switch Transformers reads (guards a rename upstream)."""
    code = (
        "import os; os.environ['USE_HUB_KERNELS']='0'\n"
        "from transformers.integrations import hub_kernels as h\n"
        "assert h._kernels_enabled() is False\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "USE_HUB_KERNELS"}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
