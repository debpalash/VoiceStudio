"""A model from the Models page can be loaded by name without internet.

huggingface_hub records no ``refs/main`` for a pinned commit, and the plain
download path (the fallback when the faster one cannot be used) is pinned.
"""
from __future__ import annotations

import pytest

REPO = "k2-fsa/OmniVoice"
SHA = "a" * 40


@pytest.fixture
def pinned(tmp_path):
    """A repository as a pinned download leaves it."""
    repo = tmp_path / "models--k2-fsa--OmniVoice"
    snapshot = repo / "snapshots" / SHA
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    return repo


def _by_name(cache):
    """Where the hub finds the model by name alone, with no network."""
    from huggingface_hub import snapshot_download

    return snapshot_download(REPO, cache_dir=cache, local_files_only=True)


def test_a_finished_install_loads_by_name(tmp_path, pinned):
    from services import hf_revisions

    hf_revisions.remember_revision(REPO, SHA, str(tmp_path))
    assert _by_name(tmp_path) == str(pinned / "snapshots" / SHA)
    # A reinstall at another revision moves it along.
    newer = "b" * 40
    (pinned / "snapshots" / newer).mkdir()
    (pinned / "snapshots" / newer / "config.json").write_text("{}", encoding="utf-8")
    hf_revisions.remember_revision(REPO, newer, str(tmp_path))
    assert _by_name(tmp_path) == str(pinned / "snapshots" / newer)


def test_an_earlier_install_is_repaired_at_startup(tmp_path, pinned):
    from services import hf_revisions

    marker = pinned / "voicestudio-revision"
    marker.write_text(SHA + "\n", encoding="ascii")
    assert hf_revisions.restore_default_revisions(str(tmp_path)) == 1
    assert _by_name(tmp_path) == str(pinned / "snapshots" / SHA)
    assert hf_revisions.restore_default_revisions(str(tmp_path)) == 0


@pytest.mark.parametrize("state", ["pending", "no snapshot", "no marker", "broken marker", "has one"])
def test_startup_leaves_everything_else_alone(tmp_path, pinned, state):
    from services import hf_revisions

    marker, ref = pinned / "voicestudio-revision", pinned / "refs" / "main"
    if state != "no marker":
        marker.write_text({"no snapshot": "c" * 40, "broken marker": "main"}.get(state, SHA), encoding="ascii")
    if state == "pending":
        (pinned / hf_revisions.INSTALL_PENDING_MARKER).write_text(SHA, encoding="ascii")
    if state == "has one":
        ref.parent.mkdir()
        ref.write_text("d" * 40, encoding="ascii")
    assert hf_revisions.restore_default_revisions(str(tmp_path)) == 0
    assert ref.exists() == (state == "has one")
    if state == "has one":
        assert ref.read_text(encoding="ascii") == "d" * 40
    assert hf_revisions.restore_default_revisions(str(tmp_path / "missing")) == 0


def test_the_backend_repairs_at_startup():
    """The repair runs before engines load, not only when someone reinstalls."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "backend/main.py").read_text(encoding="utf-8")
    assert "restore_default_revisions(hf_cache_home())" in source
