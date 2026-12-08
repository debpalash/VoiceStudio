"""The gallery submodule pin may only move forward along the gallery's main.

#3447 committed a stale submodule and reverted the pin from the #3438 bump to
the seed commit; these build a tiny gallery history and replay that move.
"""
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path, PureWindowsPath

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[1]

_SPEC = importlib.util.spec_from_file_location(
    "gallery_pin", Path(__file__).resolve().parents[1] / ".github" / "scripts" / "gallery_pin.py"
)
gallery_pin = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gallery_pin)


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _repo(tmp_path):
    repo = tmp_path / "gallery"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    shas = []
    for n in range(3):
        (repo / "manifest.json").write_text(str(n))
        _git(repo, "add", ".")
        _git(repo, "commit", "-q", "-m", f"c{n}")
        shas.append(_git(repo, "rev-parse", "HEAD"))
    _git(repo, "checkout", "-q", "-b", "side", shas[1])
    (repo / "x").write_text("x")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "side")
    side = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    return repo, shas, side


def test_forward_move_on_main_passes(tmp_path):
    repo, (seed, mid, tip), _ = _repo(tmp_path)
    assert gallery_pin.check(seed, tip, str(repo), "main") is None
    assert gallery_pin.check(tip, tip, str(repo), "main") is None


def test_stale_pointer_moving_backwards_is_refused(tmp_path):
    repo, (seed, mid, tip), _ = _repo(tmp_path)
    problem = gallery_pin.check(tip, seed, str(repo), "main")
    assert problem and "backwards" in problem


def test_unmerged_branch_commit_is_refused(tmp_path):
    repo, (seed, mid, tip), side = _repo(tmp_path)
    assert "not on the gallery's main" in gallery_pin.check(seed, side, str(repo), "main")


def test_unknown_commit_is_refused(tmp_path):
    repo, (seed, mid, tip), _ = _repo(tmp_path)
    assert "not a commit" in gallery_pin.check(seed, "f" * 40, str(repo), "main")


def test_workflow_validates_with_the_base_commit_checker():
    """A pull request must not be able to vouch for its own pin.

    `gallery-pin.yml` triggers on `.github/scripts/gallery_pin.py` itself, so a
    single commit could move the submodule and weaken `check()` together — and
    the weakened copy would be the code that validates the move. The workflow
    therefore runs the checker as it exists at the pull request's base commit;
    `cla.yml` gets the same property by sparse-checking `.github/scripts` from the
    base tree.
    """
    workflow = yaml.safe_load((_ROOT / ".github/workflows/gallery-pin.yml").read_text(encoding="utf-8"))
    run = workflow["jobs"]["pin"]["steps"][-1]["run"]
    assert 'git show "$BASE:.github/scripts/gallery_pin.py"' in run, (
        "the checker must be read from the pull request's base commit"
    )
    assert "python3 .github/scripts/gallery_pin.py" not in run, (
        "running the worktree copy lets a PR edit the checker that validates it"
    )
    assert 'python3 "$RUNNER_TEMP/gallery_pin.py"' in run
    # Shell redirection truncates the target even when the command fails, so an
    # extraction failure would leave an empty script that exits 0 and validates
    # nothing. The step has to stop instead.
    assert "cannot validate the pin" in run, (
        "a missing base copy of the checker must fail the step, not validate nothing"
    )


def _bash():
    git_bash = Path(os.environ.get("ProgramFiles", "")) / "Git/bin/bash.exe"
    bash = str(git_bash) if git_bash.is_file() else shutil.which("bash")
    if bash and PureWindowsPath(bash).parent.name.casefold() in {"system32", "sysnative"}:
        bash = None  # WSL launchers do not see the Windows temp repository.
    if bash is None:
        pytest.skip("needs a native bash")
    return bash


@pytest.mark.parametrize("base_path", ["voicestudio-gallery", "omnivoice-gallery"])
def test_workflow_reads_the_base_pin_from_the_base_submodule_path(tmp_path, base_path):
    """Renaming the submodule must not break the pin check.

    The gallery moved from `omnivoice-gallery` to `voicestudio-gallery`; reading
    the base pin at the new path failed with "exists on disk, but not in BASE".
    """
    pin = "5908cff55421b17ab585dd8873c8b16bd09b9359"
    url = "https://github.com/debpalash/voicestudio-gallery.git"
    repo = tmp_path / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(path):
        for old in repo.glob("*-gallery"):
            old.unlink()
        _git(repo, "rm", "-q", "--cached", "-r", "--ignore-unmatch", "omnivoice-gallery", "voicestudio-gallery")
        (repo / ".gitmodules").write_text(f'[submodule "{path}"]\n\tpath = {path}\n\turl = {url}\n')
        _git(repo, "add", ".gitmodules")
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{pin},{path}")
        _git(repo, "commit", "-q", "--allow-empty", "-m", path)
        return _git(repo, "rev-parse", "HEAD")

    base = commit(base_path)
    commit("voicestudio-gallery")

    workflow = yaml.safe_load((_ROOT / ".github/workflows/gallery-pin.yml").read_text(encoding="utf-8"))
    step = workflow["jobs"]["pin"]["steps"][-1]
    lookup = step["run"].split("git clone", 1)[0] + 'echo "$old $new"\n'
    result = subprocess.run(
        [_bash(), "-e", "-c", lookup], cwd=repo, capture_output=True, text=True,
        env={**os.environ, "BASE": base, "GALLERY": step["env"]["GALLERY"]},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [pin, pin]
