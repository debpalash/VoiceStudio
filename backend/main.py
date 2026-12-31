import importlib
import os
import sys

# Ensure `backend/` is on sys.path so bare imports like `from core.config`
# work regardless of how uvicorn is invoked:
#   - `uvicorn main:app`           (cwd = backend/)
#   - `uvicorn backend.main:app`   (cwd = /app, Docker)
_backend_dir = os.path.dirname(os.path.abspath(__file__))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

from core.crash_diagnostics import enable_fault_handler, install_exit_forensics  # noqa: E402
from core.app_config import PRODUCT_NAME  # noqa: E402
# Arm native-crash tracebacks before model or GPU libraries can be imported.
enable_fault_handler()
install_exit_forensics()
# PyInstaller re-executes this entry module when the frozen backend binary is
# launched. Nested operation supervisors therefore dispatch here, before math,
# logging, FastAPI, torch, or any application initialization. Source launches
# use this same entry contract so frozen/source behavior cannot drift.
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--supervise":
    from core.contained_subprocess import supervisor_main

    raise SystemExit(supervisor_main(sys.argv[1:]))

# Rust clears CLOEXEC only for the backend exec. Re-arm PEP 446 immediately:
# nested supervisors receive this descriptor solely through explicit pass_fds,
# so a third-party close_fds=False child cannot hold the desktop drain barrier.
from core.contained_subprocess import secure_backend_drain_fd  # noqa: E402

secure_backend_drain_fd()

# The shell reads our stdout/stderr through pipes; a reader that falls behind
# would otherwise block uvicorn's access-log write on the event loop and freeze
# /health (#2970 class). Producers get a bounded buffer instead.
from core.nonblocking_stdio import install as _install_nonblocking_stdio  # noqa: E402

_install_nonblocking_stdio()

import math  # noqa: E402

# Windows: run every child process (ffmpeg, engine sidecars, yt-dlp, demucs, …)
# WITHOUT popping a console window. The backend itself is spawned console-less by
# the Tauri shell, so on Windows each console subprocess it launches would
# otherwise get a brand-new cmd window flashed on screen. Patch subprocess.Popen
# once, before anything spawns, so our 70+ call sites AND third-party libraries
# (imageio-ffmpeg, yt-dlp) are all covered. No-op off Windows. (#1178)
from core.win_subprocess import install as _install_no_window  # noqa: E402

_install_no_window()

# Windows (#2276): one client resetting its connection mid-accept (WinError 64
# etc., typical of AV/VPN loopback inspection) makes asyncio's ProactorEventLoop
# close the LISTENING socket, so the backend lives on but never answers again.
# Re-arm accept on transient errors instead. Class-level patch, so it covers
# every launch path (`python main.py`, the Electron `uvicorn main:app` CLI
# which imports this module before binding) and every server on the loop.
# No-op off Windows. See core/win_accept_guard.py.
from core.win_accept_guard import install as _install_accept_guard  # noqa: E402

_install_accept_guard()

# Windows: Argos translation and other in-app users of SentencePiece could not
# open their vocabulary from a folder with a non-English letter in its path.
if sys.platform == "win32":
    from engines._sentencepiece_paths import install as _install_sentencepiece_paths  # noqa: E402

    _install_sentencepiece_paths()

# #564: also make the project's OWN `omnivoice` package importable from source
# when the venv's editable install is missing/broken (interrupted/offline
# `uv sync`, antivirus-quarantined `_editable_impl_omnivoice.pth`, …). Without
# this the backend boots fine and only fails at the first model call with
# `No module named 'omnivoice'`. The bootstrap now gates on omnivoice being
# importable too (re-syncing to re-lay the editable install); this is the
# runtime safety net. See core/omnivoice_path.py for the full rationale.
from core.omnivoice_path import ensure_omnivoice_importable
ensure_omnivoice_importable(_backend_dir)

# Windows builds have no Triton, so torch compilation would fail only when
# inference begins. Set the opt-outs before model_manager can import torch,
# while preserving any values the user already supplied.
if sys.platform == "win32":
    for _compile_opt_out in (
        "TORCH_COMPILE_DISABLE",
        "TORCHDYNAMO_DISABLE",
        "TORCHINDUCTOR_DISABLE",
    ):
        os.environ.setdefault(_compile_opt_out, "1")

# The Intel Fortran runtime bundled with MKL (under numpy/scipy) installs a
# console CTRL handler that aborts the whole process with `forrtl: error
# (200): program aborting due to window-CLOSE event` when a Windows console
# CLOSE/LOGOFF/SHUTDOWN event reaches it — seen in the wild as backend crashes
# with exit code 2 / 0xC000013A mid-session (#1153 class). The RTL reads this
# at DLL init, so it must be set before torch/numpy import MKL; setdefault so
# an explicit user value wins. A no-op everywhere the Fortran RTL isn't
# handling console events (macOS/Linux), hence unconditional (and testable).
os.environ.setdefault("FOR_DISABLE_CONSOLE_CTRL_HANDLER", "1")

# The backend's stdout/stderr are pipes owned by the desktop shell that
# spawned it. If that shell exits while the backend survives (crash,
# relaunch, orphan), the pipes close — and the next write raises
# BrokenPipeError. transformers' tqdm weight-loading bar writes constantly,
# so an orphaned backend couldn't load the model at all (caught in the wild
# by the in-app diagnostic report). Wrap stdio so EPIPE is swallowed
# process-wide: logs are best-effort for a server, model loading is not.
# (utils.hf_progress.SafeFileWrapper — same wrapper the patched hub tqdm
# already uses for its own fp.)
from utils.hf_progress import SafeFileWrapper as _SafeStdio  # noqa: E402
from core.parent_liveness import arm_desktop_parent_watchdog  # noqa: E402

# Force UTF-8 stdio before wrapping (#1155): on Windows the spawned backend's
# stdout defaults to cp1252, and any library that prints user text (kittentts
# prints the full synth text on every generate) raised UnicodeEncodeError on
# Vietnamese/CJK/…, killing the request with a bogus 400. backslashreplace
# keeps even a non-UTF-8-able sink from ever raising.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:  # noqa: BLE001 — pythonw/frozen builds may lack reconfigure
        pass

# The desktop keeps the backend's stdin pipe open for its own lifetime. EOF is
# therefore a stable ownership signal that survives PID reuse and lets a child
# terminate even when the shell crashes before its normal process-tree teardown.
arm_desktop_parent_watchdog()

if not getattr(sys.stdout, "_is_safe_wrapper", False):
    sys.stdout = _SafeStdio(sys.stdout)
if not getattr(sys.stderr, "_is_safe_wrapper", False):
    sys.stderr = _SafeStdio(sys.stderr)

try:
    import dotenv

    _discovered_env = dotenv.find_dotenv()
    # Also load .env from the project root (parent of backend/)
    _project_env = os.path.join(os.path.dirname(_backend_dir), ".env")
    from core.env_startup import load_startup_env as _load_startup_env
    # Load the durable per-user config (the in-app Settings source of truth) so
    # env vars set once survive Tauri/Finder launches that don't inherit a shell
    # environment. This OVERRIDES launcher-injected defaults: the desktop app
    # injects a stale OMNIVOICE_CACHE_DIR from its own config before startup, so
    # without override a models dir changed in Settings was ignored forever (#480).
    _load_startup_env(_discovered_env, _project_env)
except ImportError:
    pass

# transformers' 4-thread weight loader faults with 0xC0000005 in
# torch/storage.py on some Windows hosts (#3767, #3772, #4024). Serial loading
# is a host stability default on Windows only (load speed, not a feature
# difference). Applied after .env and saved settings load so a user value such
# as "0" wins; the desktop shell deliberately does not preset it. Must precede
# any transformers import.
if sys.platform == "win32":
    os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")

# ── Hub kernels off (#4686) ─────────────────────────────────────────────────
# Transformers (which now depends on the `kernels` package) swaps layers
# such as GELU for kernels downloaded from the Hub at load time, built for the
# load device only (the activation kernel is CUDA-only). The shared TTS model
# legitimately moves to CPU (offload after generation, a failed restore under
# low VRAM, the ASR offload) and every generate on CPU then failed with
# NotImplementedError until a restart. Eager layers run on every device, and
# this also stops the load from fetching and running kernel binaries from the
# Hub. Applied after .env and saved settings load so a user value such as
# "1" wins (gated below); must precede any Transformers import.
os.environ.setdefault("USE_HUB_KERNELS", "0")

# huggingface_hub 2 can store Xet files in one cross-repo `blobs/` directory.
# Cache delete, repair, rollback and disk-usage code reads the per-repo layout,
# so keep it for users who turn Xet back on. The Hub reads this at import, which
# the kernel gate below can trigger.
os.environ.setdefault("HF_HUB_DISABLE_SHARED_BLOBS", "1")

# The other half of that crash class is the read itself: transformers
# memory-maps CPU checkpoint reads, and the first read through that mapping can
# fault on Windows (#4142). Serve them with safetensors' pread backend instead.
# After .env so OMNIVOICE_SAFETENSORS_PREAD=0 is honoured; before transformers
# binds safe_open. No-op off Windows.
from omnivoice.utils.safetensors_windows import install as _install_safetensors_pread  # noqa: E402

_install_safetensors_pread()

# Only with the USE_HUB_KERNELS=1 opt-in: stop Transformers binding Hub kernels
# to every model it loads; services.hub_kernels binds the TTS model (#4849).
from services.hub_kernels import install_gate as _gate_hub_kernels  # noqa: E402

_gate_hub_kernels()

# Model loads use huggingface_hub's default endpoint, fixed from HF_ENDPOINT at
# import. With nothing chosen explicitly, make the remembered automatic pick
# (e.g. the mirror where huggingface.co is blocked, #4503) that default too.
from services.endpoint_race import apply_process_default as _apply_auto_hf_endpoint  # noqa: E402

_apply_auto_hf_endpoint()

# A mirror in HF_ENDPOINT must never receive the Hugging Face token, here or in
# engine processes that inherit this environment.
from services.hf_auth import apply_process_token_policy as _apply_hf_token_policy  # noqa: E402
from services.mlx_batch_broker import BrokerQueueFull  # noqa: E402

_apply_hf_token_policy()

# Importing it removes Electron's account-bridge capability from os.environ, so
# engine and tool subprocesses never inherit it.
importlib.import_module("services.cloud_account")

# ── cuDNN 8 library preload ─────────────────────────────────────────────
# Moved into _phase_a_build (`native_preload` step, early-bind refactor): the
# native dlopen/LoadLibrary belongs to the deferred heavy phase, and its one
# hard invariant — run before any ctranslate2/torch import — is preserved
# there (native_preload strictly precedes ml_imports).

# Route HF/Torch caches to a single external directory when requested.
_cache_dir = os.environ.get("OMNIVOICE_CACHE_DIR")
if _cache_dir:
    os.makedirs(_cache_dir, exist_ok=True)
    os.environ["HF_HOME"] = _cache_dir
    os.environ["HF_HUB_CACHE"] = _cache_dir
    os.environ["TORCH_HOME"] = _cache_dir

# ── Windows symlink fix ─────────────────────────────────────────────────────
# HuggingFace Hub creates NTFS symlinks in its cache to deduplicate blobs
# across model revisions.  On Windows, symlink creation requires either
# Developer Mode enabled or an elevated (Administrator) shell.  Without
# either, `snapshot_download` / `hf_hub_download` raises:
#   OSError: [WinError 1314] A required privilege is not held by the client
# Setting HF_HUB_DISABLE_SYMLINKS_WARNING silences the console spam, and the
# newer HF_HUB_DISABLE_SYMLINKS (huggingface_hub ≥ 0.21) forces file copies
# instead — slightly more disk but always works on first install.
if sys.platform == "win32":
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")

# ── HF Xet → legacy LFS fallback ────────────────────────────────────────────
# huggingface_hub ≥ 1.5 routes large file downloads through the Xet content-
# addressed protocol (hf_xet runtime), which has its own internal progress
# reporting that bypasses our `tqdm` monkey-patch in `utils.hf_progress`.
# As a result the SetupWizard install rows show no byte progress while the
# download is actually running. Force the legacy LFS path until we add a
# proper hf_xet progress hook — this still streams via the standard tqdm
# wrapper that our patch intercepts. Override-able by the user.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

# ── HF network timeouts ─────────────────────────────────────────────────────
# Bound HF network ops so a stalled metadata HEAD or a dead download socket
# RAISES (and surfaces as an error) instead of hanging the model-load worker
# forever — the root cause of the "demo voice spins forever, no error" report
# (most often hit on Windows behind a proxy / firewall / antivirus that wedges
# the multi-GB legacy-LFS transfer). HF_HUB_DOWNLOAD_TIMEOUT is a *per-read*
# timeout: it resets on every received chunk, so a slow-but-progressing
# download is never punished — only a genuinely dead socket trips it. Both are
# user-overridable for unusually slow links. Set before huggingface_hub is
# imported so its constants pick them up.
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "15")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

# ── OS trust store for TLS (#976) ───────────────────────────────────────────
# Users behind a corporate/antivirus proxy that TLS-inspects HTTPS traffic get
# a raw "[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] ssl/tls alert handshake failure"
# on every model install — the TCP connection succeeds (a different failure
# mode from #984's TCP-level blocked-host case), but the proxy re-signs the
# certificate with its own root CA, which the OS trusts (Windows CryptoAPI/
# SChannel) and Python's bundled `certifi` CA list does not. `inject_into_ssl`
# patches `ssl.SSLContext` process-wide to verify against the OS trust store
# instead, which is the actual fix (not just a nicer error message). Must run
# here — at MODULE level, before huggingface_hub/requests/httpx do any network
# I/O — not inside lifespan(), which runs too late. Not platform-gated: it's a
# correctness improvement everywhere. Best-effort: never block startup.
try:
    import truststore

    truststore.inject_into_ssl()
except Exception:
    pass

# Prevent torchaudio from lazy-importing torchcodec (broken on some installs).
# Proper fix = exclude torchcodec in pyproject.toml; this is a belt-and-braces guard.
os.environ.setdefault("TORCHAUDIO_USE_TORCHCODEC", "0")
sys.modules.setdefault("torchcodec", None)

import warnings
import logging
from logging.handlers import RotatingFileHandler
from utils.fsops import safe_replace

# The heavy tail that used to run here at module scope — prefs.json env
# restore, the legacy-translate migration (#963), the yt-dlp overlay, the
# cuDNN 8 preload, `import torchaudio` (10-20s cold, drags torch), the
# 30-router import fan-out — now lives in `_phase_a_build` /
# `_phase_a_finalize` below, so uvicorn can bind the socket and answer
# `/health` + `/startup/progress` within ~1s of spawn instead of after all
# of it. Under pytest (or OMNIVOICE_EAGER_INIT=1) it still runs at import,
# at the bottom of this module — same order, same side effects, so the
# ~100 lifespan-less TestClient call sites see today's fully-built app.

class _LockTolerantRotatingFileHandler(RotatingFileHandler):
    """Keep file logging alive when Windows temporarily locks a log file."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
            return
        except PermissionError:
            pass

        rollover_logger = logging.getLogger("omnivoice.api")
        for index in range(self.backupCount - 1, 0, -1):
            source = self.rotation_filename(f"{self.baseFilename}.{index}")
            target = self.rotation_filename(f"{self.baseFilename}.{index + 1}")
            if os.path.exists(source):
                try:
                    safe_replace(source, target)
                except Exception as exc:
                    rollover_logger.warning("Could not shift log backup %s: %s", index, exc)

        first_backup = self.rotation_filename(f"{self.baseFilename}.1")
        if os.path.exists(first_backup):
            try:
                os.remove(first_backup)
            except Exception as exc:
                rollover_logger.warning("Could not remove the oldest active log backup: %s", exc)

        try:
            self.rotate(self.baseFilename, first_backup)
        except PermissionError as exc:
            rollover_logger.warning("Log rotation is delayed because the file is locked: %s", exc)

        if self.stream is not None:
            try:
                self.stream.close()
            except Exception:
                pass
            try:
                self.stream = self._open()
            except PermissionError as exc:
                self.stream = None
                rollover_logger.warning("Could not reopen the locked log file: %s", exc)


_LOG_FMT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


class _JsonFormatter(logging.Formatter):
    """Single-line JSON-per-record formatter. Opt in with `OMNIVOICE_JSON_LOGS=1`.

    Keeps every field unquoted-string-safe so downstream log shippers
    (Vector, Fluent Bit, grep) can stream without extra parsing.
    """

    def format(self, record: logging.LogRecord) -> str:
        import json as _json

        payload = {
            "t": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "name": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            # The redaction filter leaves a scrubbed `exc_text`; reuse it so the
            # raw exception message is never formatted again.
            payload["exc"] = record.exc_text or self.formatException(record.exc_info)
        return _json.dumps(payload, ensure_ascii=False)


_json_logs = os.environ.get("OMNIVOICE_JSON_LOGS") == "1"
logging.basicConfig(
    level=os.environ.get("OMNIVOICE_LOG_LEVEL", "INFO"),
    format=_LOG_FMT,
)

# Phase 1 AUTH-05 / threat T-01-02: install the HF-token redactor on the
# root logger BEFORE any handler-attaching code runs. Every handler then
# inherits the filter, so even handler-formatted output (file, stream,
# JSON) strips real HF tokens. Cheap (regex on each record) and
# idempotent — extra calls are no-ops.
from core.logging_filter import (  # noqa: E402
    install_access_log_filter,
    install_asyncio_transport_filter,
    install_redaction_filter,
    install_user_text_filter,
)
# Request URLs reach the crash log and the runtime log, and the query string can
# carry a credential (`?api_key=`, `?pin=`, `?ws_ticket=`). One scrubber owns that
# policy for every text that leaves the process (see `core/scrub.py`).
from core.scrub import scrub_text  # noqa: E402

install_redaction_filter()
install_access_log_filter()
install_asyncio_transport_filter()
install_user_text_filter()

# Anonymous Hub requests can produce noisy advisory messages during startup.
logging.getLogger("huggingface_hub.utils._http").setLevel(logging.ERROR)
# Silence httpx INFO — every HF Hub API call logs a line; the SSE stream
# already surfaces download progress to the UI.
logging.getLogger("httpx").setLevel(logging.WARNING)
# huggingface_hub 2 logs through httpx2 instead.
logging.getLogger("httpx2").setLevel(logging.WARNING)
if _json_logs:
    # Replace every existing handler's formatter with the JSON one.
    for _h in logging.getLogger().handlers:
        _h.setFormatter(_JsonFormatter())

# Rolling file handler so the Settings UI > Logs > Backend tab has something to read.
# Attached to root so uvicorn, fastapi, and every `omnivoice.*` namespace land here.
# Not attached under _disable_file_log to keep CI/headless tests quiet.
if not os.environ.get("OMNIVOICE_DISABLE_FILE_LOG"):
    from core.config import (
        LOG_PATH as _LOG_PATH,
    )  # local import — avoids circular import at module top

    try:
        _file_handler = _LockTolerantRotatingFileHandler(
            _LOG_PATH,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        _file_handler.setLevel(logging.INFO)
        _file_handler.setFormatter(
            _JsonFormatter() if _json_logs else logging.Formatter(_LOG_FMT)
        )
        logging.getLogger().addHandler(_file_handler)
        # Re-install the redactor so the new file handler picks up the
        # filter too (install_redaction_filter is idempotent).
        install_redaction_filter()
    except Exception as _e:  # disk full, permission denied, etc. — don't block startup
        logging.getLogger("omnivoice.api").warning("Runtime log file disabled: %s", _e)

logger = logging.getLogger("omnivoice.api")

import asyncio
import time
import threading
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
# Docs-only dependency: a venv created before scalar-fastapi entered the
# dependency set must still boot the backend (#307) — /docs degrades instead.
try:
    from scalar_fastapi import get_scalar_api_reference
except ImportError:
    get_scalar_api_reference = None
import traceback

_crash_log_lock = threading.Lock()

from core.config import OUTPUTS_DIR, VOICES_DIR, CRASH_LOG_PATH
from core.tasks import task_manager
from core import job_store
from core import startup_progress as _startup_progress
from services import network_share

# Rebound by _phase_a_build's `ml_imports` step (services.model_manager drags
# numpy and lazily torch, so it belongs to the deferred phase). Every use is
# either inside the startup/shutdown paths — which run strictly after Phase A
# — or None-guarded (the global exception handler's isinstance, which already
# has the name-based fallback for the dual-module-identity case).
ModelLoadInterruptedByShutdown = None
model_loads_begin_shutdown = None
idle_worker = None
preload_model = None
model_loads_reset_shutdown = None

from core.auth import (
    CredentialTransport,
    PrincipalKind,
    credential_matches,
    is_local_host,
    is_trusted_host_loopback,
    principal_for,
    remote_api_key,
)
from core.csrf import SAFE_HTTP_METHODS, cookie_csrf_allowed, origin_allowed

# The 30-router fan-out (`from api.routers import (...)`) is the widest —
# and, because dub_core/dub_generate/system import torch at module level,
# one of the slowest — import in the codebase. It now happens in
# _phase_a_build (`api_routes` step) after ml_imports; _phase_a_finalize
# registers the routers on the app.


def _env_flag(name: str, default: bool = False) -> bool:
    missing = object()
    configured = os.environ.get(name, missing)
    if configured is missing:
        return default
    accepted = {word: True for word in ("1", "true", "yes", "on")}
    return accepted.get(configured.strip().casefold(), False)


# Eager mode runs the heavy phases inline at module import — today's exact
# behavior — and exists for the ~100 lifespan-less `TestClient(app)` call
# sites that expect `from main import app` to yield the fully-built app.
# Server runs (desktop, Docker, `uvicorn main:app`, `python main.py`) get the
# deferred path: socket up in ~1s, heavy work behind /startup/progress.
_EAGER = _env_flag("OMNIVOICE_EAGER_INIT", default=("pytest" in sys.modules))


def _env_float(name: str, default: float) -> float:
    """Parse a float env override, rejecting negative and non-finite values.

    Shared by the preload-delay / timeout knobs: NaN would silently never
    fire, a negative would fire during startup I/O, so both fall back to the
    default instead (the bug class CodeRabbit flagged on the watermark knob
    in PR #1577 — latent in the older copies too, closed here for all)."""
    raw = os.environ.get(name, "")
    try:
        value = float(raw) if raw.strip() else default
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


def _capture_preload_delay_s() -> float:
    """Seconds after boot before the dictation (capture ASR) model warms.

    Late enough that it never competes with startup I/O or the TTS preload;
    overridable via OMNIVOICE_CAPTURE_PRELOAD_DELAY (mostly for tests)."""
    return _env_float("OMNIVOICE_CAPTURE_PRELOAD_DELAY", 30.0)

def _watermark_preload_delay_s() -> float:
    """Seconds after boot before the AudioSeal generator warm-up fires.

    Own knob, NOT ``_capture_preload_delay_s`` + offset: a capture-specific
    env override must not retime the watermark warm too, and the two cold
    imports shouldn't fire on the same tick (CodeRabbit, PR #1577). Default
    35s sits ~5s past the capture-ASR warm for the same reason."""
    return _env_float("OMNIVOICE_PRELOAD_WATERMARK_DELAY", 35.0)


def _capture_preload_ram_ok(min_free_bytes: int = 4 * 1024**3) -> bool:
    """RAM guard for the dictation warm-up: skip below 4 GB free so the
    background load never pushes a small machine into swap. If free memory
    can't be measured, warm anyway (the load path has its own error handling)."""
    try:
        import psutil
        return psutil.virtual_memory().available >= min_free_bytes
    except Exception:
        return True


def _mcp_start_timeout_s() -> float:
    """Seconds to wait for the MCP session manager to start before giving up
    and serving without it (#632). Overridable via OMNIVOICE_MCP_START_TIMEOUT_S."""
    return max(_env_float("OMNIVOICE_MCP_START_TIMEOUT_S", 30.0), 0.001)


async def _serve_mcp(session_manager, ready: "asyncio.Event", stop: "asyncio.Event") -> None:
    """Own the MCP session manager's full enter→exit lifecycle in ONE task.

    FastMCP's ``run()`` opens an anyio task group, and anyio requires the cancel
    scope to be exited in the *same task* that entered it. So we must NOT enter
    it via ``wait_for`` (which runs the enter in a throwaway sub-task) or on the
    lifespan task and exit it elsewhere — either raises "Attempted to exit cancel
    scope in a different task". This coroutine enters and exits the context
    itself: it signals ``ready`` once mounted, then idles until ``stop``.
    """
    try:
        async with session_manager.run():
            ready.set()
            await stop.wait()
    except Exception as e:
        logger.warning("MCP session manager stopped: %s", e)
    finally:
        ready.set()  # never leave startup blocked on the readiness wait


async def _start_mcp_session_manager(session_manager, *, timeout: float):
    """Start MCP off the startup critical path; wait up to ``timeout`` for it to
    signal ready. Returns ``(task, stop_event, mounted)``.

    The MCP layer is best-effort and must never wedge backend startup. On some
    platforms (observed: Apple-Silicon M1, #632) ``run()`` can *hang* on its
    anyio task group; the old code awaited the enter before serving, so the hang
    meant "Application startup complete" never fired and the whole backend was
    unreachable with no error. Now the enter lives in its own task and we only
    *optionally* wait on a ready signal — a hang becomes a logged warning + a
    backend that serves normally without MCP.
    """
    stop = asyncio.Event()
    if session_manager is None:
        return None, stop, False
    ready = asyncio.Event()
    task = asyncio.create_task(_serve_mcp(session_manager, ready, stop))
    try:
        await asyncio.wait_for(ready.wait(), timeout=timeout)
        mounted = not task.done()  # ready is also set on failure → not mounted
    except asyncio.TimeoutError:
        logger.warning(
            "MCP session manager did not signal ready within %.0fs (#632); "
            "serving without waiting. Set OMNIVOICE_MCP_START_TIMEOUT_S to adjust.",
            timeout,
        )
        mounted = False
    return task, stop, mounted


async def _cancel_and_await_tasks(*tasks, timeout: float = 3.0) -> None:
    """Cancel each background task and give it a bounded chance to actually
    finish before shutdown proceeds — ``None`` entries are skipped (a task
    that's conditionally created, e.g. ``capture_preload_task``, may not
    exist).

    ``task.cancel()`` alone is not enough for a task awaiting
    ``run_in_executor()``: once the underlying OS thread is inside blocking
    native/import work, cancellation can't stop it, so cancel-and-move-on lets
    shutdown finish while that thread is still running — invisible to
    asyncio, but very much alive when the interpreter starts tearing down
    module state under it (#1000 class). Awaiting with a bound (instead of
    just cancelling) gives an early-stage task a real chance to exit cleanly
    first; a task that's genuinely still deep in blocking work times out here
    same as before, and the caller's own GPU-pool reset handles that case.
    """
    for t in tasks:
        if t is None:
            continue
        t.cancel()
    for t in tasks:
        if t is None:
            continue
        try:
            await asyncio.wait_for(t, timeout=timeout)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:
            # A background task that dies with a real error during teardown
            # must not abort the lifespan shutdown (#1174 class): uvicorn
            # would mark the whole application shutdown failed, skip the rest
            # of this cleanup (sentinel clear included), and the process exits
            # crash-shaped for what was a deliberate SIGTERM. The task's own
            # code already logged its failure.
            logger.warning(
                "Background task %r raised during shutdown (ignored)",
                t.get_name(), exc_info=True,
            )


# ── Deferred heavy startup (early-bind refactor) ──────────────────────────
# Phase A build: heavy imports + env restoration — thread-safe, no app
# mutation, runs in an executor thread (deferred) or inline (eager).
# Phase A finalize: router/mount registration — mutates the app, so it runs
# ON the event loop (deferred) with no awaits inside, making it atomic with
# respect to in-flight requests; the StartupGate keeps work routes out until
# ready while retaining readiness probes and deliberate desktop shutdown.
# Phase B: the old lifespan startup body (DB, background services).

_phase_a_built = False
_phase_a_finalized = False
_router_modules: "list" = []
# Executor-thread lifecycle markers: cancelling the deferred-startup TASK
# cannot stop the THREAD already inside blocking import work, so shutdown
# waits (bounded) on _phase_a_finished when a build actually started —
# otherwise interpreter teardown races the imports (#1000 class).
_phase_a_started = threading.Event()
_phase_a_finished = threading.Event()


def _phase_a_build() -> None:
    """Everything heavy that used to run at module scope, same relative
    order per step. Idempotent. Imports are literal statements so static
    import analysis still sees them.

    `_phase_a_finished` is set on EVERY exit — including the already-built
    early return — so a shutdown that observed `_phase_a_started` can never
    wait on an event nothing will set."""
    _phase_a_started.set()
    try:
        if not _phase_a_built:
            _phase_a_build_inner()
    finally:
        _phase_a_finished.set()


def _phase_a_build_inner() -> None:
    global _phase_a_built, ModelLoadInterruptedByShutdown
    global model_loads_begin_shutdown, idle_worker, preload_model
    global model_loads_reset_shutdown

    _startup_progress.begin_step("env_prefs")
    # Legacy (≤v0.3.7) Translation-LLM rows (env.TRANSLATE_*) must migrate
    # into the LLM provider store BEFORE the prefs→environ restore below —
    # once TRANSLATE_BASE_URL lands in os.environ it hijacks the LLM provider
    # selection for the whole session (#963). Real env vars are untouched.
    try:
        from services.llm_providers import migrate_legacy_translate_prefs
        migrate_legacy_translate_prefs()
    except Exception:
        pass  # never block startup on the migration; it retries next launch
    # Restore persisted env vars from prefs.json (Settings UI writes them
    # there so they survive backend restarts) — before any user code reads
    # os.environ, and never overriding an explicitly-set env var. Also
    # snapshots which keys an external source (shell, `.env`, Docker, …)
    # already provided, so a Settings control can tell the user their saved
    # value is being shadowed instead of silently promising it will apply
    # (core.prefs.is_env_shadowed — #1787 review fix).
    # Preference damage must not prevent the backend from starting.
    try:
        from core.prefs import _load as _load_all_prefs, restore_env
        # Load the encrypted store when the first key is read, after the
        # external-env snapshot and ordinary preferences have been restored.
        def read_secret(key: str) -> str | None:
            from services.settings_store import get_secret
            return get_secret(key)

        def write_secret(key: str, value: str) -> None:
            from services.settings_store import set_secret
            set_secret(key, value)

        restore_env(_load_all_prefs(), read_secret=read_secret, write_secret=write_secret)
    except Exception:
        pass
    # The remembered Hugging Face pick may have needed the computer's proxy. Not
    # earlier: this imports huggingface_hub, which fixes the cache folder, timeouts
    # and trusted certificates set above, and a proxy saved in Settings wins.
    from services.endpoint_race import restore_proxy

    restore_proxy()
    # MIOpen's default find mode runs an exhaustive algorithm search the first
    # time it sees each convolution *shape*, and shape-varying vocoders pay it
    # again on nearly every call — ~18 s per new BigVGAN input shape on an
    # RX 6800 XT, which is what made IndexTTS sidecar chunks take 17–24 s
    # (#2373). FAST answers in well under a second with a near-optimal kernel.
    # Read only by MIOpen, i.e. only in ROCm builds (Linux or Windows HIP) —
    # inert on CUDA/MPS/CPU. It lands here, after restore_env, so an exported
    # MIOPEN_FIND_MODE (shell, `.env`, Docker) still wins; `setdefault` is
    # load-bearing, never an assignment.
    os.environ.setdefault("MIOPEN_FIND_MODE", "FAST")
    # yt-dlp user-update overlay: must run before anything imports yt_dlp so
    # a user-updated version wins over the locked wheel. Best-effort.
    try:
        from services.media_tools import activate_ytdlp_overlay
        activate_ytdlp_overlay()
    except Exception:
        pass
    # #1256: publish resolved ffmpeg/ffprobe dirs on PATH for dependencies
    # that shell out by bare name — after prefs restored any FFMPEG_PATH
    # override, before any engine loads.
    try:
        from services.ffmpeg_utils import ensure_media_tools_on_path
        ensure_media_tools_on_path()
    except Exception:
        pass  # best-effort: find_ffprobe() still resolves it for our callers

    _startup_progress.begin_step("native_preload")
    # cuDNN 8 preload for CTranslate2 (faster-whisper/WhisperX): native
    # dlopen/LoadLibrary, and the one hard ordering invariant of this phase —
    # it must run before any ctranslate2/torch import (#1371).
    try:
        from core.windows_rocm.runtime import initialize_dll_search

        initialize_dll_search()
    except Exception:  # noqa: BLE001 — the opt-in ROCm path must not cost CUDA its preload
        pass
    try:
        from core.cudnn8 import preload as _preload_cudnn8
        _preload_cudnn8()
    except Exception:  # noqa: BLE001 — never block startup on a preload
        pass

    _startup_progress.begin_step("ml_imports")
    try:
        # HSA reads this once, when HIP initialises; the imports below and many
        # modules after them probe the GPU (#3804).
        import torch as _torch_for_rocm
        from core.device_caps import apply_rocm_override_before_init

        apply_rocm_override_before_init(_torch_for_rocm)
        # After the override, which its process inherits. Only starts that process;
        # the verdict is read when a model loads.
        from core.gpu_self_test import start as start_gpu_self_test

        start_gpu_self_test(_torch_for_rocm)
    except Exception:  # noqa: BLE001 - the torchaudio import below reports a broken torch
        pass
    try:
        # The opt-in Windows ROCm runtime must pin its DLL search path before
        # torchaudio loads; a no-op on every other runtime.
        from core.windows_rocm.pipelines import prepare_audio_imports

        prepare_audio_imports()
    except Exception:  # noqa: BLE001 — the torchaudio import below reports
        pass
    try:
        import torchaudio  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        # Sanitized summary only, never a traceback-bearing log call: an
        # import traceback embeds absolute user-home paths (C:\Users\<name>\…, /Users/<name>/…)
        # and lands in backend.log, which goes into diagnostic bundles and
        # prefilled bug reports (CWE-532; CodeRabbit #3150).
        try:
            from core.failure import sanitize as _sanitize
            _detail = _sanitize(f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 — never lose the signal to this
            _detail = type(exc).__name__
        logging.getLogger("omnivoice.model").warning(
            "torchaudio import failed during ml_imports (startup will "
            "continue degraded): %s",
            _detail,
        )
        torchaudio = None  # type: ignore[assignment]
    warnings.filterwarnings("ignore", category=UserWarning)
    # torchaudio 2.9 REMOVED set_audio_backend(); soundfile has been the only
    # backend since 2.0, so the call was already a no-op there and is simply
    # absent now. Unguarded it raises AttributeError inside `ml_imports`, and a
    # failure in that phase takes the whole backend down — the desktop app sits
    # on "starting backend" forever and /health stays 503.
    #
    # The pinned torch cu128 build lists sm_120 in its arch list, so this call is
    # not about GPU support; it is guarded because newer torchaudio releases no
    # longer define the function at all.
    # The bare hasattr guard (no `torchaudio is not None` prefix) is what
    # tests/test_torchaudio_legacy_backend_1931.py asserts, and it is safe
    # either way: hasattr(None, ...) is False, so the call is skipped when
    # the import above failed too.
    try:
        if hasattr(torchaudio, "set_audio_backend"):
            torchaudio.set_audio_backend("soundfile")
    except Exception:  # noqa: BLE001
        pass
    # Intel Arc on Windows: torch.xpu.mem_get_info() raises, and transformers
    # calls it on every from_pretrained. Patch before any model can load.
    try:
        from core import xpu_compat
        xpu_compat.install()
    except Exception:  # noqa: BLE001 — never block startup on a compat shim
        pass
    from utils import hf_progress
    # HF tqdm patch before any library import that can trigger
    # hf_hub_download (transformers, mlx_whisper, …).
    hf_progress.install()
    # Overall download aggregator's byte sink onto the patched tqdm (FDL-06).
    try:
        from utils import download_aggregator
        download_aggregator.install()
    except Exception:
        pass
    from services.model_manager import (  # noqa: E402
        ModelLoadInterruptedByShutdown as _MLIS,
        begin_shutdown as _mm_begin_shutdown,
        idle_worker as _mm_idle_worker,
        preload_model as _mm_preload_model,
        reset_shutdown_flag as _mm_reset_shutdown,
    )
    ModelLoadInterruptedByShutdown = _MLIS
    model_loads_begin_shutdown = _mm_begin_shutdown
    idle_worker = _mm_idle_worker
    preload_model = _mm_preload_model
    model_loads_reset_shutdown = _mm_reset_shutdown

    _startup_progress.begin_step("api_routes")
    from api.routers import (
        api_activity,
        system,
        profiles,
        profile_images,
        exports,
        generation,
        dub_core,
        dub_generate,
        dub_export,
        dub_translate,
        projects,
        glossary,
        engines,
        tools,
        stories,
        setup,
        gallery,
        demo_assets as demo_assets_router,
        archetypes,
        describe_voice,
        community,
        batch,
        watermark,
        events,
        capture,
        capture_ws,
        speech_platform,
        dictation,
        openai_compat,
        elevenlabs_compat,  # ElevenLabs-compatible API under /elevenlabs
        tts_stream,
        marketplace,
        personas,
        sonitranslate,
        audiobook,
        longform_jobs,
        pronunciation,  # Expressive-TTS Spec 01: user pronunciation dictionary
        settings as settings_router,  # Phase 1 AUTH-03: HF token save/clear/state
        media_tools as media_tools_router,  # Audio tools: ffmpeg/ffprobe/yt-dlp
        auth as auth_router,
        voice_convert,  # Studio Convert: speech-to-speech via ASR → TTS
        music,
        sfx,  # Tools > Sound effects (#3577): opt-in MOSS-SoundEffect sidecar
    )
    from api.routers import mcp_bindings as _mcp_bindings_router  # noqa: E402
    from api.routers import telephony_twilio as _telephony_twilio_router  # noqa: E402
    from api.routers import calls as _calls_router  # noqa: E402
    from api.routers import cloud_sync as _cloud_sync_router  # noqa: E402
    _router_modules.extend([
        api_activity,
        system, profiles, profile_images, exports, generation, voice_convert, sfx, music, dub_core, dub_generate,
        dub_export, dub_translate, projects, glossary, engines, tools,
        stories, setup, gallery, demo_assets_router, archetypes, describe_voice, community,
        batch, watermark, events, capture, capture_ws, speech_platform, dictation,
        openai_compat, elevenlabs_compat, tts_stream, marketplace, personas, sonitranslate,
        audiobook, longform_jobs, pronunciation, settings_router,
        media_tools_router, auth_router, _mcp_bindings_router,
        _telephony_twilio_router, _calls_router, _cloud_sync_router,
    ])
    # Download-acceleration state, once, for triage-from-logs (FDL-03).
    try:
        from api.routers.system import _fast_download_status as _fd_status
        _fd = _fd_status()
        _xet_ver = f" {_fd['xet_version']}" if _fd.get("xet_version") else ""
        logging.getLogger("omnivoice.model").info(
            "downloads: Xet %s (hf_xet%s installed=%s), high_perf=%s",
            "ACTIVE" if _fd["xet_active"] else "disabled → legacy LFS",
            _xet_ver, _fd["xet_installed"], _fd["high_performance"],
        )
    except Exception:
        pass
    _phase_a_built = True


def _phase_a_finalize() -> None:
    """Register everything Phase A imported. Mutates the app — must run on
    the event loop in deferred mode (no awaits inside → atomic wrt requests).
    Idempotent."""
    global _phase_a_finalized
    if _phase_a_finalized:
        return
    for _mod in _router_modules:
        app.include_router(_mod.router)

    # MCP server sub-mounted at /mcp; its session manager is stashed on
    # app.state for Phase B to run. Opt-out via OMNIVOICE_MCP_DISABLE=1;
    # best-effort (SystemExit included, #1156) so a missing mcp package
    # never breaks startup.
    if os.environ.get("OMNIVOICE_MCP_DISABLE", "").strip().lower() not in ("1", "true", "yes", "on"):
        try:
            from mcp_server import mount_mcp
            mount_mcp(app)
        except (Exception, SystemExit) as _mcp_err:  # noqa: BLE001
            logging.getLogger("omnivoice.api").info(
                "MCP server not mounted (%s); /mcp disabled.", _mcp_err
            )

    # User and engine files: never served as a page (core/safe_static.py).
    from core.safe_static import OutputMediaFiles, SafeMediaFiles

    app.mount("/audio", OutputMediaFiles(directory=OUTPUTS_DIR), name="audio")
    app.mount("/voice_audio", SafeMediaFiles(directory=VOICES_DIR), name="voice_audio")
    # Bundled demo assets — read-only, ships with the app, no network.
    _demo_dir = os.path.join(os.path.dirname(__file__), "assets", "samples")
    if os.path.isdir(_demo_dir):
        from services.demo_assets import make_demo_mount

        # Dub demo videos are not bundled: served from the on-demand cache.
        app.mount("/demo_audio", make_demo_mount(_demo_dir), name="demo_audio")

    # SPA shell LAST so the "/" StaticFiles mount can't shadow any router.
    from core.spa_inject import (
        dev_ui_redirect,
        frontend_available,
        frontend_dist_dir,
        inject_api_base,
        is_valid_public_api_base,
        web_ui_missing_body,
    )

    _frontend_path = frontend_dist_dir()
    if frontend_available(_frontend_path):
        # Runtime API-base override (Docker / reverse-proxy): inject
        # OMNIVOICE_PUBLIC_API_BASE into index.html; unset → untouched.

        _public_api_base = os.environ.get("OMNIVOICE_PUBLIC_API_BASE", "").strip().rstrip("/")
        _index_path = os.path.join(_frontend_path, "index.html")
        if _public_api_base and not is_valid_public_api_base(_public_api_base):
            logging.getLogger("omnivoice.api").warning(
                "OMNIVOICE_PUBLIC_API_BASE=%r is not a valid http(s) URL; ignoring.",
                _public_api_base,
            )
            _public_api_base = ""

        if _public_api_base and os.path.isfile(_index_path):
            from fastapi.responses import HTMLResponse

            def _index_with_api_base() -> "HTMLResponse":
                with open(_index_path, "r", encoding="utf-8") as _fh:
                    return HTMLResponse(inject_api_base(_fh.read(), _public_api_base))

            @app.get("/", include_in_schema=False)
            def _index_root():
                return _index_with_api_base()

            @app.get("/index.html", include_in_schema=False)
            def _index_html():
                return _index_with_api_base()

        app.mount("/", StaticFiles(directory=_frontend_path, html=True), name="frontend")
    else:

        logging.getLogger("omnivoice.api").info(
            "No web UI build at %s; \"/\" serves an explanation to other devices.",
            _frontend_path,
        )

        @app.get("/", include_in_schema=False)
        def _no_web_ui(request: Request):
            # Only a local browser may be sent to the local dev UI; a LAN
            # device redirected to localhost reaches itself, not us (#2599).
            # The PIN query survives the hop so the gate still sees it, and
            # a request already aimed at the UI port is answered terminally
            # instead of bouncing onto itself forever (#2680: with default
            # ports the share listener sits on the UI port).
            client = request.client.host if request.client else None
            ui_port = _ui_port()
            target = dev_ui_redirect(client, request.headers.get("host", ""), ui_port)
            if target and request.url.port != ui_port:
                query = request.url.query
                return RedirectResponse(url=target + (f"/?{query}" if query else ""))
            media_type, body = web_ui_missing_body(request.headers.get("accept", ""))
            return Response(body, status_code=503, media_type=media_type)

    # An early /docs or /openapi.json hit may have cached a schema without
    # the routers — bust it so the next request rebuilds the full one.
    app.openapi_schema = None
    _phase_a_finalized = True


def _disarm_startup_watchdog() -> None:
    try:
        import faulthandler
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass  # diagnostics-only: a failed disarm must never affect startup


async def _auto_enable_sharing(app: FastAPI) -> None:
    """Best-effort auto-enable LAN sharing / Tailscale serve from prefs.json."""
    from services import tailscale as _tailscale

    # Taken before any await: a Stop pressed from here on keeps Tailscale off.
    tailscale_stops = _tailscale.stop_count()
    try:
        from core.prefs import _load as _load_all_prefs
        prefs = _load_all_prefs()
    except Exception:
        logger.exception("Auto-enable sharing: failed to load prefs.json.")
        return

    if prefs.get("auto_enable_lan_share") is True:
        try:
            st = await network_share.enable(app)
            logger.info(
                "Auto-enabled LAN sharing on port %s (%s).",
                st.share_port,
                ", ".join(st.lan_addresses) or "no LAN addresses",
            )
        except Exception:
            logger.exception("Auto-enable LAN sharing failed (non-fatal).")

    if prefs.get("auto_enable_tailscale_serve") is True:
        try:
            result = await asyncio.to_thread(
                _tailscale.serve_enable, app=app, unless_stopped_after=tailscale_stops
            )
            if result.get("ok"):
                logger.info("Auto-enabled Tailscale serve: %s", result.get("url"))
            else:
                logger.warning(
                    "Auto-enable Tailscale serve skipped/failed: %s",
                    result.get("error", "unknown error"),
                )
        except Exception:
            logger.exception("Auto-enable Tailscale serve failed (non-fatal).")
    else:
        # Serve persists across restarts (`--bg`): re-admit a share left on.
        try:
            await asyncio.to_thread(_tailscale.refresh_mcp_hosts, app)
        except Exception:
            logger.exception("MCP over Tailscale host sync failed (non-fatal).")


async def _deferred_startup(app: FastAPI) -> None:
    """Run the heavy phases behind the already-bound socket. A failure here
    has import-crash semantics: full traceback to stderr (→ backend_err.log,
    feeding the shell's crash forensics and venv-heal signature match #314),
    one beat for a last /startup/progress poll to capture the failed step,
    then a hard exit — the run sentinel stays uncleared so the next run
    attributes it (#1164)."""
    try:
        loop = asyncio.get_running_loop()
        # Mark the build as started BEFORE submission: an executor callable
        # can be queued-but-not-yet-running when shutdown samples the flag,
        # and a missed flag skips the thread join below — the exact teardown
        # race the join exists to close. shield() pairs with it: a cancel
        # landing while the callable is still queued must not cancel the
        # inner future (the callable would then never run and never set
        # `_phase_a_finished`, stalling shutdown's bounded join for its full
        # 20s) — shielded, the build always runs to completion and always
        # sets the event; the cancel still propagates to THIS task.
        _phase_a_started.set()
        await asyncio.shield(loop.run_in_executor(None, _phase_a_build))
        _phase_a_finalize()
        await _phase_b(app)
        _disarm_startup_watchdog()
        _startup_progress.mark_ready()
        logger.info("Deferred startup complete — all routes live.")
        await _auto_enable_sharing(app)
    except asyncio.CancelledError:
        raise
    except BaseException as exc:  # noqa: BLE001 — must convert to process death
        _step = _startup_progress.snapshot().get("step")
        _startup_progress.fail(f"{type(exc).__name__}: {exc}")
        traceback.print_exc(file=sys.stderr)
        print(
            f"FATAL: backend startup failed during '{_step or 'startup'}': {exc}",
            file=sys.stderr, flush=True,
        )
        # Async, not time.sleep: the whole point of this beat is letting the
        # event loop serve one last /startup/progress poll with the failed
        # step — a blocking sleep would freeze the loop instead.
        await asyncio.sleep(1.0)
        os._exit(1)


def _reconcile_profile_blocking():
    from services.performance_profiles import reconcile_active_profile

    return reconcile_active_profile()


async def _reconcile_profile_in_background(app: FastAPI) -> None:
    """Reapply the saved performance profile off the startup critical path."""
    try:
        # Store only successfully submitted work. Shielding keeps cancellation
        # of the asyncio wrapper from cancelling queued executor work, so the
        # shutdown wait can track its actual completion (#2861).
        worker = asyncio.get_running_loop().run_in_executor(None, _reconcile_profile_blocking)
        app.state.profile_reconcile_worker = worker
        recovered = await asyncio.shield(worker)
        if recovered:
            logger.info("Startup performance selections reconciled: %s", recovered)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Performance-profile reconciliation failed (non-fatal).")


def _start_profile_reconcile(app: FastAPI) -> None:
    """Schedule reconciliation with a worker handle owned by this lifespan."""
    app.state.profile_reconcile_worker = None
    app.state.profile_reconcile_task = asyncio.create_task(_reconcile_profile_in_background(app))


async def _wait_for_profile_reconcile_thread(app: FastAPI) -> None:
    """Stop new submissions and bound waiting for this boot's executor work."""
    task = getattr(app.state, "profile_reconcile_task", None)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    worker = getattr(app.state, "profile_reconcile_worker", None)
    if worker is not None and not worker.done():
        # asyncio.wait neither cancels the executor future on timeout nor
        # needs a free executor thread to enforce the shutdown deadline.
        await asyncio.wait({worker}, timeout=20.0)


async def _await_profile_reconcile(app: FastAPI) -> None:
    """Let model warm-ups wait for reconciliation without inheriting its failure."""
    task = getattr(app.state, "profile_reconcile_task", None)
    if task is not None:
        if not task.done():
            await asyncio.wait({task})
        if task.cancelled():
            raise asyncio.CancelledError


def _start_tts_preload(app: FastAPI) -> None:
    """Own this boot's TTS warm-up, including its reconciliation dependency."""
    from core import diagnostic_reports

    epoch = diagnostic_reports.inherited_grant()

    async def _preload_after_reconcile():
        with diagnostic_reports.grant_scope(epoch):
            await _await_profile_reconcile(app)
            await preload_model()

    app.state.preload_task = asyncio.create_task(_preload_after_reconcile())


async def _phase_b(app: FastAPI) -> None:
    """The old lifespan startup body: DB init + background services. Handles
    land on app.state so the shutdown block (which may run after a startup
    that never finished) reads them with getattr(..., None) guards."""
    from core.db import hold_open, init_db

    _startup_progress.begin_step("db_migrate")
    init_db()
    hold_open()
    # Network sharing is loopback-only by default; seed the (disabled) state
    # so the middleware and /system/network/state always have something to read.
    app.state.network_share = network_share.get_state()
    from api.routers.gallery import _init_gallery_db

    _init_gallery_db()
    # Seed a demo voice profile on first run (empty DB only).
    from core.onboarding import seed_sample_project
    seed_sample_project()
    # Any job still in pending/running at startup is orphaned — flip to failed
    # so the UI doesn't show a fake spinner.
    try:
        swept = job_store.sweep_orphans_on_startup()
        if swept:
            logger.info("Startup: marked %d orphaned job(s) as failed.", swept)
    except Exception:
        logger.exception("Startup job-sweep failed (non-fatal).")
    # Superseded voice takes kept for in-flight renders (#2535) past their grace.
    try:
        from api.routers.profiles import sweep_retired_voice_files

        sweep_retired_voice_files()
    except Exception:
        logger.exception("Startup retired-voice sweep failed (non-fatal).")
    try:
        from services.temp_voice_copies import sweep_leftover_voice_copies

        if leftovers := sweep_leftover_voice_copies():
            logger.info("Startup: removed %d leftover temporary voice file(s).", leftovers)
    except Exception:
        logger.exception("Startup temporary-voice sweep failed (non-fatal).")
    try:
        from services.temp_voice_copies import sweep_unfinished_settings

        if leftovers := sweep_unfinished_settings():
            logger.info("Startup: removed %d unfinished settings file(s).", leftovers)
    except Exception:
        logger.exception("Startup unfinished-settings sweep failed (non-fatal).")
    try:
        from services.hf_cache_repair import hf_cache_home
        from services.hf_revisions import restore_default_revisions

        if restored := restore_default_revisions(hf_cache_home()):
            logger.info("Recorded the default revision of %d downloaded model(s).", restored)
    except Exception:
        logger.exception("Startup model-revision check failed (non-fatal).")
    # #2279: note the voices root in the longform cache before anything can
    # move the data dir, so legacy-keyed chapters stay findable after a move.
    from services.longform_render import record_startup_voices_root

    record_startup_voices_root()

    _startup_progress.begin_step("services_start")
    # Phase 1 Wave 3 — macOS Gatekeeper quarantine probe (#54). Informational
    # only; we never auto-run `xattr -cr`.
    try:
        from core import event_bus, gatekeeper_detect
        status = gatekeeper_detect.quarantine_status()
        if status.get("quarantined"):
            logger.warning(
                "Gatekeeper quarantine detected on app bundle %s — "
                "users must run `xattr -cr <bundle>` once. error_class=%s",
                status.get("bundle_path"),
                status.get("error_class"),
            )
            event_bus.emit(
                "system_error",
                {
                    "error_class": status.get("error_class"),
                    "bundle_path": status.get("bundle_path"),
                },
            )
    except Exception:
        logger.exception("Gatekeeper probe failed (non-fatal).")
    # #1174: arm model loads for THIS run — an in-process relaunch may carry a
    # stale shutting-down flag from a previous lifespan.
    model_loads_reset_shutdown()
    from services.model_manager import begin_watermark_pool_lifecycle
    begin_watermark_pool_lifecycle()
    # Reapply an explicitly saved speed/quality profile after the local model
    # inventory is available. Older builds saved the slider but could leave
    # ASR/Dictation pointing at missing models even when compatible weights
    # were already installed. This path is local-cache-only and download-free.
    # The inventory probes import translation/ASR/TTS runtimes (tens of seconds
    # on a cold disk), and nothing the first screen shows depends on the result,
    # so it runs in the background instead of holding /health at 503. The model
    # warm-ups below await it, so they still load the reconciled selections.
    _start_profile_reconcile(app)
    if _EAGER:
        # Eager boots (pytest, OMNIVOICE_EAGER_INIT=1) promise the classic
        # synchronous startup: callers read engines the moment the lifespan
        # opens, and a reconcile importing runtimes beside them races those
        # imports. The deferral is for the served app.
        await _await_profile_reconcile(app)
    app.state.idle_task = asyncio.create_task(idle_worker())
    app.state.worker_task = asyncio.create_task(task_manager.worker())
    # Batches a quit, crash or update restart cut short continue where they were.
    try:
        from api.routers import batch as batch_router

        await batch_router.restore_interrupted_jobs()
    except Exception:
        logger.exception("Restoring the batch queue failed (non-fatal).")
    # Warm the TTS model in the background so first /generate is instant.
    _start_tts_preload(app)
    # Dictation v2: capture ASR warms in the background BY DEFAULT (~30s
    # post-boot, skipped under 4 GB free RAM at warm time).
    app.state.capture_preload_task = None  # only assigned when it runs (#1000 class)
    capture_warmup_requested = _env_flag(
        "OMNIVOICE_PRELOAD_CAPTURE_ASR", default=True
    )
    if not capture_warmup_requested:
        logger.info(
            "Background capture recognition is off; dictation will initialise "
            "its recogniser when it is first used."
        )
    if capture_warmup_requested:
        async def _preload_capture_asr():
            await asyncio.sleep(_capture_preload_delay_s())
            await _await_profile_reconcile(app)
            if not _capture_preload_ram_ok():
                logger.info(
                    "Capture ASR preload skipped: <4GB free RAM; "
                    "dictation ASR will load on first use.")
                return
            try:
                from services.model_manager import _gpu_pool
                loop = asyncio.get_running_loop()
                def _warm():
                    from services.asr_backend import (
                        asr_model_missing_error,
                        get_capture_asr_backend,
                    )
                    # TTS-only install: no dictation ASR model on disk —
                    # skip; the first dictation prompts for the download.
                    if asr_model_missing_error(purpose="dictation") is not None:
                        logger.info(
                            "Capture ASR preload skipped: no ASR model installed; "
                            "dictation will offer a download on first use.")
                        return
                    backend = get_capture_asr_backend()
                    logger.info("Capture ASR backend selected: %s", backend.id)
                    if hasattr(backend, 'warmup'):
                        backend.warmup()
                await loop.run_in_executor(_gpu_pool, _warm)
            except Exception as e:
                logger.warning("Capture ASR preload skipped: %s", e)
        app.state.capture_preload_task = asyncio.create_task(_preload_capture_asr())

    # Watermark: warm the AudioSeal generator in the background so the first
    # mark_synthetic doesn't serialize the audioseal import + model load
    # inside the first synthesis (measured ~42 s inline on a cold filesystem,
    # 2026-08-17 macOS report — 3 s short of the client's 90 s timeout).
    # Small model on CPU; deferred a few seconds past the capture-ASR warm so
    # the two cold imports don't contend for the same disk, and no RAM guard
    # is needed. Runs on the watermark pool — where the model is used — not
    # the shared default executor.
    if _env_flag("OMNIVOICE_PRELOAD_WATERMARK", default=True):
        async def _preload_watermark():
            await asyncio.sleep(_watermark_preload_delay_s())
            loop = asyncio.get_running_loop()
            from services import watermark as _watermark

            # Gate BEFORE touching get_watermark_pool(): the pool is lazy so
            # hosts with watermarking disabled never spawn its thread, and
            # creating it unconditionally would break that invariant. The
            # race with a first embed is benign — pool creation is itself
            # lock-guarded.
            if not _watermark.will_mark():
                logger.debug("Watermark preload skipped (disabled or audioseal absent)")
                return
            from services.model_manager import get_watermark_pool

            # Default startup may warm an existing local checkpoint but may
            # not fetch one. Only an explicit user opt-in permits a download.
            raw_preload = os.environ.get("OMNIVOICE_PRELOAD_WATERMARK", "")
            allow_download = raw_preload.strip().lower() in {"1", "true", "yes", "on"}

            try:
                await loop.run_in_executor(
                    get_watermark_pool(),
                    lambda: _watermark.prefetch_generator(
                        allow_download=allow_download
                    ),
                )
            except Exception:
                # prefetch_generator swallows its own errors; this guards the
                # setup half (imports, pool construction) so a broken warm-up
                # is visible now, not as an unretrieved exception at shutdown.
                logger.warning("Watermark preload task failed", exc_info=True)

        app.state.watermark_preload_task = asyncio.create_task(_preload_watermark())

    # ── MCP session manager (Wave 2.2) ────────────────────────────────────
    # Run it in its OWN task owning the full enter→exit lifecycle (anyio
    # task-affinity, see _serve_mcp); only wait, with a timeout, for ready —
    # a hang (observed on M1, #632) can never wedge startup.
    _sm = getattr(app.state, "mcp_session_manager", None)
    mcp_task, mcp_stop, mcp_mounted = await _start_mcp_session_manager(
        _sm, timeout=_mcp_start_timeout_s()
    )
    app.state.mcp_task = mcp_task
    app.state.mcp_stop = mcp_stop

    # VoiceStudio Cloud settings sync: idles (no Cloud call) unless main hands
    # out a token, i.e. the user is signed in with sync switched on.
    from services.cloud_sync.service import get_service as _cloud_sync

    async def _start_cloud_sync() -> None:
        try:
            await _cloud_sync().start()
        except Exception:  # noqa: BLE001 — optional feature: never blocks start-up
            logger.exception("cloud sync did not start")

    app.state.cloud_sync_task = asyncio.create_task(_start_cloud_sync())
    if mcp_mounted:
        logger.info("MCP server mounted at /mcp")
    # Phone calls (opt-in): the separate loopback telephony listener resumes
    # only when the user left the Twilio integration enabled.
    try:
        from api.routers.telephony_twilio import start_gateway_if_enabled
        await start_gateway_if_enabled()
    except Exception:
        logger.exception("Telephony gateway startup failed (continuing without it)")


def _start_analytics_lifecycle(app: FastAPI, crash_record) -> None:
    """Own optional analytics work without putting its disk I/O on readiness."""
    from core import analytics

    revision = analytics.startup_consent_revision()
    app.state.analytics_worker = None

    async def run():
        try:
            worker = asyncio.get_running_loop().run_in_executor(
                None, lambda: analytics.record_startup_lifecycle(
                    crash_record, consent_revision=revision,
                ),
            )
            app.state.analytics_worker = worker
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Analytics startup lifecycle failed (non-fatal).")

    app.state.analytics_task = asyncio.create_task(run())


async def _wait_for_analytics_thread(app: FastAPI) -> None:
    """Cancel unsubmitted work and retain the running worker until teardown."""
    task = getattr(app.state, "analytics_task", None)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    worker = getattr(app.state, "analytics_worker", None)
    if worker is not None and not worker.done():
        await asyncio.wait({worker}, timeout=20.0)


async def _finalize_diagnostics(callback, timeout=2.5):
    """Bound private diagnostic IO independently of saturated inference executors."""
    loop = asyncio.get_running_loop()
    finished = loop.create_future()
    def complete():
        if not finished.done():
            finished.set_result(None)
    def run():
        try:
            callback()
        except Exception:
            # Keep filesystem details private while making failed withdrawal
            # persistence visible in local logs without preventing teardown.
            logger.warning('Automatic failure-report cleanup could not be saved during shutdown.')
        finally:
            try:
                loop.call_soon_threadsafe(complete)
            except RuntimeError:
                pass  # A timed-out daemon may finish after its loop closes.
    try:
        threading.Thread(target=run, name='diagnostic-finalize', daemon=True).start()
    except RuntimeError:
        return  # Thread exhaustion must not turn optional cleanup into a hang.
    try:
        await asyncio.wait_for(finished, timeout=timeout)
    except asyncio.TimeoutError:
        pass  # The owned daemon may finish after the bounded shutdown deadline.


@asynccontextmanager
async def _diagnostic_lifespan():
    from core import diagnostic_reports
    _diagnostic_loop = asyncio.get_running_loop()
    _previous_loop_handler = _diagnostic_loop.get_exception_handler()
    _previous_task_factory = _diagnostic_loop.get_task_factory()
    def _diagnostic_task_factory(loop, coro, **kwargs):
        # Only cached grant control is attached; neither task results nor raw
        # exceptions are retained by the reporter. Preserve framework factories.
        authority_context = kwargs.get('context')
        epoch = (authority_context.run(diagnostic_reports.inherited_grant) if authority_context
                 is not None else diagnostic_reports.inherited_grant())
        task = (_previous_task_factory(loop, coro, **kwargs) if _previous_task_factory
                else asyncio.Task(coro, loop=loop, **kwargs))
        try:
            task._voicestudio_diagnostic_epoch = epoch
        except (AttributeError, TypeError):
            pass  # A foreign task without attributes remains local-only.
        return task
    def _diagnostic_loop_error(loop, context):
        task = context.get('task') or context.get('future')
        epoch = getattr(task, '_voicestudio_diagnostic_epoch', None)
        if epoch is not None:
            diagnostic_reports.capture("operation_failed", stage="other", error=context.get("exception"), reason="unhandled_rejection", _expected_epoch=epoch)
        if _previous_loop_handler is not None:
            _previous_loop_handler(loop, context)
        else:
            loop.default_exception_handler(context)
    try:
        diagnostic_reports.initialize()
        _diagnostic_loop.set_task_factory(_diagnostic_task_factory)
        _diagnostic_loop.set_exception_handler(_diagnostic_loop_error)
        yield
    finally:
        if _diagnostic_loop.get_exception_handler() is _diagnostic_loop_error:
            _diagnostic_loop.set_exception_handler(_previous_loop_handler)
        if _diagnostic_loop.get_task_factory() is _diagnostic_task_factory:
            _diagnostic_loop.set_task_factory(_previous_task_factory)
        await _finalize_diagnostics(diagnostic_reports.shutdown)


@asynccontextmanager
async def _application_lifespan(app: FastAPI):
    # Startup watchdog (#632): a silent hang during startup (e.g. a model-load /
    # MCP deadlock on some platforms) means "Application startup complete" never
    # logs and the app sits forever with no error. If startup hasn't finished
    # within the window, dump every thread's stack to stderr (→ backend_err.log)
    # so the hang point is captured instead of invisible. Cancelled the instant
    # startup completes, so a normal (even slow-download) boot never trips it.
    # Tune with OMNIVOICE_STARTUP_WATCHDOG_S (seconds; 0 disables). Best-effort —
    # never let the diagnostic itself break startup.
    _watchdog_armed = False
    try:
        import faulthandler
        _wd = float(os.environ.get("OMNIVOICE_STARTUP_WATCHDOG_S", "300"))
        if _wd > 0 and hasattr(faulthandler, "dump_traceback_later"):
            faulthandler.dump_traceback_later(_wd, repeat=False, exit=False)
            _watchdog_armed = True
            logger.info("Startup watchdog armed: thread dump if startup exceeds %.0fs (#632).", _wd)
    except Exception:
        pass

    # Run-sentinel forensics (#1164): detect an uncleanly-ended previous run
    # (OOM kill, hard crash — anything that skipped the shutdown block) and
    # write the crash record BEFORE any heavy init, so even a crash later in
    # THIS startup is attributed by the next run. Best-effort by contract.
    # (Now strictly earlier than before the early-bind refactor: it used to
    # run after the heavy imports, so a crash DURING them went unattributed.)
    from core import run_sentinel
    _crash_record = None
    try:
        _crash_record = run_sentinel.detect_unclean_shutdown()
        run_sentinel.write_sentinel()
    except Exception:
        logger.exception("Run-sentinel startup failed (non-fatal).")
    # Opt-in lifecycle analytics (core/analytics.py): install/update/crash
    # events. A no-op without the user's explicit consent AND a build token.
    # The run-sentinel record above is the ONE authoritative crash source —
    # the desktop shell's markers cover the same deaths, so the frontend
    # never emits a crash event (no double-count).
    try:
        _start_analytics_lifecycle(app, _crash_record)
    except Exception:
        logger.exception("Analytics startup lifecycle failed (non-fatal).")

    if _EAGER:
        # Pytest / opt-in embedders: today's exact behavior — everything done
        # before serving. Phase A already ran at module import (no-ops here).
        _phase_a_build()
        _phase_a_finalize()
        await _phase_b(app)
        if _watchdog_armed:
            _disarm_startup_watchdog()
        _startup_progress.mark_ready()
        # Eager boots honour the saved startup sharing choices too.
        await _auto_enable_sharing(app)
    else:
        # Server runs: the socket binds the moment this yields — /health and
        # /startup/progress answer while the heavy phases run behind the
        # StartupGate. The watchdog stays armed until the deferred task
        # disarms it, so a hang inside Phase A/B still gets its thread dump.
        app.state.startup_task = asyncio.create_task(_deferred_startup(app))
    try:
        from core.loop_stall_monitor import start_loop_stall_monitor

        _loop_stall_stop = start_loop_stall_monitor()
    except Exception:
        _loop_stall_stop = None  # diagnostics-only
    yield
    if _loop_stall_stop is not None:
        _loop_stall_stop.set()
    # ── Graceful shutdown (SIGTERM from Tauri, Ctrl+C, etc.) ────────────
    # Retire the run sentinel BEFORE any teardown work. Once graceful shutdown
    # starts, the exit is intentional. The desktop shell only allows a short
    # grace period (~2 s) before SIGKILL, yet a normal teardown takes several
    # seconds; clearing the sentinel last meant a clean quit that got killed
    # mid-teardown looked like a crash on the next launch (#1895).
    # Desktop shells that must hard-kill a Windows process tree retire the
    # sentinel through /system/shutdown-intent before termination. This
    # remains the graceful-path fallback for every platform and direct server
    # runs.
    # The result is only consumed by the final log line below; nothing later
    # re-checks the sentinel, so a late failure cannot undo this.
    try:
        sentinel_cleared = run_sentinel.clear_sentinel()
    except Exception:
        sentinel_cleared = False
    # May run after a startup that never finished (SIGTERM mid-Phase-A/B), so
    # every handle is read from app.state with a None default and every
    # deferred-phase name is guarded.
    #
    # FIRST: stop the deferred startup task, bounded like the preload waits
    # below (#1000 class): cancel() can't stop an executor thread already
    # inside blocking import work, so give Phase A a real chance to complete
    # before the interpreter starts tearing down module state under it.
    _startup_task = getattr(app.state, "startup_task", None)
    if _startup_task is not None and not _startup_task.done():
        _startup_task.cancel()
        try:
            await asyncio.wait_for(_startup_task, timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass  # bounded wait — a wedged startup must not hang shutdown
        except Exception:
            pass  # the task's own failure path already logged and exited
    # Cancelling the task can't stop the executor THREAD already inside
    # Phase A's blocking imports — wait (bounded) for the thread itself so
    # interpreter teardown doesn't race a mid-`import torch` (#1000 class).
    # Only when a build actually started and hasn't finished, so a shutdown
    # before Phase A began pays nothing.
    if _phase_a_started.is_set() and not _phase_a_finished.is_set():
        await asyncio.to_thread(_phase_a_finished.wait, 20.0)
    await _wait_for_profile_reconcile_thread(app)
    await _wait_for_analytics_thread(app)
    try:
        from services.telephony import gateway as telephony_gateway
        await telephony_gateway.stop()
    except Exception:
        logger.exception("Telephony gateway shutdown failed")
    logger.info("Shutdown: cleaning up…")
    # Flip model_manager into shutdown mode, so a model load in flight (or
    # still queued) on a GPU-pool thread classifies executor rejections as a
    # benign cancelled-load instead of a crash-shaped failure (#1174). None
    # when Phase A never completed — nothing armed, nothing to flip.
    if model_loads_begin_shutdown is not None:
        model_loads_begin_shutdown()
    # Stop MCP first — signal its task to exit its own anyio context (correct
    # task-affinity), then bound the wait so a wedged manager can't hang exit.
    if getattr(app.state, "cloud_sync_task", None) is not None:
        from services.cloud_sync.service import get_service as _cloud_sync

        try:
            await asyncio.wait_for(_cloud_sync().stop(), timeout=5.0)
        except Exception:  # noqa: BLE001
            pass
    mcp_stop = getattr(app.state, "mcp_stop", None)
    mcp_task = getattr(app.state, "mcp_task", None)
    if mcp_stop is not None:
        mcp_stop.set()
    if mcp_task is not None:
        try:
            await asyncio.wait_for(mcp_task, timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            pass
        except Exception:
            pass
    # preload_task/capture_preload_task matter most here (#1000 class): a quit
    # mid-preload used to fall straight through to "Shutdown: done." while the
    # model load was still running on a GPU-pool thread — cancel() can't stop
    # a thread already inside blocking import/load work, so the process
    # reported a clean exit while that background thread was still mid-
    # `import transformers`, and got torn down by interpreter finalization
    # instead. That surfaced as a misleading "Could not import module
    # 'AutoFeatureExtractor'" — transformers' own generic lazy-import wrapper,
    # not a real dependency problem. Awaiting here lets an early-stage load
    # (still importing, not yet mid weight-download) finish cleanly before we
    # report done; a load that's genuinely deep into a multi-GB download still
    # times out — _reset_gpu_pool() below abandons it either way.
    # Why 20 s: a cold `transformers` import on a slow disk or a first launch
    # can take longer than a few seconds. Cancelling the asyncio task leaves the
    # OS thread running, so a short bound would print "done" while that thread
    # is still alive. Threads can't be killed, so no finite bound removes this;
    # 20 s just narrows the window.
    # Not imported here: an app that quits early may never have loaded it.
    downloads = sys.modules.get("api.routers.setup.download")
    warm_ups = getattr(downloads, "_warm_ups", ())
    await _cancel_and_await_tasks(
        *warm_ups,
        getattr(app.state, "idle_task", None),
        getattr(app.state, "worker_task", None),
        getattr(app.state, "profile_reconcile_task", None),
        getattr(app.state, "preload_task", None),
        getattr(app.state, "capture_preload_task", None),
        getattr(app.state, "watermark_preload_task", None),
        timeout=20.0,
    )
    # The watermark warm-up runs on its dedicated 1-worker pool. Cancellation
    # detaches the asyncio future but cannot kill a thread inside AudioSeal,
    # so drain it fully before lifespan teardown reports completion.
    try:
        from services.model_manager import shutdown_watermark_pool as _wm_drain

        _wm_drain()
    except Exception:
        # Best-effort drain: a failure here must not abort the remaining
        # shutdown steps (model unload, MCP teardown) below.
        logger.warning("Watermark pool drain failed at shutdown", exc_info=True)
    # Release every runtime that can retain model memory, then free allocator
    # caches. This includes alternate TTS engines, dictation and translation;
    # limiting shutdown to the shared OmniVoice model left those runtimes to
    # process-exit cleanup and made graceful restarts look like crashes.
    try:
        import services.model_manager as mm
        from services import model_lifecycle

        released = await model_lifecycle.unload_all()
        if any(result.get("success") for result in released["results"].values()):
            logger.info("Shutdown: model runtimes unloaded.")
        # Still unconditional: there are allocator caches to hand back even when
        # no model was resident.
        mm.free_vram()
        # Abandon a still-running preload's GPU-pool thread (Python can't kill
        # a thread mid blocking call) so it can't outlive this shutdown block
        # holding a reference into module state that's about to be torn down.
        mm._reset_gpu_pool()
    except Exception:
        pass
    # Run GC to release any remaining references
    try:
        import gc
        gc.collect()
    except Exception:
        pass
    # Close shared httpx connection pool
    try:
        from api.http_client import close_http_client
        await close_http_client()
    except Exception:
        pass
    # The sentinel was retired at the top of shutdown; report that outcome here.
    if sentinel_cleared:
        logger.info("Shutdown: done.")
    else:
        logger.warning("Shutdown completed, but the run sentinel could not be cleared")


from core.version import APP_VERSION  # single source of truth (pyproject metadata)

@asynccontextmanager
async def lifespan(app: FastAPI):
    from core.runtime_owner import DataDirectoryLease
    from core.config import DATA_DIR
    # One backend per data directory: two would race on the database, job
    # recovery and model files. Held through teardown, where workers can still
    # write. The short wait covers a restart whose predecessor is still exiting.
    with DataDirectoryLease(DATA_DIR, timeout=15):
        from api.dependencies import validate_server_admin_key

        validate_server_admin_key()
        async with _diagnostic_lifespan():
            application_started = False
            try:
                async with _application_lifespan(app):
                    application_started = True
                    try:
                        yield
                    finally:
                        # Retire before application teardown can block. The outer
                        # reporter remains active for errors during that teardown.
                        from core import diagnostic_reports
                        await _finalize_diagnostics(diagnostic_reports.prepare_shutdown)
            except Exception as error:
                if not application_started:
                    from core import diagnostic_reports
                    diagnostic_reports.capture("backend_crash", stage="startup", error=error, reason="launch_failed")
                raise
            finally:
                from core.db import release_open
                release_open()


app = FastAPI(
    title=f"{PRODUCT_NAME} API",
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url=None,       # Disabled — replaced by Scalar at /docs
    redoc_url=None,      # Disabled — Scalar covers this
)


@app.post("/system/shutdown-intent", include_in_schema=False)
def prepare_deliberate_shutdown_during_startup(request: Request):
    """Retire crash forensics even while deferred startup is still gated.

    Electron must hard-kill a Windows process tree after a bounded wait.  The
    ordinary system router is registered only after native/ML imports finish,
    so a quit during those imports previously received the startup 503 and left
    a false crash sentinel behind.  Keep this one tiny control route available
    from socket bind; its authorization remains identical to the system router.
    """
    from api.dependencies import check_admin
    from core import diagnostic_reports, run_sentinel

    check_admin(request)
    diagnostic_reports.prepare_shutdown()
    prepared = run_sentinel.clear_sentinel()
    # Not imported here: a quit during startup must not wait for the ML stack,
    # and nothing was copied if it never loaded.
    tts = sys.modules.get("services.tts_backend")
    delete_copies = getattr(tts, "delete_prepared_refs", None)  # None while importing
    if delete_copies is not None:
        try:
            delete_copies()
        except Exception:
            logger.warning("Temporary voice copies were not removed at quit", exc_info=True)
    return {"prepared": prepared}


@app.get("/docs", include_in_schema=False)
async def scalar_docs():
    """Interactive API documentation powered by Scalar."""
    if get_scalar_api_reference is None:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "API docs unavailable: scalar-fastapi is not installed "
                          "in the backend environment (#307)."
            },
        )
    return get_scalar_api_reference(
        openapi_url=app.openapi_url,
        title=app.title,
    )


def _cors_headers_for(request: Request) -> "dict[str, str]":
    """Allowed-origin headers for a hand-built error response.

    CORSMiddleware doesn't always get a shot at `exception_handler`-created
    responses, which leaves the browser reporting the error as a bare CORS
    failure instead of surfacing the real `detail`. Every error response this
    module builds must go through here — a 503 whose actionable message the
    browser discards is no better than the 500 it replaced.
    """
    origin = request.headers.get("origin", "")
    if origin and (origin in _allowed or "*" in _allowed):
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            # A 500 built outside CORSMiddleware still has to let the page read these.
            "Access-Control-Expose-Headers": ", ".join([*CORS_EXPOSED_HEADERS, BACKEND_MARKER_HEADER]),
            "Vary": "Origin",
        }
    return {}


# Largest `input` echo we put in a 422 body. Enough to see which field is
# wrong, far too small to mirror an upload back at the client or the log.
_VALIDATION_INPUT_MAX = 200


def _safe_validation_input(value):
    """Render a pydantic error's ``input`` as something JSON-encodable.

    FastAPI's default handler runs ``jsonable_encoder(exc.errors())``, and for
    a body-level validation failure ``errors()[i]["input"]`` is the RAW REQUEST
    BODY. Two bugs fall out of that, both live before this handler existed:

    1. ``jsonable_encoder`` decodes ``bytes`` as UTF-8, so ANY binary body
       (a multipart audio upload posted to a JSON-body route — easy to do by
       hand, and what several MCP/OpenAI-compat clients do on a bad path)
       raised ``UnicodeDecodeError`` *inside the error handler*. The client got
       a 500 where the request was merely malformed, and the escaping
       exception dumped the entire body into omnivoice.log — a 145 KB WAV
       wrote ~500 KB of log. For a local-first voice app that is user audio
       landing on disk in a file we invite people to paste into bug reports.
    2. Even when decodable, the whole body was mirrored into the response.

    So: bytes are never decoded (only their length is reported), and every
    echoed value is truncated. Pure — unit-testable without a request.
    """
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes of binary data>"
    # JSON number overflow (e.g. 1e309) and accepted NaN/Infinity tokens can
    # reach Pydantic as floats, but cannot be echoed in a JSONResponse.
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, str) and len(value) > _VALIDATION_INPUT_MAX:
        return value[:_VALIDATION_INPUT_MAX] + f"… (+{len(value) - _VALIDATION_INPUT_MAX} chars)"
    return value


from core.failure import (  # noqa: E402
    InvalidMediaFileError,
    NoAudioTrackError,
    invalid_media_file_detail,
    no_audio_track_detail,
)
from services.model_acceptance import ModelLicenceNotAccepted  # noqa: E402


@app.exception_handler(NoAudioTrackError)
async def no_audio_track_handler(request: Request, exc: NoAudioTrackError):
    """422 for an upload with no audio stream, on every route that decodes one.

    The structured detail carries ``docs_topic`` so the desktop client shows
    its localized message; ffmpeg's own output stays in the backend log.
    """
    return JSONResponse(
        status_code=422,
        content={"detail": no_audio_track_detail()},
        headers=_cors_headers_for(request),
    )


@app.exception_handler(ModelLicenceNotAccepted)
async def model_licence_handler(request: Request, exc: ModelLicenceNotAccepted):
    """403 with the models whose licence still needs acceptance, so the desktop
    client can show the acceptance dialog instead of a generic failure."""
    return JSONResponse(
        status_code=403,
        content={"detail": exc.detail()},
        headers=_cors_headers_for(request),
    )


@app.exception_handler(BrokerQueueFull)
async def broker_queue_full_handler(request: Request, exc: BrokerQueueFull):
    """429 + Retry-After when the MLX runner's bounded queue is full, on every
    route that can reach it (not only /v1/audio/speech)."""
    headers = dict(_cors_headers_for(request))
    headers["Retry-After"] = str(int(exc.retry_after))
    headers["X-OmniVoice-Retryable"] = "true"
    return JSONResponse(status_code=429, content={"detail": str(exc)}, headers=headers)


@app.exception_handler(InvalidMediaFileError)
async def invalid_media_file_handler(request: Request, exc: InvalidMediaFileError):
    """422 for an upload that is unreadable or not media at all (a playlist or
    manifest named like a video), on every route that checks its input."""
    return JSONResponse(
        status_code=422,
        content={"detail": invalid_media_file_detail()},
        headers=_cors_headers_for(request),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """422 for a malformed request — never a 500, never an audio-sized body.

    Mirrors FastAPI's default shape (``{"detail": [...]}``) so existing clients
    and the frontend's error parsing are unaffected; only ``input`` is
    sanitized (see :func:`_safe_validation_input`). Goes through
    ``_cors_headers_for`` like every other hand-built error response here, so
    the browser sees the real detail instead of a bare CORS failure.
    """
    safe = []
    for err in exc.errors():
        err = dict(err)
        if "input" in err:
            err["input"] = _safe_validation_input(err["input"])
        # `ctx` can carry the triggering exception object, which is not
        # JSON-encodable either.
        if "ctx" in err:
            err["ctx"] = {k: str(v) for k, v in dict(err["ctx"]).items()}
        safe.append(err)
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder({"detail": safe}),
        headers=_cors_headers_for(request),
    )


from core.api_activity import track_error_response


@app.exception_handler(StarletteHTTPException)
async def diagnostic_http_exception_handler(request: Request, exc: StarletteHTTPException):
    """FastAPI's own answer, marked when the client must not report it again."""
    response = await http_exception_handler(request, exc)
    from core import diagnostic_reports

    # Routes raise HTTPException inside ``except``, with or without ``from``.
    response.headers.update(diagnostic_reports.handled_headers(exc.__cause__ or exc.__context__))
    return response


@app.exception_handler(Exception)
@track_error_response
async def global_exception_handler(request: Request, exc: Exception):
    # Client disconnected mid-stream (browser canceled a <video>/range fetch).
    # The response is already partially sent — trying to wrap it in a 500 just
    # produces a second protocol error. Log a one-liner and bail.
    exc_name = type(exc).__name__
    if exc_name in (
        "LocalProtocolError",
        "ClientDisconnect",
    ) or "Content-Length" in str(exc):
        logger.info("Client disconnect during %s (%s)", scrub_text(str(request.url)), exc_name)
        return Response(status_code=499)
    # The backend is on its way out and a request asked for a model load
    # (#1276). #1174 already made this benign for the *background preload*,
    # but a user-initiated request fell through to the generic 500 path below
    # — crash log, ERROR traceback, journal entry — so quitting the app while
    # a generate was queued surfaced "500 Internal Server Error: model load
    # skipped: backend shutting down" and offered to file a bug for it.
    #
    # Nothing failed: the process is exiting. 503 + Retry-After is what a
    # shutting-down server owes a client, and it keeps this out of the
    # crash/bug-report pipeline entirely.
    #
    # Matched by isinstance OR class name: `services.model_manager` can be
    # imported under two module names (`main`/`backend.main` on different
    # sys.path roots, and the frozen build's own layout), which makes two
    # distinct class objects and breaks a bare isinstance. The name check is
    # the durable half — don't "simplify" it away.
    if (
        ModelLoadInterruptedByShutdown is not None
        and isinstance(exc, ModelLoadInterruptedByShutdown)
    ) or exc_name == "ModelLoadInterruptedByShutdown":
        # `.path`, not the full URL — a query string can carry tokens and
        # newlines, and neither belongs in a log line.
        logger.info(
            "Model load skipped during shutdown for %s — benign.", request.url.path
        )
        return JSONResponse(
            status_code=503,
            content={
                # The [shutting_down] marker is what the UI keys off to skip the
                # "Report" action (the same convention as [clone_ref_unusable]).
                # NOT the bare 503 status: 503 is also how a real engine-load
                # timeout and an unavailable engine are reported, and those are
                # genuinely reportable bugs — suppressing the report button for
                # every 503 would silence exactly the class users need to file.
                "detail": (
                    "[shutting_down] VoiceStudio is shutting down, so it didn't "
                    "start loading the model. Reopen the app and try again."
                )
            },
            headers={"Retry-After": "5", **_cors_headers_for(request)},
        )
    # The formatted traceback embeds the exception message, and that message can
    # carry the same credential the URL can — `raise RuntimeError(str(request.url))`
    # is the obvious shape, and a provider that echoes a key back is another. Scrub
    # the text once and write only that. `logger.exception` is deliberately not used
    # below: its `exc_info` re-attaches the raw exception, which would undo the scrub.
    scrubbed_trace = scrub_text(traceback.format_exc())
    try:
        # Serialize writes so concurrent unhandled exceptions don't interleave frames.
        with _crash_log_lock, open(CRASH_LOG_PATH, "a", encoding="utf-8", errors="backslashreplace") as f:
            f.write(f"\n--- {time.strftime('%Y-%m-%dT%H:%M:%S')} ---\n")
            f.write(f"Request: {scrub_text(str(request.url))}\n")
            f.write(scrubbed_trace)
    except Exception:
        logger.exception("Failed to write crash log")
    logger.error(
        "Unhandled exception for %s\n%s", scrub_text(str(request.url)), scrubbed_trace
    )
    # Structured journal entry (dedup + error_class) — feeds /system/errors/
    # recent, the diagnostic bundle, and the bug-report pipeline. record()
    # never raises; a journal failure must not shadow the real error.
    from core import error_journal
    from core import diagnostic_reports
    # Starlette handles an unhandled exception outside user middleware, after
    # its context scope has unwound. Only our private request observation may
    # authorize this delayed capture; headers and the now-current grant cannot.
    with diagnostic_reports.grant_scope(request.scope.get(_DIAGNOSTIC_REQUEST_EPOCH)):
        _entry = error_journal.record(
            exc, route=str(request.url.path), trace=traceback.format_exc()
        )
    headers: dict[str, str] = _cors_headers_for(request)
    # #874: a model download that failed because the CONFIGURED Hugging Face
    # mirror (HF_ENDPOINT) is unreachable used to leak the raw transformers
    # message ("We couldn't connect to 'https://hf-mirror.com' …") as the 500
    # detail with no next step. #959: same story for the SOCKS-proxy class
    # ("Using SOCKS proxy, but the 'socksio' package is not installed").
    # Appending the shared hints HERE covers every route that can leak a
    # model-load/download error (generate, dub, archetypes, …), not just TTS
    # generate. append_hint is a no-op for every other error and never raises.
    from core.public_errors import public_exception_response

    content = public_exception_response(
        exc,
        fallback="VoiceStudio hit an internal error; check the backend log for details.",
    )
    content["error_class"] = _entry.get("error_class")
    # The Python exception TYPE rides along with the taxonomy class. The class
    # is "UNKNOWN" for most failures, which made every such 500 render the same
    # fixed sentence AND the same report (#2917/#2916/#2688); the type name is
    # VoiceStudio-safe (a type, never user text) and is what tells a
    # RuntimeError from a KeyError. No substring of the message is copied.
    content["error_type"] = type(exc).__name__
    headers.update(diagnostic_reports.handled_headers(exc))
    return JSONResponse(
        content,
        status_code=500,
        headers=headers,
    )


_SHELL_PATHS = {"/", "/index.html", "/favicon.ico", "/early-error-capture.js", "/health"}


def _is_public_path(path: str) -> bool:
    """HTTP paths every gate leaves reachable: the SPA shell and its assets,
    so a remote UI can load and say what is wrong, and the credential
    exchange, which validates the presented key itself."""
    return (
        path in _SHELL_PATHS
        or path.startswith("/assets/")
        or path.startswith("/favicon")
        or path == "/api/auth/session"
    )

# Paths that answer while deferred startup is still running. The shutdown
# signal must exist before the ordinary system router so a bounded Windows
# process-tree stop cannot leave a false crash sentinel.
_STARTUP_EXEMPT = {"/health", "/startup/progress", "/system/shutdown-intent"}
_DIAGNOSTIC_REQUEST_EPOCH = '_voicestudio_diagnostic_request_epoch'


class DiagnosticRequestAuthorityMiddleware:
    """Keep local request ownership through awaits and outer error handling."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        from core import diagnostic_reports
        epoch = diagnostic_reports.inherited_grant()
        scope[_DIAGNOSTIC_REQUEST_EPOCH] = epoch
        with diagnostic_reports.grant_scope(epoch):
            return await self.app(scope, receive, send)


class StartupGateMiddleware:
    """503 work routes until deferred startup completes.

    Readiness probes and deliberate desktop shutdown remain live. Two jobs:
    honest not-ready signaling (the [starting]
    marker keeps the UI from offering "Report" for it, same convention as
    [shutting_down]), and route-mutation safety — no request can reach the
    router while _phase_a_finalize is still adding routes, because the ready
    flag flips only after finalize + Phase B complete.

    Registered FIRST → innermost, so its 503s pass out through Bearer → CORS
    → BackendMarkerMiddleware and arrive with CORS headers + the
    x-omnivoice-backend marker. Pure ASGI; permanently inert once ready.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if _startup_progress.is_ready() or scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if scope["type"] == "http" and scope.get("path") in _STARTUP_EXEMPT:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()  # consume websocket.connect
            return await send({"type": "websocket.close", "code": 1008})
        _step, _label = _startup_progress.current_step()
        resp = JSONResponse(
            status_code=503,
            content={
                "detail": (
                    f"[starting] VoiceStudio is still starting "
                    f"({_label or 'initializing'}). Retry shortly."
                ),
                "step": _step,
            },
            headers={"Retry-After": "2"},
        )
        return await resp(scope, receive, send)


class NetworkAccessMiddleware:
    """When a share PIN is set, require it for non-loopback clients on API
    routes. Inert when no PIN (default + docker deploys). Loopback
    bypasses unless marked as a remote MCP caller's delegated request (a client
    behind Tailscale Serve is not loopback: Uvicorn restores its own address from
    X-Forwarded-For before this runs, #4928); the SPA shell is always served so the
    PIN gate UI can load.

    Pure ASGI (not BaseHTTPMiddleware) so it never buffers the response body.
    BaseHTTPMiddleware collects StreamingResponse/SSE bodies before forwarding,
    which makes PIN'd LAN clients on streaming endpoints (dictation SSE, tts
    streaming, /system/logs/stream) laggy. As a plain ASGI app we forward
    `send` untouched on the pass-through paths and only wrap it to inject the
    Set-Cookie header — the body still streams chunk-by-chunk."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from starlette.requests import Request

        request = Request(scope, receive=receive)
        ns = getattr(request.app.state, "network_share", None)
        pin = getattr(ns, "pin", None) if ns else None
        if not pin:
            return await self.app(scope, receive, send)
        client = scope["client"][0] if scope.get("client") else None
        from core.auth import is_delegated_consumer

        if not is_delegated_consumer(request) and (
            is_local_host(client) or is_trusted_host_loopback(request)
        ):
            return await self.app(scope, receive, send)
        if _is_public_path(scope["path"]):
            return await self.app(scope, receive, send)
        supplied = (
            request.headers.get("x-omnivoice-pin")
            or request.query_params.get("pin")
            or request.cookies.get("ov_pin")
            or ""
        )
        from services.pin_guard import pin_guard

        # A locked-out client is refused before its PIN is compared, so guessing
        # while locked out learns nothing. A request with no PIN is not a guess.
        if supplied:
            wait = pin_guard.retry_after(client, pin)
            if wait > 0:
                resp = JSONResponse(
                    {"detail": "Too many wrong PINs. Try again later."},
                    status_code=429,
                    headers={"Retry-After": str(wait)},
                )
                return await resp(scope, receive, send)
        if not credential_matches(supplied, pin):
            if supplied:
                pin_guard.failed(client, pin)
            resp = JSONResponse({"detail": "PIN required"}, status_code=401)
            return await resp(scope, receive, send)
        pin_guard.passed(client, pin)
        # Valid PIN. Set the cookie by wrapping send to inject Set-Cookie on the
        # http.response.start message — without ever materialising the body.
        from core.csrf import effective_scheme

        # The PIN is a credential: keep it out of reach of scripts in the share
        # origin (HttpOnly), out of cross-site sends (Strict), and off a
        # plaintext hop when a TLS-terminating proxy fronts us (Secure). A plain
        # http hop cannot carry Secure — the browser would drop the cookie — so
        # it is conditional, exactly like ov_session.
        secure = effective_scheme(request) == "https"
        # A session that started over http still holds a matching cookie when
        # the same host is later reached over TLS, and a matching value must not
        # skip the reissue: without it that cookie never gains Secure and stays
        # sendable over plain http.
        if request.cookies.get("ov_pin") != pin or secure:
            flags = "; Path=/; HttpOnly; SameSite=Strict"
            if secure:
                flags += "; Secure"

            async def send_with_cookie(message):
                if message["type"] == "http.response.start":
                    headers = MutableHeaders(scope=message)
                    headers.append("set-cookie", f"ov_pin={pin}{flags}")
                await send(message)

            return await self.app(scope, receive, send_with_cookie)
        return await self.app(scope, receive, send)


#: Header stamped on EVERY response so a client can tell this backend apart
#: from whatever else might answer at the same URL (#1385). A rehosted UI
#: whose API requests land on a static host or a proxy with no API route gets
#: that host's 404 page; the frontend needs an authoritative "this really is
#: a VoiceStudio backend" signal rather than guessing from the body shape,
#: since a proxy can return JSON too. Value is the version, which is also
#: useful when a desktop app talks to an older remote backend.
BACKEND_MARKER_HEADER = "x-omnivoice-backend"


class BackendMarkerMiddleware:
    """Stamp ``x-omnivoice-backend: <version>`` on every response.

    Pure ASGI, same reasoning as the gates below it: wrapping only the
    ``http.response.start`` message keeps streaming bodies streaming.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_marker(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault(BACKEND_MARKER_HEADER, _backend_marker_value())
                if str(scope.get("path", "")).startswith("/api/auth/"):
                    headers["cache-control"] = "no-store"
            await send(message)

        return await self.app(scope, receive, send_with_marker)


def _backend_marker_value() -> str:
    # ImportError only: the marker's JOB is to be present, so a frozen build
    # that cannot import the version module still answers "yes, a backend".
    # Anything else is a real defect and should surface, not be masked.
    try:
        from core.version import APP_VERSION

        return str(APP_VERSION)
    except ImportError:
        return "unknown"


class BearerKeyMiddleware:
    """When OMNIVOICE_API_KEY is set, non-loopback clients must present it on
    every HTTP + WebSocket request. Durable API-key transports remain compatible;
    the first-party UI may instead present a short-lived admin session. The
    middleware never reflects a presented master key into browser state.

    Loopback always bypasses — the desktop default is unchanged — and the SPA
    shell paths stay reachable so a remote UI can load and show what's wrong.

    Inert when the env var is unset (the default). Pure ASGI for the same
    no-buffering reason as NetworkAccessMiddleware above. Plain-HTTP caveat
    is documented in docs/remote-gpu.md: the key is sniffable outside a
    WireGuard (Tailscale) or TLS (tailscale serve) transport.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        key = remote_api_key() or ""
        if not key:
            return await self.app(scope, receive, send)
        if scope["type"] == "http" and _is_public_path(scope.get("path", "")):
            return await self.app(scope, receive, send)

        from starlette.requests import HTTPConnection

        conn = HTTPConnection(scope)
        principal = principal_for(conn)
        if principal.kind not in {
            PrincipalKind.LOOPBACK,
            PrincipalKind.TRUSTED_NETWORK,
            PrincipalKind.API_KEY,
            PrincipalKind.ADMIN_SESSION,
        }:
            if scope["type"] == "websocket":
                # Reject the handshake; 1008 = policy violation.
                await receive()  # consume websocket.connect
                await send({"type": "websocket.close", "code": 1008})
                return
            from core.mcp_remote_auth import mounted_mcp_challenge_headers

            resp = JSONResponse(
                {"detail": "API key required"},
                status_code=401,
                headers=mounted_mcp_challenge_headers(scope),
            )
            return await resp(scope, receive, send)
        if (
            scope["type"] == "http"
            and str(scope.get("method", "GET")).upper() not in SAFE_HTTP_METHODS
            and principal.transport
            in {CredentialTransport.COOKIE, CredentialTransport.LEGACY_COOKIE}
            and not cookie_csrf_allowed(conn)
        ):
            resp = JSONResponse(
                {"detail": "browser origin rejected"},
                status_code=403,
            )
            return await resp(scope, receive, send)
        if (
            scope["type"] == "websocket"
            and principal.transport
            in {
                CredentialTransport.COOKIE,
                CredentialTransport.LEGACY_COOKIE,
                CredentialTransport.WS_TICKET,
            }
            and not origin_allowed(conn)
        ):
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        return await self.app(scope, receive, send)


# Origin policy is single-sourced in core.csrf: the UI port (OMNIVOICE_UI_PORT,
# alias VOICESTUDIO_UI_PORT) and OMNIVOICE_ALLOWED_ORIGINS feed both this CORS
# allow-list and the CSRF origin checks, so the two can never disagree.
from core.csrf import CORS_EXPOSED_HEADERS, allowed_origin_values, ui_port as _ui_port

_allowed = allowed_origin_values()

from starlette.middleware.gzip import GZipMiddleware


class _SelectiveGZipMiddleware:
    """Compress large GET JSON/text responses (e.g. /models, /engines, /history)
    without touching Range requests, SSE streams, media files, or POST/MCP."""

    _SKIP_PREFIXES = (
        "/mcp", "/audio", "/voice_audio", "/demo_audio", "/outputs", "/media", "/files", "/ws",
    )
    _SKIP_SUBSTRINGS = ("/stream", "/events", "/download", "/audio")

    def __init__(self, app, *, minimum_size: int = 1024, compresslevel: int = 5):
        self.app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    @staticmethod
    def _accepts_gzip(header: bytes) -> bool:
        """RFC 9110 Accept-Encoding: gzip (or ``*``) with a q-value above zero.

        Starlette's own check is a substring test, so ``gzip;q=0`` would still be
        answered with gzip."""
        explicit: float | None = None
        wildcard: float | None = None
        for part in header.decode("latin-1").split(","):
            token, _, params = part.strip().partition(";")
            token = token.strip().lower()
            if token not in ("gzip", "x-gzip", "*"):
                continue
            q = 1.0
            for param in params.split(";"):
                key, _, value = param.partition("=")
                if key.strip().lower() == "q":
                    try:
                        q = float(value.strip())
                    except ValueError:
                        q = 0.0
            if token == "*":
                wildcard = q
            else:
                explicit = q
        quality = explicit if explicit is not None else wildcard
        return quality is not None and quality > 0

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "GET":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path.startswith(self._SKIP_PREFIXES) or any(s in path for s in self._SKIP_SUBSTRINGS):
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers") or ():
            if name == b"range":
                await self.app(scope, receive, send)
                return
            if name == b"accept" and b"text/event-stream" in value.lower():
                await self.app(scope, receive, send)
                return
            if name == b"accept-encoding" and not self._accepts_gzip(value):
                await self.app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


# Registered FIRST → innermost: the startup gate holds every request except
# the two probe paths until the deferred startup completes (and is a no-op
# forever after).
app.add_middleware(_SelectiveGZipMiddleware, minimum_size=1024, compresslevel=5)
# Refuses an oversized audio upload while it arrives, before multipart parsing
# spools it to the temporary volume (the handlers' own caps act only after).
from core.upload_limit import UploadSizeLimitMiddleware
app.add_middleware(UploadSizeLimitMiddleware)
from core.activity import ActivityMiddleware
# Innermost: only requests that passed every gate count as use of the backend.
app.add_middleware(ActivityMiddleware)
from core.retained_requests import RetainedRequestMiddleware
# Outside activity (the retained request still counts as work) and inside every
# auth gate: only accepted requests are kept for a client that reloads.
from api.dependencies import holds_consumer_credential  # noqa: E402
app.add_middleware(RetainedRequestMiddleware, can_collect=holds_consumer_credential)
from core.render_trace import RenderTraceMiddleware
app.add_middleware(RenderTraceMiddleware)
app.add_middleware(StartupGateMiddleware)

# Inert unless a PIN is set. CORS is registered after both auth gates below so
# Starlette places it outside them: browser preflights carry no credentials and
# must reach CORS before either gate can reject the request.
app.add_middleware(NetworkAccessMiddleware)

# Remote-backend bearer gate (parity program Wave 2.3 / §R2). Inert unless
# OMNIVOICE_API_KEY is set. Distinct from the PIN gate above: the PIN guards
# casual LAN-share guests for one session; the API key is the durable
# credential for running this backend remotely (Tailscale / Docker GPU box).
# Covers WebSockets too — the PIN gate never did, because every WS endpoint
# carried its own loopback guard; remote mode is exactly the case where a
# keyed non-loopback client must reach them.
app.add_middleware(BearerKeyMiddleware)

# Applies whatever the auth configuration: refuses state-changing requests and
# WebSocket handshakes that another website's page sends, and requests that
# address this backend by an unrecognized host name (DNS rebinding). Just
# inside CORS so preflights reach CORS and refusals keep their CORS headers.
from core.browser_guard import BrowserGuardMiddleware
app.add_middleware(BrowserGuardMiddleware, is_public_path=_is_public_path)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # The marker must be readable cross-origin too — a browser UI served from
    # another origin is exactly the deployment that needs to tell "the backend
    # answered 404" from "something else answered 404" (#1385).
    # The /generate take metadata (X-Audio-Id, X-Seed, routing, ...) is read
    # from headers too, so every header the client reads is exposed.
    expose_headers=[*CORS_EXPOSED_HEADERS, BACKEND_MARKER_HEADER],
)

# Outside the response-producing middleware, so the marker lands on every
# response. CORS is immediately inside it and outside both auth gates, so
# preflights and gate-generated 401s retain the browser contract. The marker's
# absence lets a client conclude that the responder is not VoiceStudio (#1385).
app.add_middleware(BackendMarkerMiddleware)
# No responses or network work: snapshot before any request middleware awaits.
# The private ASGI scope value also outlives this middleware's exception unwind.
app.add_middleware(DiagnosticRequestAuthorityMiddleware)
from core.api_activity import ApiActivityMiddleware

# Include rejected requests and the entire response stream; never read bodies.
app.add_middleware(ApiActivityMiddleware)

# Register canonical audio MIME types before any StaticFiles mount.
# Python's `mimetypes.guess_type()` returns `audio/x-wav` for `.wav` and
# `audio/x-flac` for `.flac` on most platforms — these are vendor-experimental
# (x- prefix, never IANA-registered). macOS Chrome/Safari MIME-sniff leniently
# via CoreAudio so playback works there, but Linux Chrome/Firefox (FFmpeg) and
# Android Chrome (ExoPlayer) strictly honor the declared type and treat the
# x- variants as download-only — manifesting as the play button silently
# doing nothing in the browser app while working in the Tauri desktop shell.
# `audio/wav` / `audio/flac` are the IANA-canonical types.
# Ref: https://www.iana.org/assignments/media-types/media-types.xhtml#audio
import mimetypes as _mimetypes
_mimetypes.add_type("audio/wav",  ".wav")
_mimetypes.add_type("audio/flac", ".flac")

# ── Health check ────────────────────────────────────────────────────────
# Used by Docker health checks, load balancers, and the Electron desktop shell.
# Answers from the moment the socket binds: 503 with the current startup step
# while the deferred phases run (curl -f / the shell's probes treat that as
# not-ready, exactly like the connection-refused it replaces), the full body
# once ready. No torch import pre-ready — it would block 10-20s on the very
# import whose progress this endpoint exists to report.
# (device, engine) from one resolve, published as one value so /health never
# pairs an engine with another engine's device.
_health_label: tuple[str, str | None] | None = None
_health_device_at = 0.0  # time.monotonic() of the last resolve
_health_device_lock = threading.Lock()
_health_device_thread: threading.Thread | None = None
# The active engine can change at runtime (Settings picker), so the cached
# label is refreshed in the background once it is this old.
_HEALTH_DEVICE_TTL_S = 60.0


def _torch_device_label() -> str:
    """This process's PyTorch device. ROCm presents through ``torch.cuda``, so
    ``torch.version.hip`` tells it apart from CUDA. A host pinned to CPU is
    reported without touching a GPU runtime (#4002)."""
    from core.device_caps import gpu_probe_skipped

    if gpu_probe_skipped():
        return "cpu"
    import torch

    if torch.cuda.is_available():
        family = "rocm" if getattr(torch.version, "hip", None) else "cuda"
        return f"{family} ({torch.cuda.get_device_name(0)})"
    xpu = getattr(torch, "xpu", None)
    if xpu is not None and xpu.is_available():
        return f"xpu ({xpu.get_device_name(0)})"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _probe_health_device(engine_id: str | None) -> str:
    """Resolve engine/device evidence in the background health worker."""
    from core.health_device import probe_device

    return probe_device(engine_id, _torch_device_label, logger)


def _probe_health_engine() -> str | None:
    """The id of the active TTS backend."""
    from services.tts_backend import active_backend_id

    # runner-agnostic on purpose: health display; generation routes map it with effective_engine_id().
    return active_backend_id()


def _resolve_health_device() -> None:
    """Read the active engine once, resolve its device, then publish the pair.

    Both values come from the same engine id and replace the cached label in
    one assignment, so an engine switch mid-resolve cannot leave /health
    reporting the new engine with the old engine's device.
    """
    global _health_label, _health_device_at
    try:
        engine = _probe_health_engine()
    except Exception:  # noqa: BLE001 - a liveness label must never fail a probe
        engine = None
    try:
        device = _probe_health_device(engine)
    except Exception:  # noqa: BLE001 - a liveness label must never fail a probe
        device = "unknown"
    with _health_device_lock:
        _health_label = (device, engine)
        _health_device_at = time.monotonic()


def _cached_health_label() -> tuple[str, str | None]:
    """The (device, engine) label without ever blocking the caller.

    The first call starts one background resolver and answers "unknown"; every
    later call returns the cached label, and a label older than
    ``_HEALTH_DEVICE_TTL_S`` is refreshed by one background resolver while the
    old one is still served. /health is the shell's liveness probe, polled
    every 2 s for the life of the app with a 1.5 s deadline, so it must cost
    O(1): re-asking torch/the CUDA driver on each probe, from a worker thread
    competing with a generation for the GIL and the driver, is how a healthy,
    busy backend got reported as "not responding" (#2490, #2491).
    """
    global _health_device_thread
    label = _health_label
    stale = label is not None and time.monotonic() - _health_device_at >= _HEALTH_DEVICE_TTL_S
    if label is not None and not stale:
        return label
    with _health_device_lock:
        label = _health_label
        stale = label is not None and time.monotonic() - _health_device_at >= _HEALTH_DEVICE_TTL_S
        idle = _health_device_thread is None or not _health_device_thread.is_alive()
        first = label is None and _health_device_thread is None
        if first or (stale and idle):
            _health_device_thread = threading.Thread(
                target=_resolve_health_device, name="health-device", daemon=True
            )
            _health_device_thread.start()
    return label or ("unknown", None)


# `async def`, deliberately: a sync route runs in the shared 40-thread worker
# pool, where it queues behind every blocked sync route (model/status polls
# waiting on a load lock, long synchronous handlers). The liveness probe must
# depend on the event loop alone, because that is what it is reporting on.
@app.get("/health")
async def health():
    """Liveness: 503 with the startup step until ready, then the cached label."""
    if not _startup_progress.is_ready():
        _step, _label = _startup_progress.current_step()
        return JSONResponse(
            status_code=503,
            content={
                "status": "starting",
                "step": _step,
                "label": _label,
                "version": APP_VERSION,
            },
            headers={"Retry-After": "2"},
        )
    device, engine = _cached_health_label()
    return {
        "status": "ok",
        "device": device,
        "engine": engine,
        "version": APP_VERSION,
    }


# The desktop app polls this to stop a backend it started for terminal
# commands once nothing has used it for a while (see core/activity.py).
@app.get("/system/activity", include_in_schema=False)
async def system_activity():
    from core import activity
    return activity.snapshot()


from api.dependencies import require_consumer_credential  # noqa: E402

# A long POST sent with X-VoiceStudio-Request-Id keeps its answer here for a
# client that reloaded before it landed; DELETE cancels it (core/retained_requests.py).
# `work_may_continue`: a native decode already running cannot be interrupted.
# The kept body is user content (a transcript): a real credential tier.
@app.get(
    "/system/requests/{request_id}",
    include_in_schema=False,
    dependencies=[Depends(require_consumer_credential)],
)
async def retained_request(request_id: str):
    from core import retained_requests

    entry = retained_requests.get(request_id)
    if entry is None:
        return JSONResponse(status_code=404, content={"detail": "Unknown request"})
    return entry


@app.delete(
    "/system/requests/{request_id}",
    include_in_schema=False,
    dependencies=[Depends(require_consumer_credential)],
)
async def forget_retained_request(request_id: str):
    from core import retained_requests

    running = retained_requests.is_running(request_id)
    return {"forgotten": retained_requests.forget(request_id), "work_may_continue": running}


# ── Startup progress ────────────────────────────────────────────────────
# Always 200, even post-ready — the one endpoint whose job is to say what the
# backend is doing before it can serve, so "starting at step X" / "ready" /
# "failed at step X" are distinguishable from "dead" (#1393 class). The shell
# requires the x-omnivoice-backend marker header (stamped by the outermost
# middleware) before trusting this body.
@app.get("/startup/progress", include_in_schema=False)
def startup_progress_endpoint():
    return {**_startup_progress.snapshot(), "app_version": APP_VERSION}


# Router registration, the MCP mount, the /audio|/voice_audio|/demo_audio
# mounts, and the SPA shell all happen in _phase_a_finalize — immediately
# below for eager (pytest) runs, on the event loop after the deferred build
# for server runs.

if _EAGER:
    _phase_a_build()
    _phase_a_finalize()
    # Lifespan-less TestClient(app) call sites (~100 of them) expect the
    # fully-built app with every route live — mark ready at import so the
    # StartupGate stays out of their way, exactly like today. The lifespan's
    # eager branch re-runs these as no-ops.
    _startup_progress.mark_ready()


if __name__ == "__main__":
    import argparse
    import sys
    import threading
    import time
    import urllib.request
    import uvicorn

    parser = argparse.ArgumentParser(prog="omnivoice-backend")
    parser.add_argument(
        "--health-check",
        action="store_true",
        help="Boot the server, poll /health, exit 0 on success / 1 on timeout. "
             "A self-contained smoke test for an installed or packaged backend.",
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="Run the self-check suite (device, ffmpeg, HF token, disk, engines, "
             "network) without starting the server. Exit 0 if healthy, 1 if any "
             "check fails. Output is scrubbed — safe to paste into a GitHub issue.",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="With --diagnose: also load the active TTS engine and synthesize a "
             "short utterance. Catches 'installed but broken'. May cold-load the "
             "model (minutes + a large download on a fresh install).",
    )
    args, _unknown = parser.parse_known_args()

    if args.diagnose:
        # The checks read the user's restored env (HF token, FFMPEG_PATH) and
        # the ML stack — both now live in Phase A, which a server run defers
        # but a one-shot CLI must run up front.
        _phase_a_build()
        from core.diagnose import run_diagnostics, format_console_text

        _report = run_diagnostics(deep=args.deep)
        # Console code pages (Windows cp1252) cannot print every character;
        # escape here, not in format_text, so bundle files keep real UTF-8.
        print(format_console_text(_report), flush=True)
        sys.exit(0 if _report["summary"]["ok"] else 1)

    # Single-sourced from OMNIVOICE_PORT so the bare `python main.py` path and
    # `--health-check` agree with the Rust sidecar / uvicorn-CLI `--port`.
    _port = network_share.backend_port()

    if args.health_check:
        HEALTH_URL = f"http://127.0.0.1:{_port}/health"
        # 180, not 60: /health now answers 503 from ~1s after spawn and only
        # flips 200 once the DEFERRED heavy init (torch import, routers, DB)
        # completes — the old 60s window measured serving-time only, because
        # module import used to happen before the poll loop even started.
        TIMEOUT_S = 180
        INTERVAL_S = 5

        def _serve():
            # log_level="warning" silences the per-request access log spam
            # so the smoke output stays readable in GH Actions.
            uvicorn.run(app, host="127.0.0.1", port=_port, log_level="warning")

        t = threading.Thread(target=_serve, daemon=True)
        t.start()

        elapsed = 0
        while elapsed < TIMEOUT_S:
            try:
                with urllib.request.urlopen(HEALTH_URL, timeout=2) as resp:
                    if resp.status == 200:
                        print(f"OK — /health responded 200 after {elapsed}s", flush=True)
                        sys.exit(0)
            except Exception:
                pass
            time.sleep(INTERVAL_S)
            elapsed += INTERVAL_S

        print(
            f"FAIL — /health did not respond 200 within {TIMEOUT_S}s",
            file=sys.stderr, flush=True,
        )
        sys.exit(1)

    # Distinct exit code for "the port was already taken" (#1223), so the
    # desktop shell can tell that apart from a crash without parsing an
    # OS-translated error string. Kept out of the 0-2 range the interpreter
    # itself uses, and mirrored in electron/src/main/backend.ts.
    _EXIT_PORT_IN_USE = 78  # EX_CONFIG, sysexits.h

    # Port 3900 picked to dodge common 8000 conflicts (Django/Rails/Jupyter).
    # Electron's backend supervisor must stay in sync.
    #
    # SECURITY: default to loopback (127.0.0.1) so the API isn't reachable
    # from the LAN out of the box. VoiceStudio ships no authentication; binding
    # to 0.0.0.0 by default would expose every router on this process to any
    # host on the user's network. The Docker image never reaches this block:
    # its uvicorn ENTRYPOINT binds 0.0.0.0 itself (deploy/Dockerfile), and the
    # host-side `127.0.0.1:` port mapping is what keeps it loopback-only there.
    _bind_host = os.environ.get("OMNIVOICE_BIND_HOST", "127.0.0.1")

    def _port_taken(host: str, port: int) -> "OSError | None":
        """The EADDRINUSE error a bind would raise, or None if the port is free.

        Mirrors uvicorn's own socket options — notably SO_REUSEADDR off
        Windows — so this can't report "taken" for a TIME_WAIT socket uvicorn
        would happily bind. Any non-EADDRINUSE failure returns None: this is a
        diagnostic, and uvicorn must remain the authority on whether the real
        bind succeeds.
        """
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if sys.platform != "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError as exc:
                in_use = exc.errno in (48, 98, 10048) or getattr(
                    exc, "winerror", None
                ) == 10048
                return exc if in_use else None
        return None

    def _fail_port_in_use(exc: "OSError | None") -> None:
        print(
            f"FATAL: port {_port} is already in use — another VoiceStudio "
            f"backend (or another app) is listening on it. Quit the other "
            f"instance and relaunch; if nothing is visibly running, an "
            f"orphaned backend from a previous session is still holding the "
            f"port." + (f" Underlying error: {exc}" if exc else ""),
            file=sys.stderr,
            flush=True,
        )
        sys.exit(_EXIT_PORT_IN_USE)

    def _fail_port_denied(exc: "OSError | None") -> None:
        """The OS refused the bind (EACCES / WSAEACCES 10013), not "in use".

        On Windows a possible cause is a TCP excluded port range reserved by
        Hyper-V, WSL, Docker or WinNAT (an exclusive listener gives the same
        error), so the message stays hedged. Reported through stderr so the desktop
        shell's "Last output" shows it instead of a bare exit code.
        """
        print(
            f"FATAL: the operating system refused to let VoiceStudio listen on "
            f"port {_port} (permission denied). On Windows a possible cause is "
            f"a reserved port range (check "
            f"`netsh interface ipv4 show excludedportrange protocol=tcp`) or "
            f"another program holding the port exclusively; on macOS/Linux "
            f"ports below 1024 need elevated rights. "
            f"Choose another port by setting OMNIVOICE_PORT to a free one."
            + (f" Underlying error: {exc}" if exc else ""),
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)

    class _BindErrorWatcher(logging.Filter):
        """Remembers the EADDRINUSE uvicorn logged on its way out (#1364).

        uvicorn's startup does ``logger.error(exc); sys.exit(1)`` with the
        OSError itself as the record's message, so the errno is available as an
        object — no locale-dependent string matching. Passing every record
        through untouched; this only observes.
        """

        def __init__(self) -> None:
            super().__init__()
            self.bind_error: "OSError | None" = None
            # Permission refusals are a different problem from a taken port
            # and get their own advice; they never set ``bind_error``.
            self.denied_error: "OSError | None" = None

        def filter(self, record: logging.LogRecord) -> bool:
            message = record.msg
            if not isinstance(message, OSError):
                return True
            errno = getattr(message, "errno", None)
            windows_error = getattr(message, "winerror", None)
            if errno in (48, 98, 10048) or windows_error == 10048:
                self.bind_error = message
            elif errno == 13 or windows_error == 10013:
                self.denied_error = message
            return True

    # #1223: uvicorn does NOT let a bind failure reach the caller — it logs the
    # raw errno and raises SystemExit(1) from inside its startup, so an
    # `except OSError` around uvicorn.run() never fires (verified, not assumed).
    # And the message it logs is useless to match on: the Windows wording
    # ("only one usage of each socket address is normally permitted") is
    # OS-translated into the user's locale. So probe the port ourselves first —
    # errno is locale-independent (EADDRINUSE = 48 macOS/BSD, 98 Linux, 10048
    # Windows) — and exit with a code the shell can recognise.
    if (_bind_err := _port_taken(_bind_host, _port)) is not None:
        _fail_port_in_use(_bind_err)

    _watcher = _BindErrorWatcher()
    # Attached BEFORE uvicorn.run because uvicorn configures logging during
    # startup, well after we lose control. Two properties this depends on, both
    # measured against the installed uvicorn rather than assumed, and both
    # pinned by tests in tests/test_port_in_use_exit.py:
    #
    #  1. uvicorn's `configure_logging()` runs `dictConfig`, which replaces the
    #     logger's HANDLERS but leaves its FILTERS in place — so this survives.
    #  2. it does reset the logger's LEVEL to the configured log_level, which
    #     would overwrite anything we set here. A filter only runs on records
    #     the logger actually emits, so a `log_level` above ERROR would blind
    #     this watcher. We therefore pass no log_level to uvicorn.run() at all
    #     (its default is INFO); the test asserts we never start.
    logging.getLogger("uvicorn.error").addFilter(_watcher)
    try:
        uvicorn.run(app, host=_bind_host, port=_port)
    except SystemExit:
        # Lost the race between the probe above and uvicorn's own bind (a
        # competing process grabbed the port in between).
        #
        # Re-probing alone is not enough (#1364): if the process that took the
        # port was itself exiting — an orphaned backend from the previous
        # session, which is the common case — the port is free again by the
        # time we look, so the probe says "fine" and the user gets a bare
        # `exit code 1` with no explanation for a crash we fully understood.
        # uvicorn already told us the errno on its way out; believe that first
        # and fall back to the probe.
        if _watcher.bind_error is not None:
            _fail_port_in_use(_watcher.bind_error)
        if _port_taken(_bind_host, _port) is not None:
            _fail_port_in_use(None)
        if _watcher.denied_error is not None:
            _fail_port_denied(_watcher.denied_error)
        raise
