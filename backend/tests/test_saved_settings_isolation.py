"""A setting one test saves is gone before the next test runs."""
from core import prefs


def test_one_saves_a_setting():
    prefs.set_("dictation.model_id", "left-behind")
    assert prefs.get("dictation.model_id") == "left-behind"


def test_two_does_not_see_it():
    assert prefs.get("dictation.model_id") is None
