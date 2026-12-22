"""scripts/repo_graph.py picks tests and orders PRs from the real links between files."""
import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "repo_graph", Path(__file__).resolve().parents[1] / "scripts" / "repo_graph.py")
rg = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rg)

SOURCES = {
    "backend/core/base.py": "",
    "backend/services/engine.py": "def go():\n    from core.base import thing\n",
    "backend/api/route.py": "from services import engine\n",
    "backend/services/pkg/__init__.py": "from .inner import x\n",
    "backend/services/pkg/inner.py": "from ..engine import go\n",
    "tests/test_engine.py": "import services.engine\n",
    "tests/test_patched.py": "def test(m):\n    m.setattr('api.route.handler', 1)\n",
    "tests/test_reqs.py": "NAME = 'special-requirements.txt'\n",
    "backend/special-requirements.txt": "",
    "backend/lonely.py": "",
    "electron/src/renderer/src/lib/a.ts": "import { b } from '@/lib/b';\nexport * from '../x';",
    "electron/src/renderer/src/lib/b.ts": "",
    "electron/src/renderer/src/x/index.tsx": "",
    "electron/src/renderer/src/lib/a.test.ts": "import { a } from './a';\n",
    "electron/src/renderer/src/lib/b.test.ts": "const b = await import('./b');\n",
}


@pytest.fixture(scope="module")
def graph():
    return rg.Graph(list(SOURCES), SOURCES.__getitem__)


def test_links_lazy_relative_aliased_and_index_imports(graph):
    assert "backend/core/base.py" in graph.uses["backend/services/engine.py"]
    assert "backend/services/engine.py" in graph.uses["backend/services/pkg/inner.py"]
    assert graph.uses["electron/src/renderer/src/lib/a.ts"] == {
        "electron/src/renderer/src/lib/b.ts", "electron/src/renderer/src/x/index.tsx"}


def test_impact_takes_each_files_closest_tests(graph):
    found = rg.impact(graph, ["backend/services/engine.py", "electron/src/renderer/src/lib/b.ts"], 3)
    assert found["pytest"] == ["tests/test_engine.py"]  # not the farther test_patched.py
    assert found["vitest"] == ["electron/src/renderer/src/lib/b.test.ts"]
    # No direct test: look further.
    assert rg.impact(graph, ["backend/core/base.py"], 3)["pytest"] == ["tests/test_engine.py"]


def test_a_changed_test_runs_itself_and_a_named_file_finds_its_test(graph):
    assert rg.impact(graph, ["tests/test_patched.py"], 3)["pytest"] == ["tests/test_patched.py"]
    assert rg.impact(graph, ["backend/special-requirements.txt"], 3)["pytest"] == ["tests/test_reqs.py"]
    assert rg.impact(graph, ["backend/api/route.py"], 3)["pytest"] == ["tests/test_patched.py"]


def test_code_no_test_reaches_is_reported(graph):
    assert rg.impact(graph, ["backend/lonely.py"], 3)["untested"] == ["backend/lonely.py"]


def test_plan_ignores_generated_overlaps_and_contained_prs():
    def pr(number, *files, conflicts=(), draft=False, inside=()):
        return {"number": number, "files": set(files), "conflicts": list(conflicts),
                "draft": draft, "inside": list(inside)}

    overlaps, order = rg.plan([
        pr(1, "backend/a.py", conflicts=["backend/a.py"]),
        pr(2, "backend/b.py", "mobile/contract/openapi.json"),
        pr(3, "backend/c.py", "backend/b.py", "mobile/contract/openapi.json"),
        pr(4, "docs/x.md", draft=True),
        pr(5, "backend/b.py", inside=[3]),
    ])
    assert overlaps == {1: {}, 2: {3: ["backend/b.py"]}, 3: {2: ["backend/b.py"]}, 4: {}}
    assert order == [2, 3, 1, 4]


def test_contract_checks_count_as_tests():
    sources = {"electron/builder.mjs": "", "electron/tests/packaging-contract.mjs":
               "import x from '../builder.mjs';\n"}
    found = rg.impact(rg.Graph(list(sources), sources.__getitem__), ["electron/builder.mjs"], 3)
    assert found["smoke"] == ["electron/tests/packaging-contract.mjs"]


def test_a_deleted_file_still_finds_the_tests_of_its_users(monkeypatch, capsys, tmp_path):
    gone = "backend/services/engine.py"
    for name, text in SOURCES.items():
        if name != gone:
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(rg, "ROOT", tmp_path)
    monkeypatch.setattr(rg, "tracked", lambda: [n for n in SOURCES if n != gone])
    monkeypatch.setattr(rg, "changed", lambda _base: [gone])
    monkeypatch.setattr(rg, "git", lambda *args, **_kw: "\n".join(SOURCES))
    assert rg.main(["impact"]) == 0
    assert "tests/test_engine.py" in capsys.readouterr().out


def test_a_deleted_test_is_never_recommended(graph):
    gone = frozenset({"tests/test_engine.py"})
    found = rg.impact(graph, ["tests/test_engine.py", "backend/services/engine.py"], 3, gone)
    assert found["pytest"] == ["tests/test_patched.py"] and found["untested"] == []
