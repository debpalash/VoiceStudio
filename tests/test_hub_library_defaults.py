"""Keep huggingface_hub 2 / Transformers 5.25+ defaults from changing behaviour."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("source", "setting"),
    [
        ("backend/main.py", 'os.environ.setdefault("HF_HUB_DISABLE_SHARED_BLOBS", "1")'),
        ("backend/main.py", 'logging.getLogger("httpx2").setLevel(logging.WARNING)'),
        ("omnivoice/models/omnivoice.py", 'os.environ.setdefault("USE_HUB_KERNELS", "0")'),
    ],
)
def test_entry_points_keep_the_old_hub_behaviour(source, setting):
    assert setting in (ROOT / source).read_text(encoding="utf-8")


def test_cache_layout_is_chosen_before_anything_imports_the_hub():
    source = (ROOT / "backend/main.py").read_text(encoding="utf-8")
    default = source.index('setdefault("HF_HUB_DISABLE_SHARED_BLOBS"')
    assert source.index("_load_startup_env(_discovered_env") < default < source.index("\n_gate_hub_kernels()")
    early = re.findall(r"^\s*(?:import|from)\s+(?:huggingface_hub|transformers)\b.*", source[:default], re.M)
    assert not early, f"the Hub is imported before its cache layout is chosen: {early}"
