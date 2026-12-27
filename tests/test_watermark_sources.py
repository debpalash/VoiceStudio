"""The watermark model arrives where huggingface.co is blocked.

AudioSeal's loader knows only that address, so every take there went out
without a watermark, with nothing but a line in the log.
"""
from __future__ import annotations

import hashlib
import importlib
from urllib.parse import urlsplit

import pytest

from services import endpoint_race, modelscope_source as ms, pinned_download

CONTENT = b"watermark model" * 10
HUB, MIRROR, MODELSCOPE = "huggingface.co", "hf-mirror.com", "modelscope.cn"


@pytest.fixture
def wm(monkeypatch, tmp_path):
    watermark = importlib.import_module("services.watermark")
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AUDIOSEAL_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(watermark, "_card_checkpoint", watermark._KNOWN_CHECKPOINTS.__getitem__)
    monkeypatch.setattr(watermark, "_repaired_cards", set())
    monkeypatch.setattr(endpoint_race, "mode", lambda: "auto")
    monkeypatch.setattr(pinned_download.time, "sleep", lambda _s: None)
    digest = hashlib.sha256(CONTENT).hexdigest()
    monkeypatch.setattr(ms, "files_for",
                        lambda *a: [ms.ModelFile(a[2], len(CONTENT), digest, digest)])
    watermark.up, watermark.asked = {}, []

    def fetch(url, dest, _size, _progress, *, patient):
        host = urlsplit(url).hostname
        watermark.asked.append(host)
        if host not in watermark.up:
            raise OSError("blocked")
        with open(dest, "wb") as out:
            out.write(watermark.up[host])
        return 0

    monkeypatch.setattr(pinned_download, "_fetch", fetch)
    monkeypatch.setattr(endpoint_race, "probe_endpoint", lambda e: endpoint_race.ProbeResult(
        endpoint=e, reachable=urlsplit(e).hostname in watermark.up))
    yield watermark
    del watermark.up, watermark.asked


def _load(wm, card=None):
    card = card or wm._GENERATOR_CARD
    path = wm._audioseal_checkpoint_path(wm._KNOWN_CHECKPOINTS[card])
    return wm._load_audioseal_model(card, lambda _card: path.read_bytes())


@pytest.mark.parametrize("answers", [HUB, MIRROR, MODELSCOPE])
def test_any_one_server_is_enough(wm, answers):
    wm.up[answers] = CONTENT
    for card in (wm._GENERATOR_CARD, wm._DETECTOR_CARD):
        assert _load(wm, card) == CONTENT
    # Addresses that do not answer the short probe cost no long timeout.
    assert wm.asked == [answers] * 2


def test_a_server_that_fails_the_probe_is_still_asked_last(wm, monkeypatch):
    """A proxy may refuse the probe's file and still deliver this one."""
    monkeypatch.setattr(endpoint_race, "probe_endpoint",
                        lambda e: endpoint_race.ProbeResult(endpoint=e, reachable=False))
    wm.up[HUB] = CONTENT
    assert _load(wm) == CONTENT
    assert wm.asked == [MODELSCOPE, HUB]


def test_a_file_already_there_is_not_fetched(wm):
    wm.up[HUB] = CONTENT
    _load(wm)
    wm.asked.clear()
    assert _load(wm) == CONTENT and wm.asked == []


def test_other_content_is_never_put_in_place(wm):
    wm.up.update({HUB: b"x" * len(CONTENT), MODELSCOPE: b"<html>"})
    with pytest.raises((RuntimeError, OSError)):
        _load(wm)
    assert not wm._checkpoint_cached(wm._GENERATOR_CARD)


def test_a_chosen_server_is_asked_first_and_modelscope_never(wm, monkeypatch):
    monkeypatch.setattr(endpoint_race, "mode", lambda: "manual")
    monkeypatch.setenv("HF_ENDPOINT", "https://models.example")
    with pytest.raises(OSError):
        _load(wm)
    assert wm.asked[:2] == ["models.example", HUB]
    assert set(wm.asked) == {"models.example", HUB}


def test_offline_asks_nobody(wm, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    wm.up[HUB] = CONTENT
    with pytest.raises(wm._CacheOnlyMiss):
        _load(wm)
    assert wm.asked == []


def test_the_file_list_covers_what_the_loader_reads():
    watermark = importlib.import_module("services.watermark")
    for checkpoint in watermark._KNOWN_CHECKPOINTS.values():
        assert len(ms.files_for(watermark.AUDIOSEAL_REPO, watermark.AUDIOSEAL_REVISION,
                                checkpoint.rsplit("/", 1)[-1])) == 1


def test_two_running_copies_of_the_app_download_it_once(wm, monkeypatch):
    """Both wrote to one partial file, and the second found it gone."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    wm.up[HUB] = CONTENT
    real, both = pinned_download.download, threading.Barrier(2)

    def slow(*args, **kwargs):
        try:
            both.wait(timeout=0.5)  # two at once only if nothing keeps them apart
        except threading.BrokenBarrierError:
            pass
        return real(*args, **kwargs)

    monkeypatch.setattr(pinned_download, "download", slow)
    with ThreadPoolExecutor(2) as copies:
        list(copies.map(wm._fetch_checkpoint, [wm._GENERATOR_CARD] * 2))
    assert wm.asked == [HUB]
