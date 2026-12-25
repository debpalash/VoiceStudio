"""Tests never read or write the developer's real Hugging Face model cache."""
import os
from pathlib import Path


def test_the_model_cache_is_a_throwaway_folder():
    from huggingface_hub import constants

    data_dir = Path(os.environ["OMNIVOICE_DATA_DIR"]).resolve()
    assert Path(constants.HF_HUB_CACHE).resolve().is_relative_to(data_dir)
