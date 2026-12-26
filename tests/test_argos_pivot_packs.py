"""Argos pairs with no direct pack translate through English.

The Argos index is almost entirely ``xx → en`` and ``en → xx``; Argos itself
chains installed packs, so Spanish → French works once es → en and en → fr
are installed. The pack check and installer must agree with that, or a
non-English source dubbed into another non-English language can never start.
"""
from __future__ import annotations

import functools
import sys
import types

import pytest


class _Pack:
    def __init__(self, from_code: str, to_code: str):
        self.from_code = from_code
        self.to_code = to_code

    def download(self):
        return self


@pytest.fixture
def argos(monkeypatch):
    installed: list[tuple[str, str]] = []
    index = [_Pack(a, b) for a, b in [("es", "en"), ("en", "fr"), ("en", "es"), ("pt", "es")]]

    pkg = types.ModuleType("argostranslate.package")
    pkg.get_installed_packages = lambda: [
        types.SimpleNamespace(from_code=a, to_code=b) for a, b in installed
    ]
    pkg.update_package_index = lambda: None
    pkg.get_available_packages = lambda: index
    pkg.install_from_path = lambda pack: installed.append((pack.from_code, pack.to_code))
    root = types.ModuleType("argostranslate")
    root.package = pkg
    monkeypatch.setitem(sys.modules, "argostranslate", root)
    monkeypatch.setitem(sys.modules, "argostranslate.package", pkg)
    monkeypatch.delenv("OMNIVOICE_CACHE_DIR", raising=False)
    return installed


def _ready(status: dict) -> dict:
    return {p["target_lang"]: p["installed"] for p in status["pairs"]}


def test_pair_via_english_counts_as_installed(argos):
    from services import translation_engines

    argos.extend([("es", "en"), ("en", "fr")])

    status = translation_engines.argos_pack_status("es", ["fr", "de"])

    assert _ready(status) == {"fr": True, "de": False}


def test_install_routes_a_missing_pair_through_english(argos):
    from services import translation_engines

    status = translation_engines.install_argos_packs("es", ["fr"])

    assert argos == [("es", "en"), ("en", "fr")]
    assert _ready(status) == {"fr": True}


def test_install_prefers_a_direct_pack(argos):
    from services import translation_engines

    translation_engines.install_argos_packs("pt", ["es"])

    assert argos == [("pt", "es")]


def test_install_still_reports_a_pair_argos_cannot_reach(argos):
    from services import translation_engines

    with pytest.raises(ValueError, match="es → de"):
        translation_engines.install_argos_packs("es", ["de"])


@pytest.fixture
def loaded(argos, monkeypatch):
    """How Argos 1.11 finds a route: loaded packs keep the languages they were built with."""
    mod = types.ModuleType("argostranslate.translate")
    mod.installed_translates = []

    @functools.lru_cache()
    def get_installed_languages():
        languages: dict = {}
        for pair in argos:
            for code in pair:
                languages.setdefault(code, types.SimpleNamespace(code=code, to=[]))
            known = next((t for t in mod.installed_translates if t.pair == pair), None)
            if known is None:
                known = types.SimpleNamespace(pair=pair, to_lang=languages[pair[1]])
                mod.installed_translates.append(known)
            languages[pair[0]].to.append(known)
        return languages

    mod.get_installed_languages = get_installed_languages
    pkg = sys.modules["argostranslate.package"]
    install = pkg.install_from_path

    def install_and_refresh(pack):
        install(pack)
        get_installed_languages.cache_clear()  # all Argos itself does

    monkeypatch.setattr(pkg, "install_from_path", install_and_refresh)
    monkeypatch.setitem(sys.modules, "argostranslate.translate", mod)

    def routes(source: str) -> set[str]:
        found, frontier = set(), [get_installed_languages()[source]]
        while frontier:
            for step in frontier.pop().to:
                if step.to_lang.code not in found:
                    found.add(step.to_lang.code)
                    frontier.append(step.to_lang)
        return found

    return routes


def test_a_pack_already_in_use_chains_to_one_installed_later(loaded):
    from services import translation_engines

    translation_engines.install_argos_packs("es", ["en"])
    assert loaded("es") == {"en"}  # es → en is loaded now

    translation_engines.install_argos_packs("es", ["fr"])

    assert "fr" in loaded("es")


def test_packs_installed_before_a_failed_download_still_chain(loaded, monkeypatch):
    from services import translation_engines

    translation_engines.install_argos_packs("es", ["en"])
    assert loaded("es") == {"en"}

    with pytest.raises(ValueError, match="es → de"):
        translation_engines.install_argos_packs("es", ["fr", "de"])

    assert "fr" in loaded("es")
