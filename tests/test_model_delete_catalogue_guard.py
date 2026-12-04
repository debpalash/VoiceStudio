"""``DELETE /models/{repo_id}`` is catalogue-scoped, not "any id in the HF cache".

The endpoint's own 404 text promises "run POST /models/install first", but the
code only used the catalogue lookup to choose between the shared-repo branch and
the whole-repo branch: an id that matched no catalogue entry fell through to
``scan_cache_dir()`` and deleted every cached revision of whatever repo id the
caller supplied. The Hugging Face cache is shared with every other tool on the
machine, so that removed models VoiceStudio never installed.
"""
from __future__ import annotations

import importlib
import os

import pytest
from fastapi import HTTPException

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")


def _download():
    return importlib.import_module("api.routers.setup.download")


def test_a_repo_id_outside_the_catalogue_never_reaches_the_cache(monkeypatch):
    download = _download()
    touched = []

    def scan_cache_dir():  # pragma: no cover — must not be reached
        touched.append(True)
        raise AssertionError("a non-catalogue repo id must not reach the HF cache")

    monkeypatch.setattr("huggingface_hub.scan_cache_dir", scan_cache_dir, raising=False)

    with pytest.raises(HTTPException) as err:
        download.delete_model("someone/elses-model")

    assert err.value.status_code == 404
    assert touched == []


def test_a_catalogue_model_still_reaches_the_cache_path(monkeypatch):
    """The refusal above did not turn the endpoint into a no-op."""
    download = _download()
    model = next(m for m in download.KNOWN_MODELS if not download.shares_repo(m))
    hits = []

    class _Info:
        repos: list = []

    def scan_cache_dir():
        hits.append(True)
        return _Info()

    monkeypatch.setattr("huggingface_hub.scan_cache_dir", scan_cache_dir, raising=False)

    with pytest.raises(HTTPException) as err:
        download.delete_model(download.model_key(model))

    # 404 here is "not installed", not "not ours": the cache was consulted.
    assert err.value.status_code == 404
    assert hits == [True]