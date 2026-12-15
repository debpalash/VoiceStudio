"""Locate cached Hub snapshots and the files owned by a catalogue package."""
from __future__ import annotations

import os
from pathlib import Path


def hf_cache_dir() -> str:
    return (
        os.environ.get("HF_HUB_CACHE")
        or os.environ.get("HUGGINGFACE_HUB_CACHE")
        or os.environ.get("HF_HOME")
        or os.path.expanduser("~/.cache/huggingface")
    )


def _repo_dir_name(repo_id: str) -> str:
    """HF cache dir name for a repo: 'k2-fsa/OmniVoice' → 'models--k2-fsa--OmniVoice'."""
    return "models--" + repo_id.replace("/", "--")


def _hub_cache_roots() -> list[str]:
    """Candidate roots that directly contain ``models--*`` dirs.

    HF stores repos under ``$HF_HUB_CACHE`` (== ``$HF_HOME/hub`` by default). When
    only ``HF_HOME`` (or the ``~/.cache/huggingface`` default) is known, the repos
    live under the ``hub`` subdir — so we probe both ``<dir>`` (the
    ``HF_HUB_CACHE``-is-set case, e.g. VoiceStudio's Windows short cache) and
    ``<dir>/hub`` (the ``HF_HOME``-only case). Without this the WinError-448
    fallback would look one level too high and miss the cache (CodeRabbit #137).
    """
    base = hf_cache_dir()
    roots = [base]
    hub = os.path.join(base, "hub")
    if hub not in roots:
        roots.append(hub)
    return roots


def _snapshot_dirs(repo_id: str) -> list[str]:
    """Existing snapshot revision dirs for a repo across the candidate cache roots."""
    name = _repo_dir_name(repo_id)
    dirs: list[str] = []
    for root in _hub_cache_roots():
        snaps = os.path.join(root, name, "snapshots")
        try:
            for rev in os.listdir(snaps):
                rev_dir = os.path.join(snaps, rev)
                if os.path.isdir(rev_dir):
                    dirs.append(rev_dir)
        except OSError:
            continue
    return dirs


def _install_pending(snapshot_path: str) -> bool:
    """True while an install of this snapshot's own revision has not finished.

    The weight-presence check accepts any one plausible weight file, so a repo
    with several (OmniVoice's model plus ``audio_tokenizer/``) looked installed
    as soon as the smaller file landed: mid-download, or after a failed install.
    """
    from services.hf_revisions import install_pending_revision

    repo_dir = os.path.dirname(os.path.dirname(snapshot_path))
    return install_pending_revision(repo_dir) == os.path.basename(snapshot_path)


def _package_files(model: dict, snapshot_path: str) -> list[str]:
    """Files of one snapshot that this entry's ``allow_patterns`` select."""
    import fnmatch

    patterns = [str(p) for p in model.get("allow_patterns") or ()]
    found = []
    for root, _dirs, files in os.walk(snapshot_path):
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, snapshot_path).replace(os.sep, "/")
            if any(fnmatch.fnmatchcase(rel, pattern) for pattern in patterns):
                found.append(path)
    return found


def gguf_alias(path: Path, revision: str) -> Path:
    """Hard link created for audio.cpp when a snapshot points at a suffixless blob."""
    return path.with_name(f".{path.stem}-{revision[:12]}.audiocpp.gguf")


def complete_file(path: Path, expected_bytes: int | None) -> bool:
    """A missing, incomplete or concurrently removed weight is not installed."""
    try:
        return path.is_file() and (expected_bytes is None or path.stat().st_size == expected_bytes)
    except OSError:
        return False


def unlink_package_file(path: str, repo_dir: str, revision: str | None) -> int:
    """Remove a snapshot entry and only the cache-owned links to its blob."""
    entry = Path(path)
    repo = Path(repo_dir).resolve()
    # Do not follow a redirected snapshots directory or revision on deletion.
    if entry.parent.resolve() != repo / entry.parent.relative_to(repo_dir):
        raise OSError("Refusing to delete files through a redirected cache directory")
    if not entry.is_symlink():
        size = entry.stat().st_size
        entry.unlink()
        return size

    target = Path(os.path.realpath(path))
    if revision and entry.suffix == ".gguf":
        alias = gguf_alias(entry, revision)
        if not alias.is_symlink() and alias.is_file() and target.is_file() and alias.samefile(target):
            alias.unlink()
    entry.unlink()
    if target.parent != repo / "blobs" or not target.is_file() or _blob_referenced(repo_dir, str(target)):
        return 0
    size = target.stat().st_size
    target.unlink()
    return size


def _blob_referenced(repo_dir: str, blob: str) -> bool:
    """True when any snapshot file of this repo still resolves to ``blob``."""
    for root, _dirs, files in os.walk(os.path.join(repo_dir, "snapshots")):
        for name in files:
            path = os.path.join(root, name)
            if os.path.islink(path) and os.path.realpath(path) == blob:
                return True
    return False
