"""The editor and batch dubbing must agree on what counts as not translated."""
import json
from pathlib import Path

import pytest

from services.left_untranslated import left_untranslated

CASES = json.loads(
    (Path(__file__).parents[2] / "tests/fixtures/left_untranslated_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case):
    assert left_untranslated(case["source"], case["translated"], case["from"], case["to"]) is case["left"]
