"""Temporary copies of people's voices must not outlive their use."""
import ast
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
SR = 16000


@pytest.fixture
def temp_folder(tmp_path, monkeypatch):
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _wav(path, seconds):
    tone = 0.3 * np.sin(np.linspace(0, 440 * seconds, int(SR * seconds)))
    sf.write(path, tone.astype("float32"), SR)
    return str(path)


def _aged(path, hours):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"speech")
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))
    return path


def test_cloning_from_a_long_recording_leaves_no_passage_behind(tmp_path, temp_folder, monkeypatch):
    import services.asr_backend as ab
    import services.tts_backend as tts

    monkeypatch.setattr(tts, "_reference_asr_identity", lambda: "fixed-recognizer")
    monkeypatch.setattr(ab, "transcribe_reference", lambda _path: "many spoken words here")
    monkeypatch.setattr(tts, "_prompt_disk_load", lambda _key: None)
    monkeypatch.setattr(tts, "_prompt_disk_save", lambda *_: None)
    encoded = []

    class Model:
        def create_voice_clone_prompt(self, audio, **_kw):
            encoded.append((audio, sf.info(audio).duration))
            return object()

    clip = _wav(tmp_path / "long.wav", 25)
    assert tts._get_clone_prompt(Model(), clip, None) is not None
    assert encoded[0][0] != clip and encoded[0][1] <= 15
    assert list(temp_folder.iterdir()) == []


def test_prepared_clips_are_deleted_when_the_app_closes(tmp_path):
    folder = tmp_path / "temp"
    folder.mkdir()
    clip = _wav(tmp_path / "long.wav", 45)
    script = (
        "import sys; sys.path[:0] = sys.argv[2:4]\n"
        "from services.tts_backend import _prepare_voxcpm_ref\n"
        "import os; made = _prepare_voxcpm_ref(sys.argv[1])\n"
        "assert made != sys.argv[1] and os.path.exists(made); print('made')\n"
    )
    env = {**os.environ, "TMPDIR": str(folder), "TEMP": str(folder), "TMP": str(folder)}
    run = subprocess.run(
        [sys.executable, "-c", script, clip, str(ROOT / "backend"), str(ROOT)],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert run.returncode == 0 and "made" in run.stdout, run.stderr
    assert list(folder.glob("voxcpm_ref_*")) == []
    assert Path(clip).exists()


def test_quitting_the_desktop_app_deletes_prepared_clips(tmp_path, temp_folder, monkeypatch):
    """Windows kills the backend right after this call, so exit handlers never run."""
    import main
    import services.tts_backend as tts
    from core import diagnostic_reports, run_sentinel

    monkeypatch.setattr("api.dependencies.check_admin", lambda _request: None)
    monkeypatch.setattr(diagnostic_reports, "prepare_shutdown", lambda: None)
    monkeypatch.setattr(run_sentinel, "clear_sentinel", lambda: True)
    monkeypatch.setattr(tts, "_VOXCPM_REF_PREP_CACHE", {})
    clip = _wav(tmp_path / "long.wav", 45)
    copy = Path(tts._prepare_voxcpm_ref(clip))
    assert copy.parent == temp_folder and copy.exists()

    assert main.prepare_deliberate_shutdown_during_startup(None) == {"prepared": True}
    assert not copy.exists()
    assert Path(clip).exists()

    monkeypatch.setattr(tts, "delete_prepared_refs", lambda: 1 / 0)
    assert main.prepare_deliberate_shutdown_during_startup(None) == {"prepared": True}


def test_a_later_start_removes_only_our_old_leftovers(temp_folder):
    from services.temp_voice_copies import sweep_leftover_voice_copies

    old = [
        _aged(temp_folder / "voxcpm_ref_a.wav", 30),
        _aged(temp_folder / "cosyvoice_ref_b.wav", 30),
        _aged(temp_folder / "moss-tts-nano-c" / "last.wav", 30),
    ]
    kept = [
        _aged(temp_folder / "voxcpm_ref_recent.wav", 1),
        _aged(temp_folder / "interview.wav", 30),
        _aged(temp_folder / "moss-tts-nano-c" / "notes.wav", 30),
    ]
    assert sweep_leftover_voice_copies() == 3
    assert not any(path.exists() for path in old)
    assert all(path.exists() for path in kept)


def test_the_sweep_keeps_a_copy_another_run_is_still_using(tmp_path, temp_folder, monkeypatch):
    import services.tts_backend as tts
    from services.temp_voice_copies import sweep_leftover_voice_copies

    monkeypatch.setattr(tts, "_VOXCPM_REF_PREP_CACHE", {})
    clip = _wav(tmp_path / "long.wav", 45)
    copy = tts._prepare_voxcpm_ref(clip)
    two_days_ago = time.time() - 48 * 3600
    os.utime(copy, (two_days_ago, two_days_ago))

    assert tts._prepare_voxcpm_ref(clip) == copy  # reused, so in use again
    assert sweep_leftover_voice_copies() == 0
    assert Path(copy).exists()

    os.remove(copy)
    again = Path(tts._prepare_voxcpm_ref(clip))  # a lost copy is made again
    assert again.parent == temp_folder and again.exists()
    assert sf.info(str(again)).duration <= tts._VOXCPM_REF_MAX_S


def test_the_sweep_does_not_follow_a_linked_folder(tmp_path, temp_folder):
    from services.temp_voice_copies import sweep_leftover_voice_copies

    mine = _aged(tmp_path / "music" / "last.wav", 30)
    try:
        (temp_folder / "moss-tts-nano-x").symlink_to(mine.parent, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not allow links")
    assert sweep_leftover_voice_copies() == 0
    assert mine.exists()


@pytest.mark.parametrize("place", ["default", "override", "link"])
def test_unfinished_settings_files_are_removed(tmp_path, monkeypatch, place):
    """A run killed while saving leaves the copy it was writing, tokens included."""
    from core import config, prefs, run_sentinel, user_env
    from services import temp_voice_copies

    data, home = tmp_path / "data", tmp_path / "home"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(data / "prefs.json"))
    home.mkdir()
    env_file = home / "env"
    monkeypatch.setattr(user_env, "USER_ENV_PATH", str(env_file))
    monkeypatch.delenv("OMNIVOICE_ENV_FILE", raising=False)
    if place == "override":
        monkeypatch.setattr(user_env, "USER_ENV_PATH", str(tmp_path / "unused" / "env"))
        monkeypatch.setenv("OMNIVOICE_ENV_FILE", str(env_file))
    elif place == "link":
        env_file.write_text("", encoding="utf-8")
        link = tmp_path / "linked-env"
        try:
            link.symlink_to(env_file)
        except OSError:
            pytest.skip("this system does not allow links")
        monkeypatch.setattr(user_env, "USER_ENV_PATH", str(link))

    def killed(*_args):
        raise KeyboardInterrupt

    # All three real writers name the files, so the sweep cannot drift from them.
    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", killed)
        patch.setattr(os, "unlink", lambda _path: None)
        with pytest.raises(KeyboardInterrupt):
            prefs._save({"a": 1})
        with pytest.raises(KeyboardInterrupt):
            user_env.set_user_env("HF_TOKEN", "secret")
        with pytest.raises(KeyboardInterrupt):
            run_sentinel._write_json_atomic(str(data / "run_sentinel.json"), {"a": 1})
    left = [path for path in (*data.iterdir(), *home.iterdir()) if path != env_file]
    assert len(left) == 3
    assert temp_voice_copies.sweep_unfinished_settings() == 0  # may still be in use

    for path in left:
        _aged(path, 30)
    kept = [_aged(data / name, 30) for name in ("prefs.json", ".prefs.backup.tmp", "notes.tmp")]
    assert temp_voice_copies.sweep_unfinished_settings() == 3
    assert not any(path.exists() for path in left)
    assert all(path.exists() for path in kept)


@pytest.mark.parametrize("linked", [False, True])
def test_the_live_env_file_is_kept_whatever_its_name(tmp_path, monkeypatch, linked):
    from core import config, user_env
    from services.temp_voice_copies import sweep_unfinished_settings

    live = _aged(tmp_path / "home" / ".env.abcdefgh.tmp", 30)
    named = live
    if linked:
        named = tmp_path / "env-link"
        try:
            named.symlink_to(live)
        except OSError:
            pytest.skip("this system does not allow links")
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OMNIVOICE_ENV_FILE", str(named))
    monkeypatch.setattr(user_env, "USER_ENV_PATH", str(tmp_path / "unused"))
    assert sweep_unfinished_settings() == 0
    assert live.exists()


def test_startup_runs_the_sweeps():
    tree = ast.parse((ROOT / "backend" / "main.py").read_text(encoding="utf-8"))
    phase = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_phase_b")
    called = {n.func.id for n in ast.walk(phase) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert {"sweep_leftover_voice_copies", "sweep_unfinished_settings"} <= called
