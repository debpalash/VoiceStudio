"""Model Catalogue entries and their Hugging Face cache state.

Shared by the setup routers and by services (engine disk usage), so services
never import a router module. ``api.routers.setup.models`` re-exports every
name here.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from services import model_cache_files as cache

# Preserve the setup router's existing imports and the shared catalogue API.
hf_cache_dir = cache.hf_cache_dir
_snapshot_dirs = cache._snapshot_dirs
_package_files = cache._package_files
_install_pending = cache._install_pending

logger = logging.getLogger("omnivoice.setup.models")

_YAML_PATH = Path(__file__).resolve().parents[1] / "config" / "models.yaml"


def _load_models_from_yaml() -> list[dict]:
    """Load model catalog from config/models.yaml.

    Falls back to an empty list if the file is missing or unreadable.
    The YAML file is read once at import time — restart to pick up edits.
    """
    try:
        import yaml  # PyYAML is already a transitive dep of huggingface_hub
        with open(_YAML_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        models = data.get("models", [])
        logger.info("Loaded %d models from %s", len(models), _YAML_PATH)
        return models
    except FileNotFoundError:
        logger.warning("models.yaml not found at %s — using empty catalog", _YAML_PATH)
        return []
    except Exception:
        logger.exception("Failed to load models.yaml — using empty catalog")
        return []


def model_key(model: dict) -> str:
    """Stable identity for API rows, installs, events and licence records.

    Entries sharing a repository use ``<repo_id>:<package>``. The Hub and
    its cache always use the underlying ``repo_id``.
    """
    return str(model.get("id") or model["repo_id"])


def shares_repo(model: dict, models: "list[dict] | None" = None) -> bool:
    """Other packages share this cache, including alternate Drama 3 weights."""
    return bool(model.get("package_revision")) or any(
        other.get("repo_id") == model["repo_id"] and model_key(other) != model_key(model)
        for other in (KNOWN_MODELS if models is None else models)
    )


KNOWN_MODELS = _load_models_from_yaml()


def model_for_host(model: dict) -> dict:
    """Keep the static registry probe-free. Resolve one package only on demand."""
    if "audiocpp-drama3" in (model.get("engines") or ()) and not model.get("package_revision"):
        from engines.audiocpp.drama3 import catalogue_model

        return catalogue_model(model)
    return model


def catalogue_entry(key: str, models: "list[dict] | None" = None) -> "dict | None":
    """Catalogue entry by identity (:func:`model_key`), else None."""
    entries = KNOWN_MODELS if models is None else models
    return next((model_for_host(m) for m in entries if model_key(m) == key), None)


# ── Weight-presence (truncated-cache) detection ─────────────────────────────
# A cache that downloaded config/tokenizer files but not the weight shard still
# occupies bytes on disk, so a size-only "installed" check (#352/#581/#606) reads
# it as installed and the first-run wizard hides the re-download button, stranding
# the user (#622). These helpers tell a *complete* snapshot from a truncated one by
# checking for a plausible weight file — the same class `download.py` guards at
# install time and `model_manager.py` repairs at load time. Shared here (the lowest
# module in the setup import graph; `download.py` imports from this module) so the
# floors live in exactly one place and can't drift between the three call sites.

_MIN_WEIGHT_BYTES = 5 * 1024 * 1024  # tensor formats: a real shard is ≥ a few MB

# Per-extension floors. ONNX graphs are legitimately small (a complete model can be
# well under 5 MB), so they get a lower floor that still rejects a bytes-only partial.
_WEIGHT_FLOORS = {
    ".safetensors": _MIN_WEIGHT_BYTES,
    ".bin": _MIN_WEIGHT_BYTES,
    ".ckpt": _MIN_WEIGHT_BYTES,
    ".pt": _MIN_WEIGHT_BYTES,
    ".pth": _MIN_WEIGHT_BYTES,
    ".gguf": _MIN_WEIGHT_BYTES,
    ".onnx": 64 * 1024,
}


def snapshot_has_weights(snapshot_path: str) -> bool:
    """True when a finished snapshot dir holds a plausible weight file.

    A snapshot is complete if it contains a recognized weight file meeting its
    per-extension floor OR any file ≥ the global 5 MB floor (the lenient catch for
    non-standard weight names). Returns True when the path can't be inspected — an
    un-walkable dir must never be reported as truncated, only a confirmed weight-less
    one. `getsize` follows symlinks, so HF's snapshot→blob links resolve correctly;
    a broken link (missing blob) raises OSError and is skipped, i.e. counts as absent.
    """
    try:
        for root, _dirs, files in os.walk(snapshot_path, followlinks=True):
            for f in files:
                try:
                    size = os.path.getsize(os.path.join(root, f))
                except OSError:
                    continue
                ext = os.path.splitext(f)[1].lower()
                floor = _WEIGHT_FLOORS.get(ext)
                if floor is not None and size >= floor:
                    return True
                if size >= _MIN_WEIGHT_BYTES:
                    return True
    except OSError:
        return True  # can't inspect — don't mislabel as truncated
    return False


def snapshot_is_complete(model: dict, snapshot_path: str) -> bool:
    """Apply the same catalogue requirements during installation and listing."""
    model = model_for_host(model)
    if model.get("engine") == "tinyasr":
        from services.hf_revisions import revision_for
        return Path(snapshot_path).name == revision_for(model["repo_id"]) and all(
            cache.complete_file(Path(snapshot_path) / name, size)
            for name, size in model["required_file_min_bytes"].items()
        )
    if revision := model.get("package_revision"):
        path = Path(snapshot_path) / model["required_files"][0]
        return path.parent.name == revision and cache.complete_file(path, model["package_bytes"])
    config_only = bool(model.get("config_only"))
    required = tuple(str(name) for name in (
        model.get("config_required_files") if config_only else model.get("required_files")
    ) or ())
    floors = model.get("required_file_min_bytes", {})
    if config_only and not required:
        return False
    try:
        present = all(
            os.path.isfile(os.path.join(snapshot_path, name))
            and os.path.getsize(os.path.join(snapshot_path, name)) >= (
                1 if config_only else floors.get(name, _WEIGHT_FLOORS.get(os.path.splitext(name)[1].lower(), 1))
            )
            for name in required
        )
        if not present:
            return False
        if config_only:
            return True
        # Declared required files are already an exact check; the any-weight
        # heuristic also needs the install of this revision to have finished.
        return snapshot_has_weights(snapshot_path) and (
            bool(required) or not _install_pending(snapshot_path)
        )
    except OSError:
        return False


def package_cache_usage(model: dict) -> "dict | None":
    """``{size_on_disk, nb_files}`` of an installed package entry, else None.

    For an entry that shares its Hub repository with other entries: complete
    only when a snapshot holds every required file, and sized by the files its
    ``allow_patterns`` select, so a sibling package never makes it look
    installed or inflates its size.
    """
    model = model_for_host(model)
    for snapshot in _snapshot_dirs(model["repo_id"]):
        if not snapshot_is_complete(model, snapshot):
            continue
        files = _package_files(model, snapshot)
        size = 0
        for path in files:
            try:
                size += os.path.getsize(path)
            except OSError:
                # A broken snapshot link (blob removed) adds nothing; the
                # required-files check above already vouched for completeness.
                continue
        return {"size_on_disk": size, "last_accessed": None, "nb_files": len(files)}
    return None
