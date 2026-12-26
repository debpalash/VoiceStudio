"""Argos, the default translator, must translate with no internet.

Its sentence splitter used to fetch a catalogue from GitHub on every start and
fail the whole translation when that did not work.
"""
import sys
import threading
from types import SimpleNamespace

import pytest

from services import argos_sentences

TEXT = "Good evening. Dr. Smith is here."


class Splitter:
    """Argos's StanzaSentencizer, as far as we use it."""

    stanza_lang_code = "en"

    def __init__(self, pkg):
        self.pkg = pkg
        self.stanza_pipeline = None

    def lazy_pipeline(self):
        raise AssertionError("Argos's own way of opening it goes online")

    split_sentences = lazy_pipeline


@pytest.fixture
def argos(monkeypatch, tmp_path):
    """Fake Argos and Stanza; ``opened`` lists how the splitter was opened."""
    state = SimpleNamespace(opened=[], on_disk=True, online=True, splits=True, sentences=["from the pack"])

    class Pipeline:
        def __init__(self, **options):
            method = options["download_method"]
            state.opened.append(method)
            if method is None and not state.on_disk:
                raise KeyError("packages")
            if method is not None:
                if callable(state.online):
                    state.online()
                elif not state.online:
                    raise ConnectionError("no network")

        def __call__(self, text):
            if not state.splits:
                raise RuntimeError(text)
            return SimpleNamespace(sentences=[SimpleNamespace(text=t) for t in state.sentences])

    sbd = SimpleNamespace(StanzaSentencizer=type("StanzaSentencizer", (Splitter,), {}))
    settings = SimpleNamespace(device="cpu")
    monkeypatch.setitem(sys.modules, "stanza", SimpleNamespace(Pipeline=Pipeline))
    monkeypatch.setitem(sys.modules, "argostranslate", SimpleNamespace(sbd=sbd, settings=settings))
    monkeypatch.setitem(sys.modules, "argostranslate.sbd", sbd)
    monkeypatch.setitem(sys.modules, "argostranslate.settings", settings)
    argos_sentences.install()
    state.package = SimpleNamespace(package_path=tmp_path, packaged_sbd_path=tmp_path / "stanza")
    state.splitter = sbd.StanzaSentencizer(state.package)
    return state


def test_a_prepared_pack_never_goes_online(argos):
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]
    assert argos.opened == [None]


@pytest.mark.parametrize("sentences", [
    # Argos's Arabic splitter returns these as one, and the pack then drops some.
    ["\u0627\u0646\u062a\u0638\u0631 14 \u062f\u0642\u064a\u0642\u0629.", "\u0647\u0644 \u062a\u0635\u062f\u0642\u061f",
     "\u0642\u0627\u0644 \u062f. \u0623\u062d\u0645\u062f \u0625\u0646 \u0627\u0644\u0633\u0639\u0631 3.5."],
    # Urdu, with its own full stop.
    ["\u0679\u0631\u06cc\u0646 14 \u0645\u0646\u0679\u06d4", "\u06a9\u0644 385 \u0679\u06a9\u0679\u06d4"],
])
def test_sentences_the_splitter_left_joined_are_cut(argos, sentences):
    argos.sentences = [" ".join(sentences)]
    assert argos.splitter.split_sentences("any") == sentences


@pytest.mark.parametrize("line, cut", [
    ("\u706b\u8f6614\u5206\u949f\u540e\u51fa\u53d1. \u6628\u5929\u6211\u4eec\u5356\u4e86385\u5f20\u7968.", ["\u706b\u8f6614\u5206\u949f\u540e\u51fa\u53d1.", "\u6628\u5929\u6211\u4eec\u5356\u4e86385\u5f20\u7968."]),
    ("\u706b\u8f6614\u5206\u949f\u540e\u51fa\u53d1 \u6628\u5929\u6211\u4eec\u5356\u4e86385\u5f20\u7968", ["\u706b\u8f6614\u5206\u949f\u540e\u51fa\u53d1", "\u6628\u5929\u6211\u4eec\u5356\u4e86385\u5f20\u7968"]),
    # A number, or a name set apart, stays with its phrase.
    ("\u5de5\u5382\u91cc\u4e00\u5171\u6709 385 \u540d\u5de5\u4eba\u5728\u5de5\u4f5c", ["\u5de5\u5382\u91cc\u4e00\u5171\u6709 385 \u540d\u5de5\u4eba\u5728\u5de5\u4f5c"]),
    ("\u6628\u5929\u6211\u89c1\u5230\u4e86 \u738b\u4f1f \u4ed6\u5f88\u9ad8\u5174", ["\u6628\u5929\u6211\u89c1\u5230\u4e86 \u738b\u4f1f", "\u4ed6\u5f88\u9ad8\u5174"]),
])
def test_chinese_without_its_own_full_stop_is_cut(argos, line, cut):
    argos.sentences = [line]
    assert argos.splitter.split_sentences("any") == cut


def test_chinese_is_cut_at_spaces_without_a_splitter(argos):
    argos.on_disk = argos.online = False
    first, second = "\u706b\u8f6614\u5206\u949f\u540e\u51fa\u53d1", "\u6628\u5929\u6211\u4eec\u5356\u4e86385\u5f20\u7968"
    assert argos.splitter.split_sentences(f"{first} {second}") == [first, second]


@pytest.mark.parametrize("line", ["Wir haben z. B. Karten. Ja.", "\u660e\u65e5\u306e\u671d \u99c5\u3067\u4f1a\u3044\u307e\u3057\u3087\u3046"])
def test_other_scripts_keep_the_splitters_own_cuts(argos, line):
    argos.sentences = [line]
    assert argos.splitter.split_sentences("any") == [line]


def test_an_unprepared_pack_is_fetched_once(argos):
    argos.on_disk = False
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]
    assert argos.opened == [None, "download_resources"]


def test_without_a_network_the_text_is_still_split(argos, caplog):
    argos.on_disk = argos.online = False
    for _ in range(3):
        assert argos.splitter.split_sentences(TEXT) == ["Good evening.", "Dr. Smith is here."]
    assert argos.opened == [None, "download_resources"]  # not once per line
    assert "ConnectionError" in caplog.text and "Smith" not in caplog.text


def _catalogue(argos, text):
    folder = argos.package.package_path / "stanza"
    folder.mkdir(exist_ok=True)
    (folder / "resources.json").write_text(text, encoding="utf-8")


def test_a_language_the_splitter_does_not_know_is_translated_and_looked_up_once(argos, monkeypatch):
    def unsupported():
        _catalogue(argos, '{"en": {"packages": {}}, "ms": {"lang_name": "Malay"}}')
        raise ValueError("No processors to load for language ms")

    monkeypatch.setattr(type(argos.splitter), "stanza_lang_code", "ms")

    argos.on_disk, argos.online = False, unsupported
    assert argos.splitter.split_sentences(TEXT) == ["Good evening.", "Dr. Smith is here."]
    after_restart = type(argos.splitter)(argos.package)
    assert after_restart.split_sentences(TEXT) == ["Good evening.", "Dr. Smith is here."]
    assert argos.opened == [None, "download_resources"]

    # A newer splitter may know it.
    monkeypatch.setattr(argos_sentences, "_splitter_version", lambda: "next")
    argos.online = True
    assert type(argos.splitter)(argos.package).split_sentences(TEXT) == ["from the pack"]


@pytest.mark.parametrize("catalogue", [
    None,  # offline
    "<html>Log in to the Wi-Fi</html>",
    '{"en": {"tokenize": {}}}',  # the pack's own, older copy
    '{"en": {"packages": {}}, "ms": {"packages": {}}}',  # known, but its model did not arrive
    '{"en": {"packages": {}}, "ms": {"alias": "id"}}',
    "[]",
])
def test_a_failed_download_is_tried_again_after_a_restart(argos, monkeypatch, catalogue):
    def fail():
        if catalogue is not None:
            _catalogue(argos, catalogue)
        raise ValueError("md5 mismatch")

    monkeypatch.setattr(type(argos.splitter), "stanza_lang_code", "ms")
    argos.on_disk, argos.online = False, fail
    argos.splitter.split_sentences(TEXT)
    argos.online = True
    assert type(argos.splitter)(argos.package).split_sentences(TEXT) == ["from the pack"]


def test_a_slow_download_does_not_hold_up_the_translation(argos, monkeypatch):
    release = threading.Event()
    argos.on_disk, argos.online = False, lambda: release.wait(10)
    monkeypatch.setattr(argos_sentences, "TRANSLATE_WAIT_S", 0.05)
    assert argos.splitter.split_sentences(TEXT) == ["Good evening.", "Dr. Smith is here."]
    release.set()
    argos.splitter._voicestudio_fetch.join(10)
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]


def test_one_packs_download_does_not_hold_up_another(argos, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(10)

    argos.on_disk, argos.online = False, slow
    installing = threading.Thread(target=argos_sentences.prepare, args=(argos.splitter, 10))
    installing.start()
    assert started.wait(10)
    argos.on_disk = True
    other = type(argos.splitter)(SimpleNamespace(package_path=tmp_path / "other"))
    split = []
    translating = threading.Thread(target=lambda: split.extend(other.split_sentences(TEXT)))
    translating.start()
    translating.join(2)
    waited = translating.is_alive()
    release.set()
    installing.join(10)
    translating.join(10)
    assert not waited and split == ["from the pack"]


def test_the_download_is_tried_again_once_the_network_is_back(argos, monkeypatch):
    argos.on_disk = argos.online = False
    argos.splitter.split_sentences(TEXT)
    argos.online = True
    assert argos.splitter.split_sentences(TEXT) != ["from the pack"]  # not on every line
    later = argos_sentences.time.monotonic() + argos_sentences.RETRY_AFTER_S + 1
    monkeypatch.setattr(argos_sentences.time, "monotonic", lambda: later)
    assert argos.splitter.split_sentences(TEXT) == ["from the pack"]


def test_an_old_catalogue_does_not_decide_that_a_language_is_unknown(argos, monkeypatch):
    monkeypatch.setattr(type(argos.splitter), "stanza_lang_code", "ms")
    _catalogue(argos, '{"en": {"packages": {}}}')
    argos.on_disk = argos.online = False
    argos.splitter.split_sentences(TEXT)
    argos.online = True
    assert type(argos.splitter)(argos.package).split_sentences(TEXT) == ["from the pack"]


def test_a_splitter_that_breaks_does_not_lose_the_line(argos, caplog):
    argos.splits = False
    assert argos.splitter.split_sentences(TEXT) == ["Good evening.", "Dr. Smith is here."]
    assert "Smith" not in caplog.text


def test_text_without_a_sentence_is_kept(argos):
    argos.on_disk = argos.online = False
    assert argos.splitter.split_sentences("...") == ["..."]


def test_installing_a_pack_prepares_it(argos, monkeypatch):
    from services import translation_engines

    argos.on_disk = False
    pack = SimpleNamespace(from_code="en", to_code="es", **vars(argos.package))
    other = SimpleNamespace(from_code="en", to_code="fr", **vars(argos.package))
    package = SimpleNamespace(get_installed_packages=lambda: [pack, other])
    monkeypatch.setitem(sys.modules, "argostranslate.package", package)
    monkeypatch.setattr(sys.modules["argostranslate"], "package", package, raising=False)

    translation_engines._prepare_argos_packs({("en", "es")})
    assert argos.opened == [None, "download_resources"]

    argos.online = False  # and an install without it still succeeds
    translation_engines._prepare_argos_packs({("en", "es")})


def test_an_argos_without_that_splitter_still_translates(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "argostranslate", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "argostranslate.sbd", None)
    argos_sentences.install()
    assert "keeps its own sentence splitter" in caplog.text


def test_it_fits_the_argos_we_ship():
    sbd = pytest.importorskip("argostranslate.sbd")
    argos_sentences.install()
    assert sbd.StanzaSentencizer.split_sentences is argos_sentences._split
    made = sbd.StanzaSentencizer(SimpleNamespace(from_code="pb"))
    assert made.stanza_pipeline is None and made.stanza_lang_code == "pt"
