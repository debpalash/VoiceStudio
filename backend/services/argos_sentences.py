"""Argos translates without a network, as its name in the app promises.

Argos cuts text into sentences before translating. On its own, it refreshes that
splitter's catalogue from GitHub every time the app starts, and fails the whole
translation when it cannot: with no internet, a blocked host or a busy server.
The packs' own copy is in a format the current splitter no longer reads, so the
first use of a pack does need one download.

Here the files already on disk are used first and nothing is fetched. Only a pack
that was never prepared goes online, once, and installing a pack prepares it. If
that fails too, our own sentence rules cut the text and the translation goes on.

Some packs translate from a language the splitter does not know (Azerbaijani,
Bengali, Esperanto, Malay, Swahili and Tagalog when this was written). Argos could
never translate from those; here they always use our own rules.
"""
from __future__ import annotations

import json
import logging
import threading

logger = logging.getLogger("omnivoice.translate")

#: How long a translation waits for a splitter that still has to be fetched. The
#: download carries on, and later lines use it once it is ready.
TRANSLATE_WAIT_S = 20.0
INSTALL_WAIT_S = 120.0

#: Left in a pack whose language the splitter does not know, holding the splitter's
#: version, so that it is not looked for again until that changes.
_UNKNOWN = "voicestudio-own-rules.txt"

_lock = threading.Lock()


def _own_rules(text: str) -> list[str]:
    from services.sentence_chunker import _split_sentences

    return [sentence for sentence, _, _ in _split_sentences(text, min_sentence_len=1)] or [text]


def _open(sentencizer, online: bool):
    """The splitter Argos would open, from disk only unless ``online``."""
    import stanza
    from argostranslate import settings

    return stanza.Pipeline(
        lang=sentencizer.stanza_lang_code,
        dir=str(sentencizer.pkg.package_path / "stanza"),
        processors="tokenize",
        use_gpu=settings.device == "cuda",
        logging_level="WARNING",
        download_method="download_resources" if online else None,
    )


def _splitter_version() -> str:
    from importlib import metadata

    try:
        return metadata.version("stanza")
    except metadata.PackageNotFoundError:
        return "unknown"


def _is_unknown(sentencizer) -> bool:
    try:
        return (sentencizer.pkg.package_path / _UNKNOWN).read_text(encoding="utf-8") == _splitter_version()
    except (OSError, ValueError):
        return False


def _catalogue_lacks(sentencizer) -> bool:
    """Whether a current catalogue arrived and has no splitter for this language.

    Asked of the file, not guessed from the error: a damaged download or a Wi-Fi
    login page fails in the same ways and must be tried again.
    """
    try:
        text = (sentencizer.pkg.package_path / "stanza" / "resources.json").read_text(encoding="utf-8")
        catalogue = json.loads(text)
        # The format the splitter reads. The packs' older copy has no "packages".
        if "packages" not in catalogue["en"]:
            return False
        entry = catalogue.get(sentencizer.stanza_lang_code, {})
        return "alias" not in entry and "packages" not in entry
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _mark_unknown(sentencizer) -> None:
    try:
        (sentencizer.pkg.package_path / _UNKNOWN).write_text(_splitter_version(), encoding="utf-8")
    except OSError:
        logger.debug("Could not mark an Argos pack", exc_info=True)


def prepare(sentencizer, wait_s: float):
    """The pack's splitter, or None to use our own rules for now."""
    with _lock:
        if sentencizer.stanza_pipeline is not None:
            return sentencizer.stanza_pipeline
        # Still being fetched, or failed: do not wait again.
        if getattr(sentencizer, "_voicestudio_fetch", None) is not None or _is_unknown(sentencizer):
            return None
        try:
            sentencizer.stanza_pipeline = _open(sentencizer, online=False)
            return sentencizer.stanza_pipeline
        except Exception as exc:  # noqa: BLE001 - never prepared, or damaged
            logger.info("The Argos sentence splitter is not ready offline (%s)", type(exc).__name__)

        def fetch():
            try:
                sentencizer.stanza_pipeline = _open(sentencizer, online=True)
            except Exception as exc:  # noqa: BLE001 - offline, blocked, busy or unsupported
                logger.warning(
                    "Could not fetch the Argos sentence splitter (%s); using VoiceStudio's own rules",
                    type(exc).__name__,
                )
                if _catalogue_lacks(sentencizer):
                    _mark_unknown(sentencizer)

        fetching = threading.Thread(target=fetch, name="argos-sentences", daemon=True)
        sentencizer._voicestudio_fetch = fetching
        fetching.start()
        fetching.join(wait_s)
        return sentencizer.stanza_pipeline


def _split(sentencizer, text: str) -> list[str]:
    pipeline = prepare(sentencizer, TRANSLATE_WAIT_S)
    if pipeline is not None:
        try:
            return [sentence.text for sentence in pipeline(text).sentences]
        except Exception as exc:  # noqa: BLE001 - never lose a translation to its splitter
            logger.warning("The Argos sentence splitter failed (%s)", type(exc).__name__)
    return _own_rules(text)


def install() -> None:
    """Make Argos split sentences this way. Safe to call before every translation."""
    from argostranslate import sbd

    splitter = getattr(sbd, "StanzaSentencizer", None)
    if splitter is not None and hasattr(splitter, "lazy_pipeline"):
        splitter.split_sentences = _split


def prepare_pack(package) -> None:
    """Fetch what an installed pack still needs, so it later works offline."""
    from argostranslate import sbd

    splitter = getattr(sbd, "StanzaSentencizer", None)
    if splitter is None or not hasattr(splitter, "lazy_pipeline"):
        return
    if "stanza" in str(getattr(package, "packaged_sbd_path", None)):
        prepare(splitter(package), INSTALL_WAIT_S)
