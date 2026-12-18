"""Opt-in HarmoChrono output smoothing: off by default, fail-open, shape-safe."""
import os
import types

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

torch = pytest.importorskip("torch")

from core import prefs
from services import output_smoothing as osm


@pytest.fixture(autouse=True)
def _clean(tmp_path, monkeypatch):
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.delenv(osm.ENV_KEY, raising=False)
    monkeypatch.setattr(osm, "_iso", None)
    monkeypatch.setattr(osm, "_load_failed", False)


class _FakeIso:
    def reset(self):
        pass

    def process_array(self, wav, sr):
        assert sr == 48000
        return wav * 0.5


def test_off_by_default_returns_same_object():
    a = torch.randn(1, 24000)
    assert osm.smooth(a, 24000) is a


def test_enabled_keeps_shape_rate_dtype(monkeypatch):
    pytest.importorskip("torchaudio")
    prefs.set_(osm.PREF_KEY, True)
    monkeypatch.setattr(osm, "_iso", _FakeIso())
    for shape in [(24000,), (1, 24000), (2, 24001)]:
        a = torch.randn(*shape)
        out = osm.smooth(a, 24000)
        assert out.shape == a.shape and out.dtype == a.dtype
        assert not torch.equal(out, a)


def test_missing_model_fails_open_once(monkeypatch):
    prefs.set_(osm.PREF_KEY, True)
    calls = []

    def boom(*, download):
        calls.append(download)
        raise RuntimeError("offline")

    monkeypatch.setattr(osm, "_load", boom)
    a = torch.randn(1, 4800)
    assert osm.smooth(a, 48000) is a
    assert osm.smooth(a, 48000) is a
    assert calls == [False]  # offline load is never retried per generation


def test_inference_error_fails_open(monkeypatch):
    prefs.set_(osm.PREF_KEY, True)

    class Bad(_FakeIso):
        def process_array(self, wav, sr):
            raise ValueError("kaput")

    monkeypatch.setattr(osm, "_iso", Bad())
    a = torch.randn(1, 4800)
    assert osm.smooth(a, 48000) is a


def test_env_overrides_pref(monkeypatch):
    prefs.set_(osm.PREF_KEY, False)
    monkeypatch.setenv(osm.ENV_KEY, "1")
    assert osm.is_enabled()


def test_enable_requires_license_ack(monkeypatch):
    from fastapi import HTTPException
    from api.routers import settings as st

    monkeypatch.setattr(osm, "is_available", lambda: True)
    monkeypatch.setattr(osm, "download_model", lambda: None)
    monkeypatch.setattr(osm, "is_downloaded", lambda: True)
    with pytest.raises(HTTPException) as e:
        st.set_output_smoothing(st._OutputSmoothingBody(enabled=True))
    assert e.value.status_code == 400
    assert not osm.is_enabled()
    st.set_output_smoothing(st._OutputSmoothingBody(enabled=True, accept_license=True))
    assert osm.is_enabled()
    st.set_output_smoothing(st._OutputSmoothingBody(enabled=False))
    assert not osm.is_enabled()


def test_download_failure_does_not_enable(monkeypatch):
    from fastapi import HTTPException
    from api.routers import settings as st

    def fail():
        raise OSError("no network")

    monkeypatch.setattr(osm, "is_available", lambda: True)
    monkeypatch.setattr(osm, "download_model", fail)
    with pytest.raises(HTTPException) as e:
        st.set_output_smoothing(st._OutputSmoothingBody(enabled=True, accept_license=True))
    assert e.value.status_code == 502
    assert not osm.is_enabled()


def test_long_clip_passes_through(monkeypatch):
    prefs.set_(osm.PREF_KEY, True)
    monkeypatch.setattr(osm, "_iso", _FakeIso())
    a = torch.zeros(1, (osm.MAX_SECONDS + 1) * 8000)
    assert osm.smooth(a, 8000) is a
