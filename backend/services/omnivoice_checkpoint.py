"""Which OmniVoice checkpoint the backend loads.

Lives apart from ``model_manager`` so the licence gate can read it without a
cyclic import.
"""
import importlib
import logging
import os
import re

logger = logging.getLogger(__name__)

_DEFAULT_OMNIVOICE_CHECKPOINT = "k2-fsa/OmniVoice"


def resolve_omnivoice_checkpoint() -> str:
    """Resolve the VoiceStudio TTS checkpoint from ``OMNIVOICE_MODEL``, self-healing
    a misconfigured value.

    A valid checkpoint is either a HuggingFace repo id (``org/repo`` — contains a
    ``/``) or an existing local directory. A bare token like ``"omnivoice"`` — a
    TTS *engine id* that leaked into ``OMNIVOICE_MODEL`` (e.g. a stale pref/env) —
    is neither, and would crash model load with *"omnivoice is not a local folder
    and is not a valid model identifier listed on huggingface.co/models"* (#693).
    Fall back to the default rather than 500 on every launch.
    """
    checkpoint = os.environ.get("OMNIVOICE_MODEL", "").strip()
    if not checkpoint:
        # Dynamic import: local_model_paths reaches back into model_manager.
        local = importlib.import_module("services.local_model_paths").get("tts", "omnivoice")
        if local:
            # Inventory must remain accessible to repair missing local folders.
            # The actual load path validates before opening weights.
            return local
        checkpoint = _DEFAULT_OMNIVOICE_CHECKPOINT
    if not checkpoint:
        return _DEFAULT_OMNIVOICE_CHECKPOINT
    if checkpoint == "test":
        # Test-suite sentinel (tests/conftest.py sets OMNIVOICE_MODEL=test):
        # return it verbatim. Self-healing it to the real default — "test"
        # is a bare token like the #693 engine-id leak — would hand every
        # app-booting test the real 2.3 GB k2-fsa/OmniVoice checkpoint,
        # which is exactly the download the sentinel exists to prevent. A
        # real load against "test" fails fast with a clear HF error instead.
        return checkpoint
    # Honor a HF repo id (org/repo) or an EXPLICIT local path (absolute, or with
    # a path separator). A bare token like "omnivoice" must NOT be treated as a
    # local dir even if a cwd-relative folder happens to share its name — that
    # is exactly the engine-id leak (#693), so self-heal to the default.
    if "/" in checkpoint or "\\" in checkpoint or os.path.isabs(checkpoint):
        return checkpoint
    logger.warning(
        "OMNIVOICE_MODEL=%r is not a HuggingFace repo id (org/repo) or a local "
        "path — falling back to %s (#693).",
        checkpoint, _DEFAULT_OMNIVOICE_CHECKPOINT,
    )
    return _DEFAULT_OMNIVOICE_CHECKPOINT


_AUDIO_TOKENIZER_FALLBACK_REPO = "eustlb/higgs-audio-v2-tokenizer"


def omnivoice_pin_kwargs(checkpoint: str) -> dict:
    """Reviewed-revision kwargs for ``OmniVoice.from_pretrained(checkpoint)``.

    A curated repo id gets its pinned ``revision`` so a model (re)load can never
    follow the Hub's moving ``main`` (2026-11-21 GPU node outage). A local
    directory or an unpinned custom repo gets none and loads as before. The
    fallback audio tokenizer repo is pinned independently.

    The revision is the one this machine already installed (VoiceStudio's
    marker, else the cache's recorded ``refs/main``), falling back to the
    curated pin only for a fresh install: an existing cache keeps loading the
    bytes the user has, offline and with no re-download (CLAUDE.md backward
    compatibility), while nothing follows the Hub's moving ``main`` again.
    """
    if os.path.isdir(checkpoint):
        return {}
    kwargs: dict = {}
    revision = _pinned_revision(checkpoint)
    if revision:
        kwargs["revision"] = revision
    revision = _pinned_revision(_AUDIO_TOKENIZER_FALLBACK_REPO)
    if revision:
        kwargs["tokenizer_fallback_revision"] = revision
    return kwargs


def checkpoint_proof_folder(checkpoint: str, load_options: dict) -> str | None:
    """Identify all local model and tokenizer bytes used by this pinned load."""
    if os.path.isdir(checkpoint):
        return os.path.realpath(checkpoint) if os.path.isdir(os.path.join(checkpoint, "audio_tokenizer")) else None
    revision = load_options.get("revision", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        return None
    from huggingface_hub import snapshot_download

    # Use exactly the revision passed to from_pretrained, with the same Hub
    # cache. A separately loaded fallback tokenizer has no proof in this tree.
    try:
        folder = snapshot_download(checkpoint, revision=revision, local_files_only=True)
    except (OSError, ValueError):
        return None
    return os.path.realpath(folder) if os.path.isdir(os.path.join(folder, "audio_tokenizer")) else None


def _pinned_revision(repo_id: str) -> "str | None":
    """Installed revision of a curated repo, else its pin; None if uncurated."""
    from services.hf_revisions import installed_revision

    try:
        from services.hf_cache_repair import hf_cache_home

        return installed_revision(repo_id, hf_cache_home())
    except (OSError, ValueError):
        return None


def omnivoice_asr_pin_kwargs() -> dict:
    """``load_asr_model`` kwargs pinning the default Whisper to its reviewed revision."""
    revision = _pinned_revision("openai/whisper-large-v3-turbo")
    return {"revision": revision} if revision else {}
