"""One immutable Drama 3 repository, one explicitly installed file at a time."""
from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path

from engines.audiocpp.bootstrap import DRAMA3
from services.model_cache_files import complete_file

logger = logging.getLogger("omnivoice.audiocpp")

Q2 = "drama-3-backbone-8bit-experts-Q2_K.gguf"
Q3 = DRAMA3.default_package
Q4 = "drama-3-backbone-8bit-experts-Q4_K_S.gguf"
Q4_HIGH = "drama-3-backbone-8bit-F32-routers-BF16-embed-head-experts-Q4_K_S.gguf"
Q4_COMPACT = "drama-3-backbone-4bit-experts-Q4_K_S.gguf"

# LFS object IDs at DRAMA3.revision identify the original blob after Hub
# copy-mode repair replaces a broken snapshot link with a regular file.
LFS_SHA256 = {
    Q2: "5cb86588eff6404f4482830cfd3d69713f27115c02530a29f772535262fb7826",
    Q3: "c3f86b7e831e05769f21561950d6604d48edda684aa123b7ca763314fc5a6223",
    Q4: "4ffc1028e0133497a551c5661a6b709639c4ac0da38b8d421ee51f52ab4b0574",
    Q4_HIGH: "415e20ee598f51409864517b8e8b5efd51e50c45583a37c8ffaa70952fa15bd5",
    Q4_COMPACT: "5f71c8b52dc50ceaeb4c1fc99ba30db1333c0fbbaa4d6934fa6c7c7a3c9d3f62",
}

# Exact sizes at DRAMA3.revision. Never turn arbitrary environment values into
# Hub patterns (especially globs) or delete paths.
FILES = {
    Q2: ("Q2_K", 17_053_647_360),
    Q3: ("Q3_K_S", 20_325_204_480),
    Q4: ("Q4_K_S", 24_603_394_560),
    Q4_HIGH: ("Q4_K_S, F32 routers + BF16 embeddings/head", 25_634_025_024),
    Q4_COMPACT: ("Q4_K_S, 4-bit backbone", 23_371_670_016),
}


def _cached(name: str) -> bool:
    from huggingface_hub import try_to_load_from_cache

    try:
        path = try_to_load_from_cache(DRAMA3.repo_id, name, revision=DRAMA3.revision)
        return isinstance(path, str) and complete_file(Path(path), FILES[name][1])
    except OSError:
        return False


def choose_file(gb: float, *, cache_hint_gb: float = 0.0, cpu: bool = False) -> str:
    """Prefer the recommended precision, then an installed alternative. No downloads."""
    override = os.environ.get(DRAMA3.model_env, "").strip()
    explicit = os.environ.get(DRAMA3.package_env, "").strip()
    if override:
        path = Path(override)
        return (explicit or Q3) if path.is_dir() else path.name
    if explicit:
        return explicit
    # Reuse the closest smaller package offline after a GPU upgrade. Retain
    # existing Q3 installations even on smaller GPUs with staged experts.
    cache_gb = gb or cache_hint_gb
    if cache_gb >= 32:
        candidates = (Q4_HIGH, Q4, Q3, Q2)
    elif cache_gb >= 24:
        candidates = (Q4, Q3, Q2)
    elif gb >= 16 or not gb:
        candidates = (Q3, Q2)
    else:
        candidates = (Q2, Q3)
    if cpu:
        # A CPU selection has no GPU memory limit. Keep the smaller files
        # first and never suggest a new Q4 download or the opt-in 4-bit model.
        candidates += (Q4, Q4_HIGH)
    preferred = candidates[0]
    for name in candidates:
        if _cached(name):
            if name != preferred:
                logger.debug("Drama 3: reusing installed %s instead of %s", name, preferred)
            return name
    return preferred if gb else Q3


def package_for(gb: float, *, staged: bool, cache_hint_gb: float = 0.0, cpu: bool = False):
    name = choose_file(gb, cache_hint_gb=cache_hint_gb, cpu=cpu)
    if name not in FILES:
        return replace(DRAMA3, default_package=name)
    return replace(
        DRAMA3, default_package=name, expected_bytes=FILES[name][1],
        min_vram_gb=8.0 if staged else DRAMA3.min_vram_gb,
    )
