"""TinyASR is an optional CPU dictation runtime. Never fetch during a probe."""

import os
from pathlib import Path

import pytest

from services import sherpa_dictation as sd


def test_tinyasr_packs(monkeypatch, tmp_path):
    from services import tinyasr
    from services.model_catalogue import snapshot_is_complete

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(tinyasr, "library_path", lambda: tmp_path / "runtime")
    assert not any(s.kind == "tinyasr" for s in sd.picker_specs())
    tinyasr.library_path().touch()
    en = sd.get_spec("tinyasr-en")
    ru = sd.get_spec("tinyasr-ru")
    fr = sd.get_spec("tinyasr-fr")
    assert en.repo_id == ru.repo_id != fr.repo_id
    assert en.streaming and not en.recommended
    assert not sd.is_installed(en)
    with pytest.raises(FileNotFoundError):
        tinyasr.Recognizer(en)
    folder = tinyasr.snapshot()
    (folder / "models").mkdir(parents=True)
    entry = tinyasr.PACKS[en.repo_id]
    for path, size in entry["required_file_min_bytes"].items():
        with (folder / path).open("wb") as f:
            f.truncate(size)
    assert snapshot_is_complete(entry, str(folder))
    assert sd.is_installed(en) and sd.is_installed(ru) and not sd.is_installed(fr)
    assert {"tinyasr-en", "tinyasr-ru", "tinyasr-fr"} <= {
        s.id for s in sd.picker_specs()
    }
    with pytest.raises(ValueError, match="checksum"):
        tinyasr.Recognizer(en)
    (folder / en.files["vad"]).unlink()
    assert not sd.is_installed(en) and not snapshot_is_complete(entry, str(folder))


@pytest.mark.skipif(
    not os.environ.get("VS_TINYASR_SMOKE"), reason="requires local pinned English pack"
)
def test_native_dictation_and_recording(monkeypatch, tmp_path):
    import numpy as np
    import soundfile as sf
    from services import tinyasr
    from services.asr_backend import SherpaDictationBackend

    source = Path(os.environ["VS_TINYASR_SMOKE"])
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    snapshot = tinyasr.snapshot()
    snapshot.mkdir(parents=True)
    (snapshot / "models").symlink_to(
        source.resolve() / "models", target_is_directory=True
    )
    backend = SherpaDictationBackend("tinyasr-en")
    clip = (
        Path(__file__).resolve().parents[1]
        / "backend/assets/samples/dictation/en_conversational.wav"
    )
    result = backend.transcribe(str(clip))
    assert "quarterly report" in result["text"].lower()
    assert result["language"] == "en" and result["timestamps_available"]
    assert result["segments"][0]["words"][0]["start"] >= 0
    samples, sr = sf.read(clip, dtype="float32")
    session = backend._rec.stream("")
    seen = []
    for start in range(0, len(samples), sr // 50):
        seen.extend(session.push(samples[start : start + sr // 50], sr))
    seen.extend(session.finish())
    assert any(kind == "partial" and text for kind, text in seen)
    assert (
        "quarterly report"
        in " ".join(text for kind, text in seen if kind == "commit").lower()
    )
    assert not backend._rec.decode(np.zeros(32000, dtype="float32"), 16000, "")["text"]


def test_pack_uninstall_preserves_other_languages(monkeypatch, tmp_path):
    from api.routers.setup.download import delete_package_files
    from services import tinyasr
    from services.asr_backend import _recommended_asr_model, _repo_installed

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(tinyasr, "library_path", lambda: tmp_path / "runtime")
    tinyasr.library_path().touch()
    folder = tinyasr.snapshot()
    (folder / "models").mkdir(parents=True)
    en, fr = sd.get_spec("tinyasr-en"), sd.get_spec("tinyasr-fr")
    for spec in (en, fr):
        pack = tinyasr.PACKS[spec.repo_id]
        for name, size in pack["required_file_min_bytes"].items():
            with (folder / name).open("wb") as f:
                f.truncate(size)
        assert _repo_installed(spec.repo_id)
        assert (
            _recommended_asr_model("transcribe", spec.repo_id)["repo_id"]
            == spec.repo_id
        )
    vad = folder / en.files["vad"]
    assert delete_package_files(tinyasr.PACKS[en.repo_id]) > 0
    assert not _repo_installed(en.repo_id)
    assert vad.exists() and _repo_installed(fr.repo_id)
    assert delete_package_files(tinyasr.PACKS[fr.repo_id]) > 0
    assert not vad.exists() and not _repo_installed(fr.repo_id)


def test_mobile_pins_match_desktop():
    import json
    from services import tinyasr

    path = Path(__file__).resolve().parents[1] / "mobile/contract/models.json"
    models = [
        m for m in json.loads(path.read_text())["models"] if m["runtime"] == "tinyasr"
    ]
    assert models
    for m in models:
        spec = sd.get_spec(m["id"])
        pack = tinyasr.PACKS[spec.repo_id]
        assert m["revision"] == tinyasr.revision_for(m["repo"])
        assert spec.extra["language"] == m["config"]["language"]
        assert {f["path"]: f["sha256"] for f in m["files"]} == pack["checksums"]
        assert {f["path"]: f["size"] for f in m["files"]} == pack[
            "required_file_min_bytes"
        ]
