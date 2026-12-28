"""Write ``backend/config/model_files.json``: which models ModelScope can stand in for.

    uv run python scripts/export_model_files.py [repo_id ...]

For every model this app pins on Hugging Face, compare the files of the pinned
revision with ModelScope's copy. A model is listed only when each file a model
load needs is there, byte for byte. Where the catalogue takes only some files of a
repository and others differ, those files are compared and listed as ``only``. Small files are downloaded from ModelScope
and hashed; for large ones ModelScope's own SHA-256 must equal the one Hugging
Face lists, and the app hashes them again after every download. Rerun after
changing a pinned revision. Needs the internet; gated repositories are skipped.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services.modelscope_source import FILES_PATH, file_url, is_optional, repo_name, trivial  # noqa: E402

_SMALL = 40 * 1024 * 1024


def _get(url: str) -> bytes:
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=60) as response:  # nosec B310 -- https constants
                return response.read()
        except urllib.error.HTTPError:
            raise
        except OSError:
            if attempt == 2:
                raise
    raise AssertionError


def _hub_files(repo: str, revision: str) -> list[dict]:
    quoted = f"https://huggingface.co/api/models/{repo}/tree/{revision}?recursive=true&limit=1000"
    return [f for f in json.loads(_get(quoted)) if f["type"] == "file"]


def _catalogue_patterns() -> dict[str, list[str]]:
    """The files the catalogue takes, for repositories it never takes whole."""
    import yaml

    found: dict[str, list] = {}
    for model in yaml.safe_load((ROOT / "backend/config/models.yaml").read_text("utf-8"))["models"]:
        found.setdefault(model["repo_id"], []).append(model.get("allow_patterns"))
    return {repo: sorted({p for some in lists for p in some})
            for repo, lists in found.items() if all(lists)}


def compare(repo: str, revision: str, only: "list[str] | None" = None) -> "dict | str":
    """The entry to write, or why there is none."""
    try:
        if json.loads(_get(f"https://huggingface.co/api/models/{repo}")).get("gated"):
            return "needs accepted terms on Hugging Face"
        hub = _hub_files(repo, revision)
        listing = json.loads(_get(
            f"https://modelscope.cn/api/v1/models/{repo_name(repo)}/repo/files?Recursive=true&Revision=master"))
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code} from {urllib.parse.urlsplit(exc.url).hostname}"
    if only:
        hub = [f for f in hub if any(fnmatch.fnmatch(f["path"], p) for p in only)]
        if not all(any(fnmatch.fnmatch(f["path"], p) for f in hub) for p in only):
            return "a file the catalogue asks for is not in this revision"
    elif len(hub) >= 1000:
        return "too many files"
    copies = {f["Path"]: f for f in listing["Data"]["Files"] if f.get("Type") != "tree"}
    files = {}
    for item in hub:
        path, size, lfs = item["path"], item["size"], item.get("lfs")
        copy, problem = copies.get(path), None
        sha256 = lfs["oid"] if lfs else None
        if size <= 3 and not lfs:
            sha256 = hashlib.sha256(_get(f"https://huggingface.co/{repo}/resolve/{revision}/{path}")).hexdigest()
            if trivial(sha256) is not None:  # the app writes it itself
                files[path] = [size, item["oid"], sha256]
                continue
        if copy is None or copy["Size"] != size:
            problem = "is missing" if copy is None else "has another size"
        elif size > _SMALL:
            if not lfs or copy.get("Sha256") != sha256:
                problem = "differs"
        else:
            body = _get(file_url(repo, path))
            digest = hashlib.sha256(body).hexdigest()
            blob = hashlib.sha1(b"blob %d\0" % len(body) + body, usedforsecurity=False).hexdigest()
            if (digest != sha256) if lfs else (blob != item["oid"]):
                problem = "differs"
            sha256 = digest
        if problem:
            if is_optional(path):
                continue
            return f"{path} {problem}"
        files[path] = [size, lfs["oid"] if lfs else item["oid"], sha256]
    return {"revision": revision, **({"only": only} if only else {}), "files": dict(sorted(files.items()))}


def main() -> int:
    from services.hf_revisions import CURATED_REVISIONS
    from services.sidecar_install import _SFX_CUDA_SPEC, _SFX_MLX_SPEC, SPECS
    from services.watermark import AUDIOSEAL_REPO, AUDIOSEAL_REVISION
    from engines.supertonic3.constants import MODEL_REPO_ID, PINNED_REVISION_SHA

    pins = dict(CURATED_REVISIONS)
    pins[AUDIOSEAL_REPO] = AUDIOSEAL_REVISION
    pins[MODEL_REPO_ID] = PINNED_REVISION_SHA
    for spec in (*SPECS.values(), _SFX_CUDA_SPEC, _SFX_MLX_SPEC):
        if spec.weights_repo_id and spec.weights_revision:
            pins[spec.weights_repo_id] = spec.weights_revision
    only = sys.argv[1:]
    listed = json.loads(FILES_PATH.read_text("utf-8")) if only and FILES_PATH.exists() else {}
    wanted = only or sorted(pins)
    patterns = _catalogue_patterns()

    def best(repo: str) -> "dict | str":
        whole = compare(repo, pins[repo])
        if isinstance(whole, str) and repo in patterns:
            # Each pattern on its own: one changed file must not cost the others.
            found = [(p, compare(repo, pins[repo], [p])) for p in patterns[repo]]
            good = [(p, some) for p, some in found if not isinstance(some, str)]
            if good:
                files = {path: facts for _, some in good for path, facts in some["files"].items()}
                return {"revision": pins[repo], "only": [p for p, _ in good], "files": dict(sorted(files.items()))}
        return whole

    with ThreadPoolExecutor(8) as pool:
        for repo, result in zip(wanted, pool.map(best, wanted)):
            listed.pop(repo, None)
            if isinstance(result, str):
                print(f"-  {repo}: {result}")
            else:
                listed[repo] = result
                print(f"ok {repo}: {len(result['files'])} files")
    FILES_PATH.write_text(
        json.dumps(dict(sorted(listed.items())), indent=1, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"{len(listed)} of {len(pins)} models")
    return 0


if __name__ == "__main__":
    sys.exit(main())
