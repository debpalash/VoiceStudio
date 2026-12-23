"""Keep huggingface_hub 2 / Transformers 5.25+ defaults from changing behaviour."""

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
