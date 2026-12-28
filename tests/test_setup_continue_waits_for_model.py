"""First-run setup unlocked Continue while the voice model was still downloading:
any bytes on disk counted as the model, so the studio opened without a voice."""
from __future__ import annotations

import huggingface_hub
import pytest

from services import hf_revisions

REPO = "k2-fsa/OmniVoice"
COMMIT = "a" * 40


@pytest.fixture
def download(tmp_path, monkeypatch):
    """OmniVoice's cache after its small tokenizer weights landed."""
    from api.routers.setup import wizard
    from services import model_cache_files as cache
    from services import tts_backend

    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    # The library binds its cache folder when first imported, maybe by another test.
    scan = huggingface_hub.scan_cache_dir
    monkeypatch.setattr(huggingface_hub, "scan_cache_dir", lambda: scan(tmp_path))
    monkeypatch.setattr(cache, "_hub_cache_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    snapshot = tmp_path / "models--k2-fsa--OmniVoice" / "snapshots" / COMMIT
    hf_revisions.mark_install_pending(REPO, COMMIT, str(tmp_path))
    return wizard, snapshot, tmp_path


def _write(path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as file:
        file.truncate(size)


def test_continue_waits_until_the_model_download_has_finished(download):
    wizard, snapshot, root = download
    assert wizard.setup_status()["models_ready"] is False
    _write(snapshot / "config.json", 100)
    assert wizard.setup_status()["models_ready"] is False
    _write(snapshot / "audio_tokenizer" / "model.safetensors", 800_000_000)
    assert wizard.setup_status()["models_ready"] is False
    _write(snapshot / "model.safetensors", 2_400_000_000)
    hf_revisions.clear_install_pending(REPO, COMMIT, str(root))
    assert wizard.setup_status()["models_ready"] is True
