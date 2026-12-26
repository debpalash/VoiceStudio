"""The editor and batch dubbing must agree on what counts as not translated."""
import json
import time
from pathlib import Path

import pytest

from services.left_untranslated import left_untranslated

CASES = json.loads(
    (Path(__file__).parents[2] / "tests/fixtures/left_untranslated_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case):
    assert left_untranslated(case["source"], case["translated"], case["from"], case["to"]) is case["left"]


def test_a_very_long_copied_line_is_judged_quickly():
    """The check runs on the backend's event loop."""
    name = "\u30ab" * 20_000
    started = time.monotonic()
    assert not left_untranslated(name, name, "ja", "en")
    assert left_untranslated(name + "\u3092\u898b\u305f", name + "\u3092\u898b\u305f", "ja", "en")
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("line", [
    [f"Word{n}" for n in range(40_000)],
    ["Ba" if n % 3 else "Du" for n in range(40_000)],
], ids=["copied title", "two words repeated"])
def test_a_very_long_copied_line_is_read_once(line):
    """Each doubling used to take four times as long (#5032)."""
    text = " ".join(line)
    started = time.perf_counter()
    assert not left_untranslated(text, text, "en", "fr")
    assert time.perf_counter() - started < 3
