#!/usr/bin/env python3
"""Dependency graph of this repository: what a change can break, and which PRs collide.

    python scripts/repo_graph.py impact [FILE ...]   tests to run for a change
    python scripts/repo_graph.py why FILE TEST       how the two are connected
    python scripts/repo_graph.py prs                 open PRs: conflicts, overlaps, merge order
    python scripts/repo_graph.py overview            area-level map as Mermaid, plus hub files

Without files, `impact` uses the difference from the merge base with origin/main
plus uncommitted work. Edges come from Python and TypeScript imports, dotted module
names in strings (monkeypatch targets), and repository files named in tests, so a
workflow, requirements file or doc finds the test that checks it.

This picks tests while iterating. It cannot see every link (runtime registries,
HTTP routes), so CI still runs the full suite before a merge.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PY_ROOTS = ("backend/", "", "cli/")
JS = (".ts", ".tsx", ".mts", ".js", ".mjs", ".jsx")
JS_ALIASES = {"@/": "electron/src/renderer/src/", "@shared/": "electron/src/shared/"}
JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bvi\.mock\s*\(\s*)['"]([^'"\n]+)['"]""")
DOTTED = re.compile(r"[a-z_]\w*(?:\.\w+)+")
# Regenerated or per-language files: an overlap there is mechanical, not a design clash.
MECHANICAL = re.compile(
    r"/i18n/locales/|^mobile/contract/|^docs/STRUCTURE\.md$|^docs/readme/|"
    r"^docs/licensing/model-license-data\.json$|^changelog\.d/|^(?:bun|uv)\.lock$")


def git(*args: str, check: bool = True) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True,
                          encoding="utf-8", errors="replace").stdout


def is_test(path: str) -> bool:
    name = PurePosixPath(path).name
    return (name.startswith("test_") and name.endswith(".py")) or bool(
        re.search(r"\.test\.[mc]?[jt]sx?$", name)) or bool(re.search(r"-(?:smoke|contract)\.mjs$", name))


class Graph:
    """`uses[a]` holds the files *a* depends on; `used_by` is the reverse."""

    def __init__(self, files: list[str], read=None):
        self.files = set(files)
        self.uses: dict[str, set[str]] = defaultdict(set)
        self.used_by: dict[str, set[str]] = defaultdict(set)
        self._read = read or (lambda p: (ROOT / p).read_text(encoding="utf-8", errors="replace"))
        names = defaultdict(list)
        for path in files:
            names[PurePosixPath(path).name].append(path)
        self._unique = {n: p[0] for n, p in names.items() if len(p) == 1 and "." in n}
        for path in files:
            if path.endswith(".py"):
                self._python(path)
            elif path.endswith(JS):
                self._script(path)

    def _link(self, source: str, target: str | None) -> None:
        if target and target != source:
            self.uses[source].add(target)
            self.used_by[target].add(source)

    def _module(self, dotted: str) -> str | None:
        """The file for a module, or for the module that holds an attribute."""
        parts = dotted.split(".")
        while parts:
            stem = "/".join(parts)
            for root in PY_ROOTS:
                for candidate in (f"{root}{stem}.py", f"{root}{stem}/__init__.py"):
                    if candidate in self.files:
                        return candidate
            parts.pop()
        return None

    def _python(self, path: str) -> None:
        try:
            tree = ast.parse(self._read(path))
        except (SyntaxError, ValueError, OSError):
            return
        parent = list(PurePosixPath(path).parent.parts)
        if parent[:1] == ["backend"]:
            parent = parent[1:]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._link(path, self._module(alias.name))
            elif isinstance(node, ast.ImportFrom):
                base = parent[: len(parent) - node.level + 1] if node.level else []
                prefix = ".".join([*base, *([node.module] if node.module else [])])
                for alias in node.names:
                    self._link(path, self._module(f"{prefix}.{alias.name}" if prefix else alias.name))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and is_test(path):
                self._named(path, node.value)

    def _named(self, path: str, text: str) -> None:
        if len(text) > 200 or "\n" in text:
            return
        if text in self.files:
            self._link(path, text)
        elif text in self._unique:
            self._link(path, self._unique[text])
        elif DOTTED.fullmatch(text):
            self._link(path, self._module(text))

    def _script(self, path: str) -> None:
        try:
            source = self._read(path)
        except OSError:
            return
        for spec in JS_IMPORT.findall(source):
            self._link(path, self._resolve(path, spec))
        if is_test(path):
            for text in re.findall(r"""['"]([\w./-]+\.\w{2,4})['"]""", source):
                self._link(path, text if text in self.files else self._unique.get(PurePosixPath(text).name))

    def _resolve(self, path: str, spec: str) -> str | None:
        for alias, target in JS_ALIASES.items():
            if spec.startswith(alias):
                base = target + spec[len(alias):]
                break
        else:
            if not spec.startswith("."):
                return None
            parts: list[str] = []
            for part in (*PurePosixPath(path).parent.parts, *PurePosixPath(spec.split("?")[0]).parts):
                if part == "..":
                    if not parts:
                        return None
                    parts.pop()
                elif part != ".":
                    parts.append(part)
            base = "/".join(parts)
        for suffix in ("", *JS, ".d.ts", ".json", *(f"/index{ext}" for ext in JS)):
            if base + suffix in self.files:
                return base + suffix
        return None

    def reach(self, starts, depth: int) -> dict[str, int]:
        """Every file that depends on *starts* within *depth* steps, with its distance."""
        seen = {s: 0 for s in starts}
        queue = deque(seen)
        while queue:
            node = queue.popleft()
            if seen[node] < depth:
                for user in self.used_by.get(node, ()):
                    if user not in seen:
                        seen[user] = seen[node] + 1
                        queue.append(user)
        return seen

    def path(self, source: str, test: str) -> list[str]:
        came: dict[str, str | None] = {source: None}
        queue = deque([source])
        while queue:
            node = queue.popleft()
            if node == test:
                chain = [node]
                while came[chain[-1]] is not None:
                    chain.append(came[chain[-1]])  # type: ignore[arg-type]
                return chain[::-1]
            for user in sorted(self.used_by.get(node, ())):
                if user not in came:
                    came[user] = node
                    queue.append(user)
        return []


def tracked() -> list[str]:
    listed = git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    return [p for p in dict.fromkeys(listed) if (ROOT / p).is_file()]


def changed(base: str) -> list[str]:
    merge_base = git("merge-base", base, "HEAD").strip()
    return sorted({*git("diff", "--name-only", merge_base).splitlines(),
                   *git("ls-files", "--others", "--exclude-standard").splitlines()})


def impact(graph: Graph, files: list[str], depth: int, gone: frozenset[str] = frozenset()) -> dict:
    """Tests per changed file from the closest step that has any, up to *depth* steps.

    Following every step for every file would select most of the suite as soon
    as a hub module is one import away.
    """
    reached: dict[str, int] = {}
    untested = []
    for name in (f for f in files if f in graph.files):
        found = {p: d for p, d in graph.reach([name], depth).items() if is_test(p) and p not in gone}
        if found:
            nearest = max(1, min(found.values()))
            for p, d in found.items():
                if d <= nearest:
                    reached[p] = min(d, reached.get(p, d))
        elif name.endswith((".py", *JS)) and not (name in gone and is_test(name)):
            untested.append(name)
    tests = sorted(reached, key=lambda p: (reached[p], p))
    return {
        "changed": files,
        "pytest": [t for t in tests if t.endswith(".py")],
        "vitest": [t for t in tests if re.search(r"\.test\.[jt]sx?$", t)],
        "smoke": [t for t in tests if t.endswith(".mjs")],
        "untested": untested,
    }


def pull_requests(limit: int) -> list[dict]:
    out = subprocess.run(
        ["gh", "pr", "list", "--state", "open", "--limit", str(limit), "--json",
         "number,title,author,closingIssuesReferences,isDraft"],
        cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout
    return [{"number": p["number"], "title": p["title"], "draft": p["isDraft"],
             "author": p["author"]["login"],
             "closes": [i["number"] for i in p["closingIssuesReferences"]]} for p in json.loads(out)]


def conflicts(base: str, head: str) -> list[str]:
    done = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", base, head],
                          cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode > 1:
        raise RuntimeError(done.stderr.strip() or "git merge-tree failed")
    return [line for line in done.stdout.splitlines()[1:] if line] if done.returncode else []


def plan(prs: list[dict]) -> tuple[dict, list[int]]:
    """Real overlaps between PRs, and an order that merges the least entangled first.

    A PR whose commits another open PR already carries is not part of the plan.
    """
    prs = [p for p in prs if not p.get("inside")]
    overlaps: dict[int, dict[int, list[str]]] = {p["number"]: {} for p in prs}
    for i, a in enumerate(prs):
        for b in prs[i + 1:]:
            shared = sorted(f for f in a["files"] & b["files"] if not MECHANICAL.search(f))
            if shared:
                overlaps[a["number"]][b["number"]] = overlaps[b["number"]][a["number"]] = shared
    order = sorted(prs, key=lambda p: (p["draft"], len(p.get("conflicts", [])),
                                       len(overlaps[p["number"]]), len(p["files"]), p["number"]))
    return overlaps, [p["number"] for p in order]


def area(path: str) -> str:
    parts = PurePosixPath(path).parts
    keep = 6 if path.startswith("electron/src/renderer/src/features/") else 3 if parts[0] in (
        "backend", "electron") else 1
    return "/".join(parts[:-1][:keep]) or "(root)"


def overview(graph: Graph, edges: int) -> str:
    links: Counter = Counter()
    for source, targets in graph.uses.items():
        if not is_test(source):
            links.update((area(source), area(t)) for t in targets if area(t) != area(source))
    ids: dict[str, str] = {}
    lines = ["```mermaid", "graph LR"]
    for (a, b), count in links.most_common(edges):
        left, right = (ids.setdefault(x, f"n{len(ids)}") for x in (a, b))
        lines.append(f'  {left}["{a}"] -->|{count}| {right}["{b}"]')
    hubs = Counter({p: sum(not is_test(u) for u in users) for p, users in graph.used_by.items()})
    lines += ["```", "", "Most depended-on files (a change here reaches furthest):", ""]
    return "\n".join(lines + [f"- `{p}`: {n} files" for p, n in hubs.most_common(15)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("impact")
    p.add_argument("files", nargs="*")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--depth", type=int, default=3, help="how far to look for a file's closest tests (default 3)")
    p.add_argument("--json", action="store_true")
    p = commands.add_parser("why")
    p.add_argument("file")
    p.add_argument("test")
    p = commands.add_parser("prs")
    p.add_argument("--base", default="origin/main")
    p.add_argument("--limit", type=int, default=100)
    p = commands.add_parser("overview")
    p.add_argument("--edges", type=int, default=40)
    args = parser.parse_args(argv)

    if args.command == "prs":
        prs = pull_requests(args.limit)
        if prs:
            git("fetch", "-q", "origin", *(f"+pull/{p['number']}/head:refs/pr/{p['number']}" for p in prs))
        for p in prs:
            ref = f"refs/pr/{p['number']}"
            p["files"] = set(git("diff", "--name-only", f"{args.base}...{ref}").splitlines())
            p["conflicts"] = conflicts(args.base, ref)
            holders = {int(name.rsplit("/", 1)[1]) for name in git(
                "for-each-ref", "--contains", ref, "--format=%(refname)", "refs/pr/").splitlines()}
            p["inside"] = sorted(holders & {q["number"] for q in prs} - {p["number"]})
        overlaps, order = plan(prs)
        by_number = {p["number"]: p for p in prs}
        for number in order:
            p = by_number[number]
            closes = "".join(f" closes #{n}" for n in p["closes"])
            print(f"#{number} @{p['author']} {p['title'][:80]}{' [draft]' if p['draft'] else ''}{closes}")
            for name in p["conflicts"]:
                print(f"    conflict: {name}{' (regenerate)' if MECHANICAL.search(name) else ''}")
            for other, shared in sorted(overlaps[number].items()):
                more = f" +{len(shared) - 3}" if len(shared) > 3 else ""
                print(f"    overlaps #{other}: {', '.join(shared[:3])}{more}")
        for p in prs:
            if p["inside"]:
                print(f"#{p['number']} is already contained in #{p['inside'][0]}")
        return 0

    files, gone = tracked(), frozenset()
    if args.command == "impact":
        # A deleted file still has users; its own (missing) source links nothing.
        args.files = args.files or changed(args.base)
        base = git("ls-tree", "-r", "--name-only", git("merge-base", args.base, "HEAD").strip())
        gone = frozenset(set(args.files) & set(base.splitlines()) - set(files))
        files += sorted(gone)
    graph = Graph(files)
    if args.command == "overview":
        print(overview(graph, args.edges))
    elif args.command == "why":
        chain = graph.path(args.file, args.test)
        print("\n  used by ".join(chain) if chain else "No connection found.")
        return 0 if chain else 1
    else:
        unknown = [f for f in args.files if f not in graph.files]
        if unknown:
            parser.error(f"not in the repository: {', '.join(unknown)}")
        result = impact(graph, args.files, args.depth, gone)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            for name in ("pytest", "vitest", "smoke"):
                if result[name]:
                    print(f"# {name}: {len(result[name])} files, closest first")
                    print("\n".join(result[name]))
            if result["untested"]:
                print("# no test found within reach\n" + "\n".join(result["untested"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
