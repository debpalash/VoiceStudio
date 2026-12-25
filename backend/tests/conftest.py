"""Shared setup for backend/tests — import path + hermetic data dir.

Historically every module in this directory stubbed
``sys.modules["core.config"]`` with a bare 3-4 attribute ``ModuleType``
pointing at its own ``mkdtemp``. That stub leaked **process-wide at
collection time**: pytest imports test modules while collecting, so in any
mixed invocation (``pytest tests/... backend/tests/...``) every *later* lazy
import of ``core.config`` resolved the stub instead of the real module —
``tests/test_router_smoke.py``'s ``from main import app`` died with
ImportError (missing config attrs), and
``monkeypatch.setattr("core.config.X", ...)`` died with AttributeError
(``core`` never gets a ``config`` attribute when the name is satisfied
straight from ``sys.modules``). That was the root cause of the
order-pollution combos around test_longform_e2e (8 AttributeErrors) and
test_router_smoke (24 fixture ImportErrors).

The real ``core.config`` derives every path from ``OMNIVOICE_DATA_DIR`` at
import time, so pointing that env var at a throwaway dir *before* any test
module imports it gives the same hermeticity (issue #878: never touch the
developer's real app state) with zero ``sys.modules`` surgery. This mirrors
``tests/conftest.py``; in a mixed run whichever conftest loads first wins
(``setdefault`` semantics) and both point at a throwaway tmpdir.

Do NOT reintroduce module-level ``sys.modules`` stubs in this directory —
import the real module and rely on this conftest instead.
"""
import atexit
import importlib.abc
import logging
import os
import shutil
import sys
import tempfile

# Before any test loads ONNX Runtime, which otherwise reports usage to Microsoft.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

# Backend runs with `--app-dir backend`, so tests must do the same.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

# pytest-xdist workers inherit the controller's environment, so a dir this suite
# made is made again per process: one shared omnivoice.db makes the workers race
# each other's migrations. An explicitly exported dir is still honoured. The PID
# marker stops tests/conftest.py and this file from each making their own.
_AUTO_DATA_DIR = "_OMNIVOICE_TEST_AUTO_DATA_DIR"
_AUTO_DATA_PID = "_OMNIVOICE_TEST_AUTO_DATA_PID"
_data_dir = os.environ.get("OMNIVOICE_DATA_DIR")
_inherited_auto_dir = (
    _data_dir
    if os.environ.get("PYTEST_XDIST_WORKER")
    and _data_dir == os.environ.get(_AUTO_DATA_DIR)
    and os.environ.get(_AUTO_DATA_PID) != str(os.getpid())
    else None
)
if _inherited_auto_dir:
    if os.environ.get("OMNIVOICE_ENV_FILE", "").startswith(_inherited_auto_dir):
        del os.environ["OMNIVOICE_ENV_FILE"]
if not _data_dir or _inherited_auto_dir:
    os.environ["OMNIVOICE_DATA_DIR"] = tempfile.mkdtemp(prefix="omnivoice-test-data-")
    os.environ[_AUTO_DATA_DIR] = os.environ["OMNIVOICE_DATA_DIR"]
    os.environ[_AUTO_DATA_PID] = str(os.getpid())
    # Made here, so removed here: each run used to leave its folder behind.
    # The log file closes first: Windows cannot delete one that is still open.
    atexit.register(shutil.rmtree, os.environ["OMNIVOICE_DATA_DIR"], ignore_errors=True)
    atexit.register(logging.shutdown)  # runs before the line above
if not os.environ.get("OMNIVOICE_ENV_FILE"):
    os.environ["OMNIVOICE_ENV_FILE"] = os.path.join(
        os.environ["OMNIVOICE_DATA_DIR"], "user-env"
    )
# Never the real Hugging Face model cache; see tests/conftest.py.
# main.py copies this over HF_HUB_CACHE. Empty rather than unset, so a project .env cannot fill it.
os.environ["OMNIVOICE_CACHE_DIR"] = ""
os.environ["HF_HUB_CACHE"] = os.path.join(os.environ["OMNIVOICE_DATA_DIR"], "hf-hub")
# TestClient's "http://testserver" host must pass the DNS-rebinding guard
# (core.browser_guard); mirrors tests/conftest.py.
os.environ.setdefault("OMNIVOICE_ALLOWED_HOSTS", "testserver")
# TTS checkpoint sentinel — mirrors tests/conftest.py (both assign the same
# value, so load order doesn't matter). Unconditional on purpose (#1175
# review): an ambient OMNIVOICE_MODEL from the dev's shell (set for running
# the real app) must not leak in — a `setdefault` preserved it, letting
# app-startup tests resolve a real checkpoint and `preload_model()` kick off
# a multi-GB background download on a networked machine. Tests that need a
# different value monkeypatch it explicitly.
os.environ["OMNIVOICE_MODEL"] = "test"

# These two mirror tests/conftest.py (issue #1175 follow-up): a backend test that
# boots the app lifespan can leave the deferred preload task pending, and 35s
# later it loads real models under whichever test is running; and the physical-GPU
# inventory reads the developer's registry/sysfs, so a routing test would resolve
# differently on their machine than on a runner. Unconditional, like the root
# suite: a stray shell export must not re-enable either.
os.environ["OMNIVOICE_PRELOAD_WATERMARK"] = "0"
os.environ["OMNIVOICE_DISABLE_GPU_INVENTORY"] = "1"


import functools

import pytest


@functools.lru_cache(maxsize=1)
def supports_symlinks() -> bool:
    """True when this process may create symlinks. On Windows,
    ``os.symlink`` raises OSError without Developer Mode or admin rights, so
    symlink-dependent assertions must be skipped there rather than fail."""
    probe_dir = tempfile.mkdtemp(prefix="omnivoice-symlink-probe-")
    try:
        target = os.path.join(probe_dir, "target")
        with open(target, "w", encoding="utf-8"):
            pass
        try:
            os.symlink(target, os.path.join(probe_dir, "link"))
        except (OSError, NotImplementedError):
            return False
        return True
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)


# What a test saves must not reach the next one; mirrors tests/conftest.py. A
# dictation model left selected here sent later dictation tests to the real
# recognizer, which downloaded 640 MB on a computer that did not have it.
_SETTINGS_FILES = (
    os.path.join(os.environ["OMNIVOICE_DATA_DIR"], "prefs.json"),
    os.environ["OMNIVOICE_ENV_FILE"],
)


def _read_settings() -> dict:
    found = {}
    for path in _SETTINGS_FILES:
        try:
            with open(path, "rb") as handle:
                found[path] = handle.read()
        except FileNotFoundError:
            found[path] = None
    return found


@pytest.fixture(autouse=True)
def _saved_settings_stay_in_their_test():
    before = _read_settings()
    yield
    for path, now in _read_settings().items():
        if now == before[path]:
            continue
        if before[path] is None:
            os.remove(path)
        else:
            with open(path, "wb") as handle:
                handle.write(before[path])


_LICENCE_STUB: dict = {"active": False, "stubbed": []}


class _LicenceDefaultFinder(importlib.abc.MetaPathFinder):
    """Stub ``ensure_accepted`` on every copy of services.model_acceptance.

    Tests here re-import backend modules mid-test (``_reimported_backend_modules``),
    so the copy the app uses can be created after the fixture below ran. Mirrors
    tests/conftest.py, where the enforcement tests live.
    """

    def find_spec(self, name, path=None, target=None):
        if name != "services.model_acceptance":
            return None
        # Ask the finders after this one, not PathFinder directly: the other test
        # folder's conftest has the same finder, and skipping it switched it off.
        later = sys.meta_path[sys.meta_path.index(self) + 1:]
        spec = next((s for f in later if (s := f.find_spec(name, path, target))), None)
        if spec is None or spec.loader is None:
            return spec
        loader, run = spec.loader, spec.loader.exec_module

        def exec_module(module):
            run(module)
            if _LICENCE_STUB["active"]:
                _stub_licence_module(module)

        loader.exec_module = exec_module
        return spec


def _stub_licence_module(module) -> None:
    _LICENCE_STUB["stubbed"].append((module, module.ensure_accepted))
    module.ensure_accepted = lambda repo_ids: None


sys.meta_path.insert(0, _LicenceDefaultFinder())


@pytest.fixture(autouse=True)
def _model_licences_accepted_by_default():
    """Gated model licences read as accepted; mirrors tests/conftest.py, where
    the enforcement tests live and opt back in with ``model_licence_gate``."""
    _LICENCE_STUB["active"] = True
    from services import model_acceptance as _ma

    if all(m is not _ma for m, _ in _LICENCE_STUB["stubbed"]):
        _stub_licence_module(_ma)
    try:
        yield
    finally:
        _LICENCE_STUB["active"] = False
        for module, original in reversed(_LICENCE_STUB["stubbed"]):
            module.ensure_accepted = original
        _LICENCE_STUB["stubbed"].clear()


@pytest.fixture(scope="session")
def symlinks_supported() -> bool:
    """Bool fixture over :func:`supports_symlinks` for guarding the
    symlink-only assertions of a test while its other assertions still run."""
    return supports_symlinks()


@pytest.fixture
def asr_model_installed(monkeypatch, request):
    """Neutralize the no-ASR-installed preflight (asr_model_missing_error →
    None) for tests that exercise ASR-consumer *mechanics* (batch/dub/
    dictation) and assume ASR weights are present — the hermetic test env has
    no HF model cache, so the consumers would otherwise answer the typed
    ``asr_model_missing`` 409 before the code under test even runs. The
    preflight has its own suite (tests/test_asr_model_missing.py). Opt in per
    module with ``pytestmark = pytest.mark.usefixtures("asr_model_installed")``.

    Patches BOTH the freshly imported module and any module-typed alias the
    test module itself holds (``import services.asr_backend as ab``): in a
    full-suite run an earlier test can purge ``services.*`` from sys.modules,
    leaving the alias pointing at a STALE pre-purge module object whose
    globals a single sys.modules-based setattr would miss.
    (Mirror of the fixture in tests/conftest.py — conftests don't cross the
    tests/ ↔ backend/tests/ directory boundary.)"""
    import types

    from services import asr_backend

    targets = {id(asr_backend): asr_backend}
    test_module = getattr(request, "module", None)
    if test_module is not None:
        for val in vars(test_module).values():
            if (isinstance(val, types.ModuleType)
                    and getattr(val, "__name__", "") == "services.asr_backend"):
                targets[id(val)] = val
    for mod in targets.values():
        monkeypatch.setattr(mod, "asr_model_missing_error", lambda **_kw: None)


@pytest.fixture(autouse=True)
def _clear_asr_installed_memo(request):
    """The ASR preflight memoizes installed-POSITIVE repos process-wide
    (services.asr_backend._INSTALLED_REPO_MEMO). Tests stub ``is_cached`` both
    ways, so a memoized positive must never leak between tests. Clears the
    canonical module AND any module-typed alias the test module holds — the
    same stale-alias class ``asr_model_installed`` above handles. Touches the
    memo only when the module is already imported. (Mirror of the guard in
    tests/conftest.py.)"""
    def _clear_all():
        import types
        mod = sys.modules.get("services.asr_backend")
        targets = {} if mod is None else {id(mod): mod}
        test_module = getattr(request, "module", None)
        if test_module is not None:
            for val in vars(test_module).values():
                if (isinstance(val, types.ModuleType)
                        and getattr(val, "__name__", "") == "services.asr_backend"):
                    targets[id(val)] = val
        for m in targets.values():
            getattr(m, "_INSTALLED_REPO_MEMO", set()).clear()

    _clear_all()
    yield
    _clear_all()


# The shutdown-state reset (#1269) lives in the repository-root conftest.py so
# that tests/ gets it as well: CI runs that whole directory in one process.


@pytest.fixture(autouse=True)
def _no_leaked_tts_placement():
    """Fail a test that leaves a reference-ASR hold, exclusive placement or a
    TTS load/unload registered. Any of those makes every later TTS load in the
    session wait for a release that never comes (a leaked hold once stalled
    the Windows suite until its timeout). Resets the state so the next test
    starts clean. Runs after monkeypatch's undo, so it sees only real leaks.
    Touches model_manager only when a test already imported it."""
    yield
    mm = sys.modules.get("services.model_manager")
    if mm is None or not hasattr(mm, "_placement_cond"):
        return
    names = ("_unified_asr_holds", "_tts_loads_in_flight", "_tts_unloads_in_flight")
    with mm._placement_cond:
        leaked = {n: getattr(mm, n) for n in names if getattr(mm, n, 0)}
        if getattr(mm, "_placement_exclusive", False):
            leaked["_placement_exclusive"] = True
        for n in names:
            if hasattr(mm, n):
                setattr(mm, n, 0)
        if hasattr(mm, "_placement_exclusive"):
            mm._placement_exclusive = False
        mm._placement_cond.notify_all()
    assert not leaked, f"test left TTS placement state behind: {leaked}"
