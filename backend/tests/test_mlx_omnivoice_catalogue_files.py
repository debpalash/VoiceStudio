"""PR 4725 review: the MLX OmniVoice install is complete only with every loader file.

mlx-audio's OmniVoice ``post_load_hook`` builds the text tokenizer with
``AutoTokenizer.from_pretrained(model_path)`` (``tokenizer.json`` and
``tokenizer_config.json``) and the audio tokenizer with
``HiggsAudioTokenizer.from_pretrained(model_path / "audio_tokenizer")``
(``config.json`` next to its weights). A snapshot with only the two weight
files and the top-level config looked installed, then failed on first use.
"""
from __future__ import annotations

import os

from services import model_catalogue as mc

REPO = "mlx-community/OmniVoice-bf16"
LOADER_FILES = (
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "audio_tokenizer/config.json",
    "audio_tokenizer/model.safetensors",
)
# Shipped with the audio tokenizer at the pinned revision; listed so a partial
# download of that folder is not taken for an install.
CATALOGUED_EXTRA = ("audio_tokenizer/preprocessor_config.json",)


def _entry() -> dict:
    hit = [m for m in mc.KNOWN_MODELS if m.get("repo_id") == REPO]
    assert len(hit) == 1
    return hit[0]


def _snapshot(tmp_path, names) -> str:
    snap = tmp_path / "snapshots" / ("0" * 40)
    for name in names:
        path = snap / name
        path.parent.mkdir(parents=True, exist_ok=True)
        size = mc._WEIGHT_FLOORS.get(os.path.splitext(name)[1].lower(), 1)
        with open(path, "wb") as fh:
            fh.truncate(max(size, 2))  # sparse: floor-sized without writing the bytes
    return str(snap)


def test_required_files_cover_everything_the_loader_opens():
    required = set(_entry().get("required_files") or ())
    missing = [f for f in LOADER_FILES if f not in required]
    assert not missing, f"required_files misses loader files: {missing}"


def test_snapshot_without_the_tokenizer_files_is_not_installed(tmp_path):
    weights_only = ("config.json", "model.safetensors", "audio_tokenizer/model.safetensors")
    assert not mc.snapshot_is_complete(_entry(), _snapshot(tmp_path, weights_only))


def test_snapshot_with_every_loader_file_is_installed(tmp_path):
    assert mc.snapshot_is_complete(
        _entry(), _snapshot(tmp_path, LOADER_FILES + CATALOGUED_EXTRA))
