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


def choose_file(gb: float) -> str:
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
    if gb >= 32:
        candidates = (Q4_HIGH, Q4, Q3, Q2)
    elif gb >= 24:
        candidates = (Q4, Q3, Q2)
    elif gb >= 16 or not gb:
        candidates = (Q3, Q2)
    else:
        candidates = (Q2, Q3)
    preferred = candidates[0]
    for name in candidates:
        if _cached(name):
            if name != preferred:
                logger.debug("Drama 3: reusing installed %s instead of %s", name, preferred)
            return name
    return preferred


def package_for(gb: float, *, staged: bool):
    name = choose_file(gb)
    if name not in FILES:
        return replace(DRAMA3, default_package=name)
    return replace(
        DRAMA3, default_package=name, expected_bytes=FILES[name][1],
        min_vram_gb=8.0 if staged else DRAMA3.min_vram_gb,
    )


def catalogue_model(model: dict) -> dict:
    """Project the selected package onto the existing licence and install identity."""
    from engines.audiocpp.drama3 import current_package

    filename = current_package().default_package
    if filename not in FILES:
        filename = Q3
    label, size = FILES[filename]
    return {
        **model,
        "label": f"{model['label']} ({label})",
        "size_gb": round(size / 1024**3, 2),
        "allow_patterns": [filename],
        "required_files": [filename],
        "package_revision": DRAMA3.revision,
        "package_bytes": size,
    }
