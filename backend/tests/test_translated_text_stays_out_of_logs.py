"""Argos logs each sentence it translates; that must not reach our logs."""
import logging

from core.logging_filter import install_user_text_filter


def test_translated_sentences_are_not_logged(caplog, monkeypatch):
    logger = logging.getLogger("argostranslate.utils")
    monkeypatch.setattr(logger, "filters", [])
    install_user_text_filter()
    install_user_text_filter()
    assert len(logger.filters) == 1
    # What importing Argos does, after our start-up has run.
    monkeypatch.setattr(logger, "level", logging.INFO)
    logging.Logger.manager._clear_cache()
    with caplog.at_level(logging.DEBUG):
        logger.info("('sentences', ['my private sentence'])")
        logger.warning("package is damaged")
    assert "my private sentence" not in caplog.text
    assert "package is damaged" in caplog.text


def test_the_app_installs_it():
    import main  # noqa: F401

    filters = logging.getLogger("argostranslate.utils").filters
    assert any(type(f).__name__ == "QuietBelowWarning" for f in filters)
