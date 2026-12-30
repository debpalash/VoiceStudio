"""OmniVoice GGUF backend — subprocess host for the `omnivoice-tts` C++ runtime.

Architecture (Phase 4 Plan 04-01):

    Parent (this class) ──spawn──► bin/omnivoice-tts-<platform>
                          ◄─wav─── soundfile.read(<out_path>)

The C++ binary is the isolation boundary; the per-engine venv that
``SubprocessBackend`` would normally create is unnecessary because
``omnivoice-tts`` has no Python deps of its own (it statically links
GGML/GGML-cpu and dlopens GGML-cuda / GGML-vulkan when present).

This module intentionally does NOT subclass :class:`SubprocessBackend`
because that primitive owns a long-lived sidecar with a JSON-over-stdin
protocol that ``omnivoice-tts`` does not speak. Instead, each
``generate()`` call ``subprocess.Popen``s the binary fresh, passes the
text on stdin per the README invocation pattern, and reads the output
WAV from a temp path. The classes share the same "isolation through OS
process" philosophy but the wire protocols are different — the
SubprocessBackend's length-prefixed JSON is a stronger contract than
the `omnivoice-tts` CLI offers.

Security (see plan front-matter threat model):
    T-04-01 — Tampering of bundled binary: SHA-256 manifest verified by
              :meth:`is_available` on every call. Sums live in
              ``bin/checksums.sha256``.
    T-04-02 — Subprocess arg injection: argv is composed from typed
              ``pathlib.Path`` objects rooted in ``$HF_HUB_CACHE`` or a
              ``tempfile.mkstemp()`` output path. ``shell=False`` always.
    T-04-03 — GGUF quant served from network: an installed pair is read
              from the local HuggingFace cache first; only a missing
              pair is fetched, on first generate, through
              ``huggingface_hub`` (SHA-verified at download time) at the
              revision pinned in ``quant_map.json._meta.source_commit_sha``.
    T-04-04 — HF_TOKEN leak into stderr: subprocess stderr is decoded
              through ``services.tts_backend._mask_hf_tokens`` before
              landing in any logger record.
    T-04-05 — Quant override UI loads attacker path: validated by
              :func:`services.settings_store.set_quant_override` against
              the ``quant_map.json`` allow-list before reaching this
              module.
    T-04-06 — DoS via hung subprocess: every spawn enforces a hard
              timeout (5 s for ``probe_load``, 120 s for ``generate``).

Public surface:
    :class:`OmniVoiceGGUFBackend` — the registered TTSBackend class.
    :func:`select_default_engine` — module-level resolver used at app
        start to decide between ``"omnivoice-gguf"`` (when probe + load
        succeed) and ``"omnivoice"`` (the existing in-process fallback).
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import math
import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from services.expression import OMNIVOICE_INLINE_TAGS
from services.pronunciation import OMNIVOICE_PHONEME_FORMATS

from .compute_config import BACKEND_ENV, DEVICE_ENV
from .quant_cache import resolve_installed_pair

if TYPE_CHECKING:
    from core.device_caps import HostCaps

logger = logging.getLogger("omnivoice.gguf")

#: Path to the ``backend/engines/omnivoice_gguf/`` directory. Used as the
#: anchor for ``quant_map.json`` and the ``bin/`` directory which sits a
#: few levels up at the repo root.
_PKG_DIR = Path(__file__).resolve().parent

#: Repo root — used to find ``bin/omnivoice-tts-*`` and
#: ``bin/checksums.sha256``. backend/engines/omnivoice_gguf/ → root.
_REPO_ROOT = _PKG_DIR.parent.parent.parent

#: Absolute directory that holds the bundled runtime, set by the desktop app.
#: An installed app runs a copy of ``backend/`` staged in its runtime folder
#: (``<app environment>/project``), which has no ``bin/``; the installer keeps
#: the runtime in ``resources/bin`` (#4051).
BIN_DIR_ENV = "OMNIVOICE_GGUF_BIN_DIR"

#: HuggingFace repo ID for the quants. Pinned by SHA via ``quant_map.json``.
_HF_REPO_ID = "Serveurperso/OmniVoice-GGUF"

#: HF token redaction regex — defense in depth on top of AUTH-05's logger
#: filter, because subprocess stderr is captured into a *str* before it
#: reaches the logger.
_HF_TOKEN_RE = re.compile(r"hf_[A-Za-z0-9]{30,}")
_HF_TOKEN_MASK = "hf_***REDACTED***"

#: Decoded budget for one reference clip. The profile upload path caps a
#: reference at 128 MB on disk (``api.routers.profiles``), but a lossy
#: container decodes to far more than that, and converting a reference
#: decodes it in the backend process. A clip that does not fit is refused
#: with an actionable message instead of exhausting the backend.
_MAX_REFERENCE_DECODED_BYTES = 128 * 1024 * 1024


def _mask_token(s: str) -> str:
    """Belt-and-suspenders token redaction. Used on captured stderr
    before it lands in any logger record."""
    return _HF_TOKEN_RE.sub(_HF_TOKEN_MASK, s)


def _platform_slug() -> str:
    """Return the binary slug for the current host.

    Matches the filenames committed under ``bin/`` and the matrix
    keys in the CI build job:

        darwin-arm64
        darwin-x86_64
        windows-x86_64
        linux-x86_64
        linux-aarch64
    """
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "darwin":
        if machine in ("arm64", "aarch64"):
            return "darwin-arm64"
        return "darwin-x86_64"
    if system == "windows":
        return "windows-x86_64"
    if system == "linux" and machine in ("arm64", "aarch64"):
        return "linux-aarch64"
    # Linux + everything else falls into the linux slug.
    return "linux-x86_64"


def _bin_dir() -> Path:
    """Directory of the bundled runtime and its ``checksums.sha256``.

    ``OMNIVOICE_GGUF_BIN_DIR`` when it is an absolute path, else ``bin/`` at
    the repo root (source checkouts and builds that run from ``resources/``).
    """
    raw = os.environ.get(BIN_DIR_ENV, "").strip()
    if raw and os.path.isabs(raw):
        return Path(raw)
    return _REPO_ROOT / "bin"


def _binary_path(slug: Optional[str] = None) -> Path:
    """Resolve the on-disk path for the platform binary."""
    s = slug or _platform_slug()
    name = "omnivoice-tts-" + s
    if s.startswith("windows"):
        name += ".exe"
    return _bin_dir() / name


def _generate_timeout_s() -> float:
    """Hard per-spawn timeout for the C++ binary, read from the env at call time.

    ``OMNIVOICE_GGUF_GENERATE_TIMEOUT_S`` overrides; the default sits ABOVE
    the GPU-pool generate budget (``OMNIVOICE_GENERATE_TIMEOUT_S``, 300s
    floor) on purpose — the pool guard is the real, well-diagnosed deadline,
    and this one only reaps a truly wedged C++ process. The old hardcoded
    120s killed legitimate CPU-only generates mid-synthesis (#1348).
    """
    raw = os.environ.get("OMNIVOICE_GGUF_GENERATE_TIMEOUT_S")
    if raw:
        try:
            val = float(raw)
        except ValueError:
            val = None
        # inf would disarm the wedge guard entirely; nan poisons max().
        if val is not None and math.isfinite(val):
            return max(1.0, val)
        logger.warning(
            "Ignoring invalid OMNIVOICE_GGUF_GENERATE_TIMEOUT_S=%r", raw
        )
    return 600.0


def _spawn_env() -> dict[str, str]:
    """Environment for spawning the binary, with ``bin/`` on the loader path.

    A source-built binary can be dynamically linked against the ``libggml*``
    shared libraries the build script now drops next to it; without the
    loader path the spawn dies with exit 127 — ``libggml.so.0: cannot open
    shared object file`` (#1348). Windows resolves DLLs from the exe's own
    directory already; Linux and macOS need it stated. Both variables are
    set unconditionally — each OS ignores the other's.
    """
    env = os.environ.copy()
    bin_dir = str(_binary_path().parent)
    for var in ("LD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
        prev = env.get(var)
        env[var] = bin_dir if not prev else bin_dir + os.pathsep + prev
    from .compute import apply_compute_env
    env = apply_compute_env(env)
    if _GPU_CRASHED and env.get("GGML_BACKEND", "").strip().upper() != "CPU":
        env["GGML_BACKEND"] = "CPU"
    return env


#: Shared ggml runtime libraries the build drops next to the binary. With
#: ``GGML_BACKEND_DL`` the runtime picks its CPU/Vulkan backend from these
#: at load time, so they are as much "the runtime" as the executable.
_GGML_LIB_RE = re.compile(r"^(?:lib)?ggml[\w.-]*\.(?:so(?:\.\d+)*|dylib|dll)$", re.IGNORECASE)


def _mismatched_runtime_library(bin_dir: Path, manifest: dict[str, str]) -> str | None:
    """Return the first listed ggml library whose bytes differ from the manifest.

    Every listed library that is present must match. A listed library that
    is absent belongs to another platform's build and is skipped; a present
    library the manifest does not list is logged — manifests written before
    #3042 listed only the executable, and refusing those installs would break
    working runtimes.
    """
    for name, digest in sorted(manifest.items()):
        if not _GGML_LIB_RE.match(name):
            continue
        path = bin_dir / name
        if path.is_file() and _sha256_of_file(path).lower() != digest.lower():
            return name
    unlisted = sorted(
        p.name for p in bin_dir.iterdir()
        if p.is_file() and _GGML_LIB_RE.match(p.name) and p.name not in manifest
    ) if manifest else []
    if unlisted:
        logger.warning(
            "GGUF runtime libraries not covered by bin/checksums.sha256: %s",
            ", ".join(unlisted),
        )
    return None


#: Exit statuses meaning "this CPU cannot execute an instruction in the
#: runtime": a negative signal number from subprocess on POSIX (SIGILL), the
#: shell's 128+SIGILL, and Windows STATUS_ILLEGAL_INSTRUCTION in both its
#: unsigned and signed spellings. A runtime compiled for newer CPU features
#: than the host has (#2780) fails this way on every generate.
_ILLEGAL_INSTRUCTION_EXITS = frozenset({-4, 132, 0xC000001D, 0xC000001D - (1 << 32)})

#: Binaries that hit an illegal instruction, keyed by path, valued by the
#: file identity they had then. Until the file changes (rebuilt/reinstalled),
#: the engine reports itself unavailable instead of failing every generate.
_CPU_INCOMPATIBLE: dict[str, tuple[int, int]] = {}

#: Exit codes of a native crash (access violation, stack-buffer overrun, heap
#: corruption, SIGSEGV/SIGBUS/SIGABRT as the OS or a shell reports them). The
#: illegal-instruction codes are handled earlier and are not GPU crashes.
_NATIVE_CRASH_EXITS = frozenset(
    {0xC0000005, 0xC0000409, 0xC0000374, -11, 139, -7, 135, -6, 134}
    | {c - (1 << 32) for c in (0xC0000005, 0xC0000409, 0xC0000374)}
)

#: Set for the rest of the session once a GPU run crashed natively (#4050):
#: the runtime loaded a GPU backend the driver cannot run (for example Vulkan
#: on a Pascal card), so every later request is pinned to ``GGML_BACKEND=CPU``.
_GPU_CRASHED = False


def _native_gpu_crash(returncode, env: dict[str, str]) -> bool:
    """Whether a nonzero exit is a native crash of a run that could use a GPU."""
    if returncode not in _NATIVE_CRASH_EXITS:
        return False
    chosen = env.get("GGML_BACKEND", "").strip().upper()
    if chosen == "CPU":
        return False
    if chosen:  # an explicit Vulkan<N> / CUDA<N> / Metal pin
        return True
    from .compute import binary_has_vulkan_module

    # Unset GGML_BACKEND: ggml picks a GPU itself, Metal on Apple Silicon or
    # Vulkan where the runtime ships that module.
    if sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        return True
    return binary_has_vulkan_module()


def _file_identity(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def _cpu_incompatible_reason(bin_path: Path) -> str:
    return (
        f"GGUF binary {bin_path.name} stopped with an illegal instruction: it "
        f"was built for CPU features this processor does not have. Rebuild it "
        f"with `scripts/build-omnivoice-tts.sh --platform {_platform_slug()}` "
        f"(portable x86-64 build), reinstall VoiceStudio, or use the default "
        f"in-process OmniVoice engine (Model Catalogue)."
    )


def _raise_if_illegal_instruction(bin_path: Path, returncode) -> None:
    """Record and raise a typed error when the runtime cannot run on this CPU."""
    if returncode not in _ILLEGAL_INSTRUCTION_EXITS:
        return
    identity = _file_identity(bin_path)
    if identity is not None:
        _CPU_INCOMPATIBLE[str(bin_path)] = identity
    from services.binary_preflight import InvalidBinaryError

    raise InvalidBinaryError(
        bin_path,
        "it stopped with an illegal instruction (built for CPU features this "
        "processor does not have)",
        _binary_repair_hint(),
    )


#: What the OS loader prints, or exits with, when a runtime library is missing
#: (macOS, Linux, and Windows' STATUS_DLL_NOT_FOUND).
_LOADER_FAILURE_RE = re.compile(
    r"dyld\[\d+\]: (?:Library|Symbol) not |error while loading shared libraries|"
    r"dyld: Library not loaded"
)
_DLL_NOT_FOUND_EXITS = frozenset({0xC0000135, 0xC0000135 - (1 << 32)})

#: Binaries whose libraries the OS could not find: what their folder held then,
#: and when. They are started again once the folder changed, and also after a
#: while, because the missing library can be the system's.
_LIBRARIES_MISSING: dict[str, tuple[tuple, float]] = {}
_LIBRARIES_RECHECK_S = 60.0

_LIBRARIES_MISSING_DETAIL = "it could not load the libraries that ship with it"


def _folder_identity(folder: Path) -> tuple:
    """Name, size and time of each file, so a rebuild over the same names counts."""
    try:
        with os.scandir(folder) as entries:
            files = [entry for entry in entries if entry.is_file()]
        return tuple(sorted((f.name, *(_file_identity(Path(f.path)) or ())) for f in files))
    except OSError:
        return ()


def _still_cannot_start(bin_path: Path) -> bool:
    """Whether a runtime that failed to load its libraries still does.

    Started again when its folder changed or the last failure is old, and only
    then: the status is polled. Only a start that works clears the failure.
    Call it for a verified binary, as it runs the file.
    """
    failure = _LIBRARIES_MISSING.get(str(bin_path))
    if failure is None:
        return False
    identity, failed_at = failure
    if (time.monotonic() - failed_at < _LIBRARIES_RECHECK_S
            and _folder_identity(bin_path.parent) == identity):
        return True
    try:
        proc = subprocess.run([str(bin_path), "--help"], capture_output=True, timeout=5.0,
                              check=False, env=_spawn_env(), cwd=str(bin_path.parent))
        _raise_if_libraries_missing(bin_path, proc.returncode, proc.stderr)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        _LIBRARIES_MISSING[str(bin_path)] = (_folder_identity(bin_path.parent), time.monotonic())
        return True
    _LIBRARIES_MISSING.pop(str(bin_path), None)
    return False


def _raise_if_libraries_missing(bin_path: Path, returncode, stderr) -> None:
    """Record and raise a typed error when the runtime never got to start (#5122).

    macOS ends such a process with SIGABRT, which otherwise reads as a GPU crash.
    """
    if returncode == 0:
        return
    text = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else stderr or ""
    if returncode not in _DLL_NOT_FOUND_EXITS and not _LOADER_FAILURE_RE.search(text):
        return
    _LIBRARIES_MISSING[str(bin_path)] = (_folder_identity(bin_path.parent), time.monotonic())
    # The loader's own text names folders: it goes to the log, without the home folder.
    from core.scrub import scrub_text

    logger.error("OmniVoice GGUF runtime did not start: %s",
                 _mask_token(scrub_text(text.strip()))[:600])
    from services.binary_preflight import InvalidBinaryError

    raise InvalidBinaryError(bin_path, _LIBRARIES_MISSING_DETAIL, _binary_repair_hint())


def _binary_repair_hint() -> str:
    """One actionable sentence for a broken/placeholder GGUF binary (#1172).

    Appended to every InvalidBinaryError this engine raises so the user
    always learns what to do, whether the failure surfaced from preflight
    or from the OS at exec time.
    """
    return (
        f"the bundled GGUF runtime is not usable on this machine — build it "
        f"with `scripts/build-omnivoice-tts.sh --platform {_platform_slug()}`, "
        f"reinstall VoiceStudio, or switch to the default in-process "
        f"OmniVoice engine (Model Catalogue)"
    )


def _load_quant_map() -> dict:
    """Read and validate ``quant_map.json``.

    Raises ``RuntimeError`` if the file is missing or malformed (the
    SPIKE-01 ADR requires real 40-char hex SHAs in ``_meta``; we enforce
    that here so a corrupted JSON can't sneak past the registry).
    """
    p = _PKG_DIR / "quant_map.json"
    # JSON is UTF-8 by definition. A bare open() decodes in the locale code
    # page instead, and the table's VRAM notes carry em dashes that
    # cp932/cp936/cp949/cp950 cannot decode — so on a Chinese, Japanese or
    # Korean Windows picking a quant raised UnicodeDecodeError and every
    # generation failed with an error the app could not classify.
    with p.open(encoding="utf-8") as f:
        data = json.load(f)
    meta = data.get("_meta") or {}
    if meta.get("schema_version") != 1:
        raise RuntimeError(
            f"quant_map.json schema_version != 1 (got {meta.get('schema_version')!r})"
        )
    for key in ("source_commit_sha", "runtime_commit_sha"):
        sha = meta.get(key, "")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
            raise RuntimeError(
                f"quant_map.json._meta.{key} is not a 40-char hex SHA "
                f"(got {sha!r}); ADR requires a real pin"
            )
    return data


def _walk_quant_entries(quant_map: dict):
    """Yield every ``{base, tokenizer, ...}`` entry in the quant map.

    Walks the top-level compute-class keys plus any nested entries
    under ``_extras`` (used for override-only quants like F32 that the
    auto-selector doesn't choose but the UI dropdown allows).
    """
    for key, entry in quant_map.items():
        if key == "_meta":
            continue
        if not isinstance(entry, dict):
            continue
        if "base" in entry and "tokenizer" in entry:
            yield key, entry
        if key == "_extras":
            for sub_key, sub_entry in entry.items():
                if isinstance(sub_entry, dict) and "base" in sub_entry and "tokenizer" in sub_entry:
                    yield f"_extras.{sub_key}", sub_entry


def _allowed_quant_filenames(quant_map: Optional[dict] = None) -> set[str]:
    """Return the set of valid quant filenames listed in ``quant_map.json``.

    Used by ``services.settings_store.set_quant_override`` to allow-list
    the UI override against attacker-controlled paths (T-04-05).
    Includes both compute-class auto-select entries and ``_extras``
    override-only entries (e.g. F32).
    """
    q = quant_map if quant_map is not None else _load_quant_map()
    out: set[str] = set()
    for _key, entry in _walk_quant_entries(q):
        for k in ("base", "tokenizer"):
            fn = entry.get(k)
            if isinstance(fn, str):
                out.add(fn)
    return out


#: Env pin for the quant: ``auto`` or a tag (``Q4_K_M``, ``Q8_0``, ``BF16``,
#: ``F32``), or a base filename from quant_map.json.
QUANT_ENV = "OMNIVOICE_GGUF_QUANT"


def env_quant_override() -> Optional[str]:
    """The base filename ``OMNIVOICE_GGUF_QUANT`` names, or None when unset /
    ``auto``. An unknown value is returned as-is so generation reports it
    (a typo must not silently fall back to another precision)."""
    raw = os.environ.get(QUANT_ENV, "").strip()
    if not raw or raw.lower() == "auto":
        return None
    if raw.lower().endswith(".gguf"):
        return raw
    return f"omnivoice-base-{raw.upper()}.gguf"


def _persisted_quant_override() -> Optional[str]:
    """The Settings quant override, or None (auto). Never raises — an
    unreadable settings DB must not stop generation; auto-select applies."""
    try:
        from services.settings_store import get_quant_override

        return get_quant_override()
    except Exception:  # noqa: BLE001
        logger.debug("GGUF quant override unreadable; using auto-select", exc_info=True)
        return None


def _sha256_of_file(p: Path, *, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for buf in iter(lambda: f.read(chunk), b""):
            h.update(buf)
    return h.hexdigest()


def _is_cli_readable_wav(path: Path) -> bool:
    """True when the runtime can read ``path`` as it stands.

    The bundled runtime reads WAV containers only (``omnivoice.cpp``
    ``src/wav.h``: ``read_wav_buf``), and it decodes PCM16, PCM24 and
    float32 — classic or WAVE_FORMAT_EXTENSIBLE. A RIFF/WAVE container
    is therefore not enough: a PCM8, PCM32 or mu-law clip is a RIFF/WAVE
    file the runtime rejects with "[WAV] Unsupported", so it has to be
    converted like any other reference the CLI cannot read.

    The header is parsed the way ``read_wav_buf`` parses it: the sample
    format comes from the ``fmt `` chunk, an extensible header collapses
    to its sub-format, and the ``data`` chunk is only read once a ``fmt ``
    chunk has been seen.
    """
    try:
        with path.open("rb") as handle:
            header = handle.read(12)
            if len(header) != 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return False
            audio_format = 0
            bits = 0
            channels = 0
            chunk = handle.read(8)
            while len(chunk) == 8:
                chunk_id = chunk[:4]
                size = int.from_bytes(chunk[4:8], "little")
                if chunk_id == b"fmt ":
                    body = handle.read(min(size, 40))
                    if len(body) >= 16:
                        audio_format = int.from_bytes(body[0:2], "little")
                        channels = int.from_bytes(body[2:4], "little")
                        bits = int.from_bytes(body[14:16], "little")
                        if audio_format == 0xFFFE and len(body) >= 40:
                            # WAVE_FORMAT_EXTENSIBLE collapses to its
                            # effective sample format (1 -> PCM, 3 -> float).
                            sub_format = int.from_bytes(body[24:26], "little")
                            if sub_format in (1, 3):
                                audio_format = sub_format
                    handle.seek(size - len(body), 1)
                elif chunk_id == b"data" and channels > 0:
                    return (audio_format == 1 and bits in (16, 24)) or (
                        audio_format == 3 and bits == 32
                    )
                else:
                    handle.seek(size, 1)
                if size & 1 and len(handle.read(1)) != 1:
                    # A chunk with an odd size is padded to an even one.
                    return False
                chunk = handle.read(8)
    except OSError:
        return False
    # The header ended without a data chunk the runtime can decode.
    return False


# Readable audio whose duration no probe field reports (live-recorded WebM).
_UNSIZED = 0


def _ffprobe_decoded_bytes(prompt: Path) -> Optional[int]:
    """Decoded size of a reference clip, measured with ffprobe, or None.

    ffprobe reads the container's metadata and decodes nothing, so a
    container ``libsndfile`` cannot size can still be measured before it
    is decoded. The *audio stream's* duration is preferred over the
    container's: a video whose audio track is short is a short reference.
    MediaRecorder WebM carries no stream duration, so the container's is
    the fallback. A readable stream with no duration at all returns
    ``_UNSIZED`` (0): the caller converts it and caps the *output* instead.
    """
    try:
        from services.ffmpeg_utils import find_ffprobe, local_inputs_only

        ffprobe = find_ffprobe()
        if not ffprobe:
            return None
        proc = subprocess.run(
            local_inputs_only(
                [ffprobe, "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=duration,channels,sample_rate:format=duration",
                 "-of", "json", str(prompt)],
                tool="ffprobe",
            ),
            capture_output=True, timeout=60, check=False,
            # Every spawn in this module carries the loader env
            # (tests/test_gguf_source_build_runtime_1348.py).
            env=_spawn_env(),
        )
        if proc.returncode != 0:
            return None
        payload = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        stream = (payload.get("streams") or [{}])[0]
        fmt = payload.get("format") or {}
        duration = float(stream.get("duration") or 0.0)
        if duration <= 0:
            duration = float(fmt.get("duration") or 0.0)
        channels = int(stream.get("channels") or 0)
        sample_rate = int(stream.get("sample_rate") or 0)
    except Exception:  # noqa: BLE001 — an unsized clip is a refusal
        return None
    if channels <= 0 or sample_rate <= 0:
        return None
    if duration <= 0:
        return _UNSIZED
    return int(duration * sample_rate * channels * 4)  # float32 samples


def _reference_decoded_bytes(prompt: Path) -> int:
    """Decoded size of a reference clip in bytes.

    Read from the container metadata — the audio is never decoded, so an
    oversized clip is refused before anything is allocated. ``libsndfile``
    sizes every container it can read; the ones it cannot (M4A, AAC,
    WebM) are measured with ffprobe.

    Raises :class:`ValueError` when the clip cannot be sized at all: a
    clip of unknown size is exactly what this budget exists to keep out.
    """
    try:
        import soundfile as sf

        info = sf.info(str(prompt))
        return int(info.frames) * int(info.channels) * 4  # float32 samples
    except Exception:  # noqa: BLE001 — libsndfile cannot read every container
        pass
    decoded = _ffprobe_decoded_bytes(prompt)
    if decoded is None:
        raise ValueError(
            "The voice profile's reference clip could not be read as audio. "
            "Re-upload the clip as a WAV, MP3, FLAC or OGG file."
        )
    return decoded


def _remove_quietly(path: Path) -> None:
    """Delete ``path`` without ever raising.

    A leftover temporary file is not worth failing the call over, so a
    removal failure is logged and the caller keeps its own error.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.debug("Could not remove the temporary file %s", path, exc_info=True)


_TOO_LONG = (
    "The voice profile's reference clip is too long to convert. "
    "Trim it to a shorter clip and upload it again."
)


def _decode_unsized_capped(prompt: Path) -> Path:
    """Decode a durationless clip to a temp WAV, stopping at the size cap.

    ffmpeg's ``-fs`` ends the output at the cap, so a huge stream is never
    decoded in full. Output that reaches the cap is refused rather than
    returned truncated. The caller deletes the returned file.
    """
    from services.ffmpeg_utils import find_ffmpeg, local_inputs_only

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise ValueError(
            "The voice profile's reference clip could not be read as audio. "
            "Install ffmpeg or re-upload the clip as a WAV, MP3, FLAC or OGG file."
        )
    limit = _MAX_REFERENCE_DECODED_BYTES
    fd, name = tempfile.mkstemp(prefix="omnivoice-gguf-dec-", suffix=".wav")
    os.close(fd)
    out = Path(name)
    try:
        proc = subprocess.run(
            local_inputs_only(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                 "-i", str(prompt), "-map", "0:a:0", "-f", "wav",
                 "-c:a", "pcm_f32le", "-fs", str(limit), str(out)],
                tool="ffmpeg",
            ),
            capture_output=True, timeout=120, check=False, env=_spawn_env(),
        )
        if proc.returncode != 0:
            raise ValueError(
                "The voice profile's reference clip could not be read as audio. "
                "Re-upload the clip as a WAV, MP3, FLAC or OGG file."
            )
        # ffmpeg exits successfully at -fs; never accept truncated audio.
        if out.stat().st_size >= limit:
            raise ValueError(_TOO_LONG)
    except BaseException:
        _remove_quietly(out)
        raise
    return out


def _convert_reference_to_wav(prompt: Path) -> Path:
    """Decode ``prompt`` into a temporary WAV the GGUF CLI can read.

    A voice profile keeps the reference clip in whatever container the user
    uploaded (the profile editor accepts MP3, FLAC, Ogg, ...), but the CLI's
    WAV reader only understands RIFF/WAVE — an MP3 reference killed the
    spawn with "[WAV] Not a valid WAV buffer" (#3655). Decode through the
    app's own loader (torchaudio → soundfile → ffmpeg) and write a WAV next
    to the other per-call temp files. The CLI resamples and downmixes the
    prompt itself, so the clip keeps its own rate and channel layout.
    """
    from services.audio_io import atomic_save_wav, load_audio

    decoded = _reference_decoded_bytes(prompt)
    if decoded > _MAX_REFERENCE_DECODED_BYTES:
        # The upload path caps a reference at 128 MB on disk, but a lossy
        # container decodes to far more than that — and the conversion
        # decodes it in the backend process, while the CLI would do it in
        # its own. Refuse instead of exhausting the backend.
        raise ValueError(
            "The voice profile's reference clip is too long to convert. "
            "Trim it to a shorter clip and upload it again."
        )
    source = prompt
    capped: Optional[Path] = None
    if decoded == _UNSIZED:
        # No size is knowable up front: bound the decode itself, so a big
        # durationless clip cannot exhaust memory before it is checked.
        capped = source = _decode_unsized_capped(prompt)
    try:
        wav, rate = load_audio(source)
    except ValueError:
        # The loader's own size-limit errors ("use a shorter clip") are
        # actionable as they are — do not turn them into a re-upload hint.
        raise
    except Exception as exc:  # noqa: BLE001 — any decode failure is "unreadable"
        raise ValueError(
            "The voice profile's reference clip could not be read as audio. "
            "Re-upload the clip as a WAV, MP3, FLAC or OGG file."
        ) from exc
    finally:
        if capped is not None:
            _remove_quietly(capped)
    if decoded == _UNSIZED:
        # No size was knowable up front, so the cap applies to what came out.
        size = getattr(wav, "nbytes", None)
        if size is None:
            size = int(wav.numel()) * int(wav.element_size())
        if int(size) > _MAX_REFERENCE_DECODED_BYTES:
            raise ValueError(
                "The voice profile's reference clip is too long to convert. "
                "Trim it to a shorter clip and upload it again."
            )
    fd, name = tempfile.mkstemp(prefix="omnivoice-gguf-ref-", suffix=".wav")
    os.close(fd)
    target = Path(name)
    try:
        atomic_save_wav(str(target), wav, rate)
    except BaseException:
        # BaseException so an interrupted write does not leave the temp file
        # behind either. A write failure keeps its own cause — the user
        # cannot fix it by re-uploading the clip.
        _remove_quietly(target)
        raise
    return target


def _validated_reference(ref_audio: str) -> Path:
    """Resolve a reference clip and check it against the engine's read policy.

    The prompt clip must live under a directory this app owns (voices,
    dubbing workspace or the temp dir) so a request cannot point the
    binary at arbitrary files on disk.
    """
    from core.config import DUB_DIR, VOICES_DIR

    prompt = Path(ref_audio).resolve()
    roots = [
        Path(VOICES_DIR).resolve(),
        Path(DUB_DIR).resolve(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    if not any(prompt == root or prompt.is_relative_to(root) for root in roots):
        raise FileNotFoundError(
            f"Reference audio is outside the directories this engine may read: {prompt}"
        )
    if not prompt.is_file():
        raise FileNotFoundError(f"Reference audio file does not exist: {prompt}")
    return prompt


def _automatic_entry(quant_map: dict) -> dict:
    """The quant entry the automatic compute policy selects.

    Sized on the Vulkan adapter the native runtime will open when one is
    verified (``compute.automatic_compute_class``); the conservative tier
    otherwise. An explicit override is handled by the caller.
    """
    from .compute import automatic_compute_class

    entry = quant_map.get(automatic_compute_class())
    if isinstance(entry, dict):
        return entry
    # No matching quant class — fall back.
    return quant_map.get("cpu", {"base": "", "tokenizer": ""})


def _weights_install_command(entry: dict, revision: str) -> str:
    """The pinned command that pre-installs one quant pair by hand.

    The engine downloads a missing pair itself on first generate; this
    is the fallback for a host that cannot reach Hugging Face from the
    app (it must land in the cache this app reads).
    """
    return (
        f"hf download {_HF_REPO_ID} {entry.get('base')} "
        f"{entry.get('tokenizer')} --revision {revision} "
        f"--cache-dir \"<the cache directory this app reads>\""
    )


def _weights_missing_reason(entry: dict, revision: str, exc: BaseException | None = None) -> str:
    """Actionable reason when the pinned pair is neither cached nor fetchable."""
    cause = f" ({type(exc).__name__}: {exc})" if exc is not None else ""
    return (
        f"Could not download the GGUF weights {entry.get('base')} + "
        f"{entry.get('tokenizer')}{cause}. Check the connection to "
        "huggingface.co (or set a mirror in Settings) and try again, or "
        "pre-install the pinned pair with:\n\n    "
        f"{_weights_install_command(entry, revision)}"
    )


class WeightsNotInstalled(RuntimeError):
    """No usable quant pair is cached and the caller asked not to download."""

    diagnostic_expected = True

    def __init__(self, message: str, entry: dict):
        super().__init__(message)
        self.entry = entry


# The setting that bounds the engine self-test (read by the engines router).
SELFTEST_TIMEOUT_ENV = "OMNIVOICE_SELFTEST_TIMEOUT_S"


class ChecksumManifestError(RuntimeError):
    """``bin/checksums.sha256`` exists but cannot be trusted as written."""


_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_BSD_LINE_RE = re.compile(r"SHA256 \((?P<name>.+)\) = (?P<digest>\S+)")


def _load_checksum_manifest() -> dict[str, str]:
    """Load ``bin/checksums.sha256`` if present.

    Accepts ``sha256sum`` output (``<hex>  [*]<filename>``) and the BSD
    ``SHA256 (<filename>) = <hex>`` form. File names are compared by base name.

    A missing manifest means verification was not requested — source
    checkouts never have one. A manifest that exists but cannot be read, or
    that has a malformed or conflicting line, raises
    :class:`ChecksumManifestError`: an entry that may have declared a checksum
    must never be skipped silently.
    """
    manifest = _bin_dir() / "checksums.sha256"
    out: dict[str, str] = {}
    if not manifest.is_file():
        return out
    try:
        text = manifest.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ChecksumManifestError("bin/checksums.sha256 could not be read") from exc
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        bsd = _BSD_LINE_RE.fullmatch(line)
        if bsd:
            digest, name = bsd.group("digest"), bsd.group("name")
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                raise ChecksumManifestError("bin/checksums.sha256 has a malformed line")
            digest, name = parts
            # Strip the BSD-style "*" binary marker if present.
            name = name.lstrip("*").strip()
        name = os.path.basename(name.replace("\\", "/"))
        if not name or not _SHA256_RE.fullmatch(digest):
            raise ChecksumManifestError("bin/checksums.sha256 has a malformed line")
        digest = digest.lower()
        if out.get(name, digest) != digest:
            raise ChecksumManifestError(
                f"bin/checksums.sha256 lists conflicting checksums for {name}"
            )
        out[name] = digest
    return out


def _is_macos_quarantined(p: Path) -> bool:
    """Return True if the macOS quarantine xattr is set on ``p``.

    No-op on non-Darwin platforms (returns False). Uses ``/usr/bin/xattr``
    via subprocess because the Python ``os.getxattr`` API is not present
    on macOS (it's Linux-only). Catches errors silently — if we can't tell,
    we assume the binary is usable rather than blocking on a false-positive
    quarantine flag.
    """
    if sys.platform != "darwin":
        return False
    try:
        proc = subprocess.run(
            ["/usr/bin/xattr", "-p", "com.apple.quarantine", str(p)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2,
        )
        # Exit code 0 means the xattr exists; non-zero usually means
        # "no such xattr" (the binary is fine).
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except Exception:
        return False


# ── TTSBackend subclass ─────────────────────────────────────────────────────


def _import_tts_backend():
    """Lazy-import ``services.tts_backend.TTSBackend``.

    The import has to be lazy because ``services.tts_backend`` registers
    this module in ``_LAZY_REGISTRY`` and is therefore on this module's
    import path. Pulling it eagerly would cycle through the registry.
    """
    from services.tts_backend import TTSBackend

    return TTSBackend


# A module-level class object that subclasses TTSBackend, created on
# first attribute access via __getattr__ below. This lets us register
# the class in ``_LAZY_REGISTRY`` without forcing the (heavy) `torch`
# import that ``tts_backend`` triggers transitively.
_OmniVoiceGGUFBackend_cls = None


def _make_backend_class():
    """Construct the OmniVoiceGGUFBackend class on first access."""
    global _OmniVoiceGGUFBackend_cls
    if _OmniVoiceGGUFBackend_cls is not None:
        return _OmniVoiceGGUFBackend_cls

    TTSBackend = _import_tts_backend()

    class OmniVoiceGGUFBackend(TTSBackend):
        """Hardware-adaptive GGUF wrapper for `Serveurperso/OmniVoice-GGUF`.

        Each ``generate()`` spawns the bundled ``bin/omnivoice-tts-<platform>``
        binary fresh; the binary loads the SHA-pinned quants from
        ``$HF_HUB_CACHE`` and writes a 24 kHz mono WAV to a temp path
        which we then load back into a ``torch.Tensor``. When a verified
        ``bin/tts-server-<platform>`` is bundled, a resident server keeps
        the pair loaded between requests instead (``resident.py``, #3654).

        ``compute_class`` → quant selection is driven by the native
        capacity policy in ``compute.automatic_compute_class()`` and the shipped
        ``quant_map.json`` table. The user can override the selection
        from Settings (allow-listed against the same JSON).
        """

        id = "omnivoice-gguf"
        honours_speed = False  # generate() never reads speed
        display_name = "OmniVoice (GGUF, hardware-adaptive)"
        instruct_vocabulary = "tags"
        gpu_compat = ("cuda", "vulkan", "mps", "cpu")

        # omnivoice.cpp designs a voice from --instruct / ``instructions``
        # when no reference is given, and tokenizes the same 13 inline tags
        # as the PyTorch engine (#4080).
        supports_voice_design = True
        inline_tags = OMNIVOICE_INLINE_TAGS
        phoneme_formats = OMNIVOICE_PHONEME_FORMATS
        # The CLI takes ``--steps`` (MaskGIT decode steps, default 32). The
        # resident tts-server gets ``steps`` too; the pinned commit ignores it
        # and decodes 32 (logged once, #4081). guidance_scale
        # has no flag in either, so it is still rejected with a 400 (#3654).
        supports_num_step = True
        num_step_range = (1, 64)
        supports_guidance_scale = False
        # The seed reaches the binary as --seed; the parent's torch RNG never
        # does, so /generate must forward it (#3413).
        supports_generation_seed = True
        # Every generate() spawns the external binary — allocations live in
        # that process, invisible to parent-side accelerator counters.
        runs_out_of_process = True

        # 24 kHz mono Higgs Audio v2 — same as the in-process OmniVoice.
        _SAMPLE_RATE = 24_000

        # Quick probe at startup to confirm the binary spawns at all.
        _PROBE_TIMEOUT_S = 5.0

        @classmethod
        def runtime_compute_profile(cls, caps: HostCaps) -> dict:
            """Keep budgets conservative until the native device is verified."""
            from .compute import runtime_profile
            return runtime_profile(cls, caps)

        def __init__(self, quant_override: Optional[str] = None):
            """Construct without spawning the binary.

            ``quant_override`` — if provided, force this quant filename
            (must be in ``quant_map.json``'s allow-list). If ``None`` or
            ``"auto"``, the native capacity policy + ``quant_map.json`` decide.
            """
            self._quant_override = quant_override
            self._quant_map: Optional[dict] = None
            # Resident tts-server (#3654), created on the first request that
            # can use it.
            self._resident = None
            self._resident_init = threading.Lock()
            self._resident_used = time.monotonic()

        # ── TTSBackend protocol ───────────────────────────────────────

        @classmethod
        def _binary_status(cls) -> tuple[bool, str]:
            """Verify the bundled runtime binary.

            Existence, executable-magic, SHA-256 manifest, macOS
            quarantine and the POSIX execute bit. Never raises — failures
            roll up as ``(False, reason)``.
            """
            try:
                bin_path = _binary_path()
                if not bin_path.is_file():
                    return False, (
                        f"GGUF binary missing at {bin_path.name} — "
                        f"this build does not bundle the runtime for "
                        f"{_platform_slug()}. Fall back to OmniVoice in-process."
                    )
                # #1172: a source checkout ships zero-byte placeholders in
                # bin/ (real binaries come from CI / the installer), and the
                # checksum manifest is absent there — so without this check a
                # placeholder passed as "ready", got chmod +x'd by the #437
                # self-heal below, and died at spawn time with a bare
                # "[Errno 8] Exec format error" 500. Validate BEFORE the
                # checksum/quarantine/exec-bit steps so we never bless (or
                # chmod) a file that isn't a real executable.
                from services.binary_preflight import looks_like_executable
                bin_ok, bin_why = looks_like_executable(bin_path)
                if not bin_ok:
                    return False, (
                        f"GGUF binary {bin_path.name} is not a usable "
                        f"executable: {bin_why}. Source checkouts ship "
                        f"zero-byte placeholders until a real binary is "
                        f"built — run `scripts/build-omnivoice-tts.sh "
                        f"--platform {_platform_slug()}`, reinstall "
                        f"VoiceStudio, or use the default in-process "
                        f"OmniVoice engine (Model Catalogue)."
                    )
                known_bad = _CPU_INCOMPATIBLE.get(str(bin_path))
                if known_bad is not None:
                    if _file_identity(bin_path) == known_bad:
                        return False, _cpu_incompatible_reason(bin_path)
                    _CPU_INCOMPATIBLE.pop(str(bin_path), None)  # replaced: re-check
                # Manifest-based SHA-256 verification (T-04-01).
                try:
                    manifest = _load_checksum_manifest()
                except ChecksumManifestError as exc:
                    return False, (
                        f"GGUF binary {bin_path.name} could not be verified: "
                        f"{exc}. Reinstall VoiceStudio or use the default "
                        f"in-process OmniVoice engine."
                    )
                expected = manifest.get(bin_path.name)
                if expected is not None:
                    actual = _sha256_of_file(bin_path)
                    if actual.lower() != expected.lower():
                        return False, (
                            f"GGUF binary checksum mismatch for "
                            f"{bin_path.name} — manifest says "
                            f"{expected[:12]}…, actual is {actual[:12]}…. "
                            f"Reinstall or run the bundled `xattr -cr` cleanup."
                        )
                if manifest:
                    bad_lib = _mismatched_runtime_library(bin_path.parent, manifest)
                    if bad_lib is not None:
                        return False, (
                            f"GGUF runtime library checksum mismatch for "
                            f"{bad_lib} — the runtime would load a library "
                            f"other than the one that was built. Reinstall "
                            f"VoiceStudio or rebuild with "
                            f"`scripts/build-omnivoice-tts.sh`."
                        )
                # macOS Gatekeeper quarantine detection (Pitfall 3).
                if _is_macos_quarantined(bin_path):
                    return False, (
                        f"GGUF binary {bin_path.name} is quarantined by "
                        f"macOS Gatekeeper. Run:\n\n"
                        f"    xattr -cr '/Applications/VoiceStudio.app'\n\n"
                        f"This clears the quarantine on the .app and its "
                        f"bundled binaries. See docs/install/macos.md."
                    )
                # Execute bit (issue #437). A `git clone` / zip extract on POSIX
                # can drop +x, which only surfaces at spawn time as
                # "[Errno 13] Permission denied" — and the generic synth handler
                # then mislabels it as out-of-memory. Self-heal here, AFTER the
                # SHA check has confirmed this is the right file (so we never
                # chmod a foreign binary). No-op on Windows.
                if os.name == "posix" and not os.access(bin_path, os.X_OK):
                    try:
                        bin_path.chmod(bin_path.stat().st_mode | 0o111)
                    except OSError:
                        return False, (
                            f"GGUF binary {bin_path.name} isn't executable and "
                            f"couldn't be made so — run `chmod +x {bin_path}` "
                            f"and retry."
                        )
                if _still_cannot_start(bin_path):
                    return False, (
                        f"GGUF binary {bin_path.name} did not start: "
                        f"{_LIBRARIES_MISSING_DETAIL}; {_binary_repair_hint()}."
                    )
                return True, "ready"
            except Exception as exc:
                return False, f"{type(exc).__name__}: {exc}"

        @classmethod
        def is_available(cls) -> tuple[bool, str]:
            """Verify the bundled runtime; weights are not a readiness gate.

            A missing weight pair is fetched on first generate (see
            ``_resolve_quant_paths``), so a fresh install with a working
            binary is a usable engine — the same contract as before
            #3042. Never raises — failures roll up as ``(False, reason)``
            so ``list_backends()`` can render the picker even when the
            engine is broken.
            """
            return cls._binary_status()

        @property
        def sample_rate(self) -> int:
            return self._SAMPLE_RATE

        @property
        def supported_languages(self) -> list[str]:
            # Same multilingual surface as the in-process OmniVoice —
            # the model is the same. ``omnivoice-tts --lang`` accepts
            # English, French, German, etc. mapped from ISO codes by
            # ``_iso_to_omnivoice_lang``.
            return ["multi"]

        # ── helpers ───────────────────────────────────────────────────

        def _ensure_quant_map(self) -> dict:
            if self._quant_map is None:
                self._quant_map = _load_quant_map()
            return self._quant_map

        def _select_quant_entry(self) -> dict:
            """Return the ``{base, tokenizer, rationale}`` dict for the
            quant the selected compute device should use (or the override).

            Always returns a dict — falls back to ``cpu`` if the selected
            compute class has no quant entry (defense in depth).
            """
            q = self._ensure_quant_map()

            # User override wins (allow-listed at write time in settings_store).
            override = self._explicit_override()
            if override:
                allowed = _allowed_quant_filenames(q)
                if override in allowed:
                    # Walk both top-level and _extras entries looking for
                    # a quant whose ``base`` matches the override.
                    for _key, entry in _walk_quant_entries(q):
                        if entry.get("base") == override:
                            return entry

            # The parent's GPU memory cannot prove the native adapter's capacity.
            return _automatic_entry(q)

        def _explicit_override(self) -> str | None:
            """The quant filename the user pinned, if any.

            Constructor argument > ``OMNIVOICE_GGUF_QUANT`` > the Settings
            choice. Env wins over Settings, like every engine choice, so a
            power-user pin is never silently undone by the UI. Before the
            Settings read existed the registry (which constructs this class
            without arguments) never applied a stored override at all.
            """
            if self._quant_override is not None:
                value = self._quant_override
            else:
                value = env_quant_override() or _persisted_quant_override()
            if not value or value == "auto":
                return None
            return value

        def _resolve_quant_paths(self, *, download: bool = True) -> tuple[Path, Path, dict]:
            """Return the base+tokenizer paths for this engine.

            An installed pair at the pinned revision always wins, so an
            existing installation is never re-downloaded. Only when no
            usable pair is cached — and ``download`` is true — is the
            selected pair fetched from Hugging Face (first generate):

            * an explicit quant override is strict — only that exact
              pair counts, and a missing one is reported instead of
              silently running a different precision;
            * an explicit CPU choice keeps the CPU tier's quant policy,
              so a larger cached quant is not used in its place;
            * otherwise the selected tier is used when installed, and an
              already-installed automatic pair is accepted as a fallback
              so an existing installation is never re-downloaded.

            Raises ``RuntimeError`` with the pinned install command when
            no usable pair is present and it cannot be downloaded.
            """
            q = self._ensure_quant_map()
            revision = q["_meta"]["source_commit_sha"]
            entry = self._select_quant_entry()
            override = self._explicit_override()
            if override and entry.get("base") != override:
                raise RuntimeError(
                    f"the configured GGUF quant override {override!r} names no "
                    f"known quant base file — clear the override to use the "
                    f"automatic selection"
                )
            if not entry.get("base") or not entry.get("tokenizer"):
                raise RuntimeError(
                    "quant_map.json entry missing base/tokenizer filenames; "
                    "cannot resolve quants"
                )
            from .compute import cpu_selection_explicit

            allow_fallback = not override and not cpu_selection_explicit()
            pair = resolve_installed_pair(
                q,
                entry,
                repo_id=_HF_REPO_ID,
                revision=revision,
                allow_fallback=allow_fallback,
            )
            if pair is not None:
                return pair[0], pair[1], pair[2]
            if not download:
                raise WeightsNotInstalled(_weights_missing_reason(entry, revision), entry)
            try:
                from huggingface_hub import hf_hub_download

                base_path = Path(hf_hub_download(
                    repo_id=_HF_REPO_ID, filename=entry["base"], revision=revision,
                ))
                tok_path = Path(hf_hub_download(
                    repo_id=_HF_REPO_ID, filename=entry["tokenizer"], revision=revision,
                ))
            except Exception as exc:
                raise RuntimeError(_weights_missing_reason(entry, revision, exc)) from exc
            return base_path, tok_path, entry

        @classmethod
        def probe_load(cls, *, quant: str | None = None, timeout: float = 5.0) -> None:
            """Spawn the binary with ``--help`` to confirm it loads cleanly.

            Lightweight check of the *runtime* only — it does not read
            the weight cache, does not download quants and does not run
            inference. Whether usable weights are installed is
            :meth:`is_available`'s job; the two are separate questions
            about separate files. The actual quant load is deferred to
            the first ``generate()`` call.

            Raises:
                RuntimeError — binary is unavailable, quarantined, or
                    exited non-zero on ``--help``.
                FileNotFoundError — binary missing.
                subprocess.TimeoutExpired — binary hung past ``timeout``.
            """
            # This check starts the binary itself, so an earlier failed start
            # must not answer for it. It stays on record until this one works.
            key = str(_binary_path())
            failure = _LIBRARIES_MISSING.pop(key, None)
            ok, reason = cls._binary_status()
            if failure is not None:
                _LIBRARIES_MISSING[key] = failure
            if not ok:
                raise RuntimeError(f"GGUF engine unavailable: {reason}")
            bin_path = _binary_path()
            try:
                proc = subprocess.run(
                    [str(bin_path), "--help"],
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                    env=_spawn_env(),
                    # ggml's dynamic backend loader also scans the working
                    # directory; pin it to the verified bin/ directory.
                    cwd=str(bin_path.parent),
                )
            except FileNotFoundError:
                raise
            except subprocess.TimeoutExpired:
                raise
            except OSError as exc:
                # ENOEXEC / EACCES etc. — the file exists but the OS refused
                # to exec it (#1172 class: placeholder or wrong-arch binary
                # that slipped past preflight). Typed + actionable, never a
                # bare errno.
                from services.binary_preflight import InvalidBinaryError
                raise InvalidBinaryError(
                    bin_path, f"the OS refused to execute it ({exc})",
                    _binary_repair_hint(),
                ) from exc
            _raise_if_illegal_instruction(bin_path, proc.returncode)
            _raise_if_libraries_missing(bin_path, proc.returncode, proc.stderr)
            # `--help` typically exits 0 or 1 (some CLIs use 1 to signal
            # "help shown, no work done"). Anything else is a crash, also when
            # it left a message.
            if proc.returncode not in (0, 1):
                raise RuntimeError(
                    f"GGUF binary {bin_path.name} exited "
                    f"{proc.returncode} on --help; binary may be corrupt"
                )
            _LIBRARIES_MISSING.pop(key, None)

        # ── generation ────────────────────────────────────────────────

        # The model lives in the server process, so the memory controls
        # (loaded-model list, Unload all, idle sweep) look at it through this.
        _MODEL_ATTRS = ("_resident_live",)

        @property
        def _resident_live(self):
            server = self._resident
            return server if server is not None and server.alive() else None

        def execution_evidence_loaded(self) -> bool:
            return self._resident_live is not None

        def release_if_idle(self, idle_s: float) -> bool:
            """Stop the resident server once unused for ``idle_s``; never mid-request."""
            server = self._resident_live
            if server is None or time.monotonic() - self._resident_used < idle_s:
                return False
            if not server.lock.acquire(blocking=False):
                return False
            try:
                server.stop()
            finally:
                server.lock.release()
            return True

        def unload(self) -> None:
            """Stop the resident server so its VRAM is returned. Idempotent."""
            server = self._resident
            if server is not None:
                with server.lock:
                    server.stop()
                    # A start that failed may succeed after a release.
                    server.failed_start = None
            super().unload()

        def generate(self, text: str, **kw):
            """Synthesise ``text`` on the resident server, else by running the CLI once.

            Keyword arguments understood (anything else is ignored):

            * ``ref_audio`` – path of a voice prompt clip to clone from.
            * ``ref_text`` – transcript of that clip; only used together with
              ``ref_audio`` and passed to the CLI through a temporary file.
            * ``language`` – ISO code or name; unknown values let the CLI guess.
            * ``instruct`` – free-text voice-design instruction.
            * ``duration`` – target length in seconds.
            * ``seed`` – integer seed for reproducible sampling.
            * ``denoise`` – set False to skip prompt denoising (default True).
            * ``preprocess_prompt`` – set False to feed the prompt as-is
              (default True).
            * ``chunk_duration`` / ``chunk_threshold`` – long-text chunking
              controls forwarded unchanged.

            Returns a float32 tensor shaped ``(1, n_samples)`` at the model's
            native rate. The resident ``tts-server`` (see ``resident.py``)
            serves the request when it is bundled, enabled and supports the
            controls asked for; otherwise the CLI is spawned as before.
            """
            return self._synthesize(text, kw)[0]

        def selftest_generate(self, text: str, *, timeout_s: float, **kw):
            """Bounded diagnostic synthesis for the engine self-test (#3993).

            One deadline covers the whole call and weights are never
            downloaded here. A running resident server answers the test, so
            no second model copy is loaded and it is never stopped for it;
            otherwise the per-request CLI gets only the time left and is
            killed when the budget runs out. Returns ``(audio, runtime_log)``
            where the log is this run's own output (the CLI's, or the
            resident process's since it started), never another request's.
            """
            return self._synthesize(text, kw, deadline=time.monotonic() + float(timeout_s))

        def _synthesize(self, text: str, kw: dict, *, deadline: Optional[float] = None):
            """Shared body of :meth:`generate` and :meth:`selftest_generate`.

            Returns ``(audio, runtime_log)``; the log is empty when the
            resident server answered.
            """
            import io

            import soundfile as sf
            import torch

            if kw.get("instruct"):
                from services.instruct_safety import tag_safe_instruct

                kw = {**kw, "instruct": tag_safe_instruct(kw["instruct"])}
            diagnostic = deadline is not None
            if diagnostic:
                # A timed diagnostic never starts a multi-GB download it could not finish.
                try:
                    paths = self._resolve_quant_paths(download=False)
                except WeightsNotInstalled as exc:
                    raise RuntimeError(
                        f"The GGUF weights {exc.entry.get('base')} + {exc.entry.get('tokenizer')} "
                        "are not installed yet, and Self-test never downloads them. Run one "
                        "normal generation with OmniVoice GGUF, or download the quant in "
                        "Settings > Models, then test again."
                    ) from None
            else:
                paths = self._resolve_quant_paths()
            base, tokenizer, _ = paths
            ref_audio = kw.get("ref_audio")
            ref_text = kw.get("ref_text")

            fd, out_name = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            out_path = Path(out_name)
            transcript_path: Optional[Path] = None
            converted_prompt: Optional[Path] = None
            runtime_log = ""
            # The resident server a self-test holds until its run ends.
            held = None
            try:
                if ref_audio and ref_text:
                    # A file keeps arbitrary transcript text out of argv.
                    t_fd, t_name = tempfile.mkstemp(suffix=".transcript")
                    transcript_path = Path(t_name)
                    with os.fdopen(t_fd, "w", encoding="utf-8") as handle:
                        handle.write(str(ref_text))
                # The CLI reads WAV containers of a few sample formats only,
                # so a profile reference stored as MP3/M4A/... — or as a WAV
                # the runtime cannot decode — has to be converted before it
                # is handed over (#3655). The original path is validated
                # first — the conversion reads the file.
                if ref_audio:
                    prompt = _validated_reference(ref_audio)
                    if not (ref_text or "").strip():
                        # The pinned CLI hard-requires --ref-text next to
                        # --ref-wav ("[CLI] ERROR: --ref-wav / --ref-rvq
                        # requires --ref-text <path>", exit 1), and this
                        # engine has no fallback of its own: the route's
                        # auto-transcribe is best-effort and can leave the
                        # transcript missing, while the in-process OmniVoice
                        # model transcribes or picks its own passage. Refuse
                        # with the typed error the routers translate to an
                        # owned remedy, instead of failing inside the binary
                        # as an unrecognized subprocess error.
                        from core.failure import ReferenceTranscriptRequiredError

                        raise ReferenceTranscriptRequiredError()
                    if not _is_cli_readable_wav(prompt):
                        converted_prompt = _convert_reference_to_wav(prompt)
                        ref_audio = str(converted_prompt)
                wav = None
                if diagnostic:
                    held = self._hold_resident_for_selftest(deadline)
                    if held is not None and held.alive():
                        try:
                            wav, runtime_log = self._resident_selftest(
                                held, text, kw, base=base, tokenizer=tokenizer, deadline=deadline,
                            )
                        finally:
                            # Used like any request: the idle sweep must not
                            # unload the model the test just exercised.
                            self._resident_used = time.monotonic()
                else:
                    try:
                        wav = self._resident_wav(
                            text, kw, base=base, tokenizer=tokenizer, ref_audio=ref_audio,
                            transcript=str(ref_text) if ref_audio and ref_text else None,
                        )
                    finally:
                        self._resident_used = time.monotonic()
                if wav is not None:
                    samples, _rate = sf.read(io.BytesIO(wav), dtype="float32")
                else:
                    argv = self._build_argv(
                        base=base,
                        tokenizer=tokenizer,
                        out_path=out_path,
                        ref_audio=ref_audio,
                        ref_text=str(transcript_path) if transcript_path else None,
                        language=kw.get("language"),
                        instruct=kw.get("instruct"),
                        duration=kw.get("duration"),
                        num_step=kw.get("num_step"),
                        seed=kw.get("seed"),
                        denoise=kw.get("denoise", True),
                        preprocess_prompt=kw.get("preprocess_prompt", True),
                        chunk_duration=kw.get("chunk_duration"),
                        chunk_threshold=kw.get("chunk_threshold"),
                    )
                    bound = {} if deadline is None else {
                        "timeout_s": _time_left(deadline), "timeout_env": SELFTEST_TIMEOUT_ENV,
                    }
                    runtime_log = self._run_subprocess(argv, stdin_text=text, **bound) or ""
                    samples, _rate = sf.read(str(out_path), dtype="float32")
            finally:
                if held is not None:
                    held.lock.release()
                for leftover in (out_path, transcript_path, converted_prompt):
                    if leftover is None:
                        continue
                    _remove_quietly(leftover)

            if samples.ndim > 1:
                samples = samples.mean(axis=1)
            audio = torch.from_numpy(samples.astype("float32", copy=False)).unsqueeze(0)
            return audio, runtime_log

        def _hold_resident_for_selftest(self, deadline: float):
            """Hold the resident server's lock for the whole self-test.

            ``None`` when resident mode cannot serve (off, or no verified
            ``tts-server``). Otherwise the caller owns ``server.lock`` until
            its run ends: a running server answers the test, and when none is
            running, a generation cannot start one while the self-test's CLI
            holds the model, so two copies never load at once.
            """
            from . import resident

            if not resident.resident_enabled() or not resident.server_status()[0]:
                return None
            with self._resident_init:
                if self._resident is None:
                    self._resident = resident.ResidentServer()
                server = self._resident
            if not server.lock.acquire(timeout=_time_left(deadline)):
                raise RuntimeError(_selftest_timeout_message("waiting for the resident server"))
            return server

        def _resident_selftest(self, server, text: str, kw: dict, *, base: Path,
                               tokenizer: Path, deadline: float) -> tuple[bytes, str]:
            """``(wav, log)`` from the running resident server the caller holds.

            Uses the model the user already has loaded instead of loading a
            second copy, and never starts, restarts or stops the server. A
            server still holding another quant or launched under another
            compute setting fails the test rather than testing (and naming
            the device of) the wrong runtime.
            """
            from . import resident

            if server.pair != (str(base), str(tokenizer)):
                loaded = Path(server.pair[0]).name if server.pair else "another quant"
                raise RuntimeError(
                    f"The resident server still has {loaded} loaded, but {Path(base).name} is "
                    "selected. Run one normal generation to switch it, then test again."
                )
            if server.compute != _spawn_env().get("GGML_BACKEND", ""):
                raise RuntimeError(
                    "The resident server still runs on the previous compute setting. Run one "
                    "normal generation to apply the new one, then test again."
                )
            payload = resident.speech_payload(
                text, voice=None, language=_iso_to_omnivoice_lang(kw.get("language")),
                instruct=None, seed=None,
            )
            try:
                wav = server.speak(payload, timeout=_time_left(deadline))
            except urllib.error.HTTPError as exc:
                raise RuntimeError(
                    f"GGUF resident server refused the self-test (HTTP {exc.code})"
                ) from None
            except (OSError, ValueError, http.client.HTTPException) as exc:
                if isinstance(exc, TimeoutError) or isinstance(
                    getattr(exc, "reason", None), TimeoutError
                ):
                    raise RuntimeError(_selftest_timeout_message("on the resident server")) from None
                raise RuntimeError(
                    f"GGUF resident server failed the self-test: {_mask_token(str(exc))}"
                ) from None
            return wav, server.runtime_log()

        def _resident_wav(
            self,
            text: str,
            kw: dict,
            *,
            base: Path,
            tokenizer: Path,
            ref_audio: Optional[str],
            transcript: Optional[str],
        ) -> Optional[bytes]:
            """WAV bytes from the resident server, or ``None`` for the spawn path.

            A crash gets one restart; a second failure, a server that cannot
            start, or a request the server refuses falls back to the spawn
            path and logs why. A timeout stops the server and raises: the
            request's budget is spent, so the spawn path is not retried.
            """
            from services.inference_cancellation import current_cancellation, supervise_child

            from . import resident

            if not resident.resident_enabled():
                if self._resident is not None:
                    with self._resident.lock:
                        self._resident.stop()
                return None
            ok, why = resident.server_status()
            if not ok:
                resident.log_unavailable_once(why)
                return None
            reason = resident.spawn_only_reason(kw, has_transcript=bool(transcript))
            if reason:
                logger.info("OmniVoice GGUF: per-request runtime for this request (%s)", reason)
                return None
            prompt = Path(_validated_reference(ref_audio)).read_bytes() if ref_audio else None
            with self._resident_init:
                if self._resident is None:
                    self._resident = resident.ResidentServer()
                server = self._resident
            timeout_s = _generate_timeout_s()
            with server.lock:
                for attempt in (1, 2):
                    try:
                        server.ensure(base, tokenizer)
                        voice = server.voice_for(prompt, transcript) if prompt is not None else None
                        payload = resident.speech_payload(
                            text,
                            voice=voice,
                            language=_iso_to_omnivoice_lang(kw.get("language")),
                            instruct=kw.get("instruct"),
                            seed=kw.get("seed"),
                            steps=kw.get("num_step"),
                        )
                        with supervise_child(server.process):
                            return server.speak(payload, timeout=timeout_s)
                    except resident.ResidentUnavailable as exc:
                        logger.warning(
                            "OmniVoice GGUF resident mode unavailable; using the per-request runtime: %s",
                            _mask_token(str(exc)),
                        )
                        return None
                    except urllib.error.HTTPError as exc:
                        # It answered, so it is healthy: keep it for the next request.
                        logger.warning(
                            "OmniVoice GGUF resident server refused the request (HTTP %s); "
                            "using the per-request runtime", exc.code,
                        )
                        return None
                    # IncompleteRead (a body cut off mid-WAV) is an HTTPException,
                    # not an OSError: it takes the same restart-then-spawn path.
                    except (OSError, ValueError, http.client.HTTPException) as exc:
                        server.stop()
                        scope = current_cancellation()
                        if scope is not None and scope.cancelled.is_set():
                            # Stopped on purpose: nobody is waiting for a retry.
                            raise RuntimeError("Inference request was cancelled") from None
                        if isinstance(exc, TimeoutError) or isinstance(
                            getattr(exc, "reason", None), TimeoutError
                        ):
                            raise RuntimeError(
                                f"GGUF resident server timed out after {timeout_s:.0f}s and was "
                                f"stopped (raise OMNIVOICE_GGUF_GENERATE_TIMEOUT_S if this host "
                                f"is genuinely that slow)"
                            ) from None
                        if attempt == 1:
                            logger.warning(
                                "OmniVoice GGUF resident server failed (%s); restarting it once",
                                _mask_token(str(exc)),
                            )
                            continue
                        logger.warning(
                            "OmniVoice GGUF resident server failed again after a restart (%s); "
                            "using the per-request runtime", _mask_token(str(exc)),
                        )
            return None

        def _build_argv(
            self,
            *,
            base: Path,
            tokenizer: Path,
            out_path: Path,
            ref_audio: Optional[str],
            ref_text: Optional[str],
            language: Optional[str],
            instruct: Optional[str] = None,
            duration: Optional[float] = None,
            num_step: Optional[int] = None,
            seed: Optional[int] = None,
            denoise: bool = True,
            preprocess_prompt: bool = True,
            chunk_duration: Optional[float] = None,
            chunk_threshold: Optional[float] = None,
        ) -> list[str]:
            """Assemble the CLI argument list; ``ref_text`` is a staged file path.

            The prompt clip must live under a directory this app owns (voices,
            dubbing workspace or the temp dir) so a request cannot point the
            binary at arbitrary files on disk.
            """
            argv = [
                str(_binary_path()),
                "--model", str(base),
                "--codec", str(tokenizer),
                "-o", str(out_path),
            ]
            lang = _iso_to_omnivoice_lang(language)
            if lang:
                argv += ["--lang", lang]
            if isinstance(instruct, str) and instruct:
                argv += ["--instruct", instruct]
            if duration is not None:
                argv += ["--duration", str(float(duration))]
            if num_step is not None:
                argv += ["--steps", str(int(num_step))]
            if seed is not None:
                argv += ["--seed", str(int(seed))]
            if chunk_duration is not None:
                argv += ["--chunk-duration", str(float(chunk_duration))]
            if chunk_threshold is not None:
                argv += ["--chunk-threshold", str(float(chunk_threshold))]
            if denoise is False:
                argv.append("--no-denoise")
            if preprocess_prompt is False:
                argv.append("--no-preprocess-prompt")

            if ref_audio:
                # Two-stage validation (defense in depth) — see
                # :func:`_validated_reference`.
                prompt = _validated_reference(ref_audio)
                argv += ["--ref-wav", str(prompt)]
                if ref_text:
                    argv += ["--ref-text", str(ref_text)]
            return argv

        def _run_subprocess(
            self,
            argv: list[str],
            *,
            stdin_text: str,
            timeout_s: float | None = None,
            timeout_env: str = "OMNIVOICE_GGUF_GENERATE_TIMEOUT_S",
        ) -> str:
            """Spawn the binary, feed ``stdin_text``, enforce timeout.

            Never uses ``shell=True``. Stderr is captured and HF-token-redacted
            before being logged at warning level. ``timeout_s`` overrides the
            generate timeout and ``timeout_env`` names the setting that
            raises it. Returns this run's stdout and stderr.
            """
            # #1172 class: validate the binary immediately before exec (the
            # engine may have been selected explicitly, bypassing
            # is_available; or the file changed since the last probe). A
            # placeholder/corrupt binary raises the typed, actionable
            # InvalidBinaryError instead of "[Errno 8] Exec format error".
            from services.binary_preflight import (
                InvalidBinaryError,
                validate_executable,
            )
            from services.inference_cancellation import (
                current_cancellation,
                run_cancellable,
            )

            validate_executable(Path(argv[0]), hint=_binary_repair_hint())
            # A limit the user or caller set is exact. The built-in one only
            # reaps a dead process, so a working one may outlast it.
            extend = timeout_s is None and not os.environ.get(timeout_env)
            if timeout_s is None:
                timeout_s = _generate_timeout_s()
            started = time.monotonic()
            scope = current_cancellation()

            def _spawn(env, budget=None):
                if scope is not None:
                    return run_cancellable(
                        scope,
                        argv,
                        input=stdin_text,
                        timeout=timeout_s if budget is None else budget,
                        extend_while_busy=extend,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        env=env,
                        cwd=str(_binary_path().parent),
                    )
                return subprocess.run(
                    argv,
                    input=stdin_text,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                    timeout=timeout_s if budget is None else budget,
                    check=False,
                    env=env,
                    # See probe_load: keep ggml's backend scan inside bin/.
                    cwd=str(_binary_path().parent),
                )

            try:
                env = _spawn_env()
                proc = _spawn(env)
                _raise_if_libraries_missing(Path(argv[0]), proc.returncode, proc.stderr)
                if _native_gpu_crash(proc.returncode, env):
                    # The GPU backend crashed the process (#4050, Vulkan on a
                    # GTX 1080). Retry this request on the CPU and keep every
                    # later one there; any other failure is reported as-is.
                    global _GPU_CRASHED
                    _GPU_CRASHED = True
                    logger.warning(
                        "OmniVoice GGUF: the GPU backend crashed (exit %s); retrying on "
                        "the CPU and using the CPU for the rest of this session. Set "
                        "OMNIVOICE_GGUF_BACKEND=cpu to skip the GPU on every start. "
                        "Runtime output: %s",
                        proc.returncode,
                        _mask_token((proc.stderr or "").strip()[-600:]) or "<no stderr>",
                    )
                    env = _spawn_env()
                    # The retry only gets what is left of the original deadline.
                    left = timeout_s if extend else timeout_s - (time.monotonic() - started)
                    if left <= 0:
                        raise subprocess.TimeoutExpired(argv, timeout_s)
                    proc = _spawn(env, left)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    f"GGUF subprocess timed out after "
                    f"{timeout_s:.0f}s (T-04-06; raise "
                    f"{timeout_env} if this host is "
                    f"genuinely that slow)"
                ) from exc
            except OSError as exc:
                raise InvalidBinaryError(
                    argv[0], f"the OS refused to execute it ({exc})",
                    _binary_repair_hint(),
                ) from exc

            _raise_if_illegal_instruction(Path(argv[0]), proc.returncode)
            if proc.returncode != 0:
                stderr = _mask_token(proc.stderr or "")
                raise RuntimeError(
                    f"GGUF subprocess exited {proc.returncode}: "
                    f"{stderr.strip() or '<no stderr>'}"
                )
            # On success the binary may still write progress/info to
            # stderr — log at info, redacted.
            runtime_log = "\n".join(
                part.strip()
                for part in (getattr(proc, "stdout", None), proc.stderr)
                if part and part.strip()
            )
            if proc.stderr:
                logger.info("[omnivoice-gguf] %s", _mask_token(proc.stderr.strip()))
            return runtime_log

    _OmniVoiceGGUFBackend_cls = OmniVoiceGGUFBackend
    return _OmniVoiceGGUFBackend_cls


def _time_left(deadline: Optional[float]) -> Optional[float]:
    """Seconds left before ``deadline``; ``None`` keeps the default timeout.

    Raises when the budget is already spent, so no process is started.
    """
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise RuntimeError(_selftest_timeout_message("before synthesis started"))
    return left


def _selftest_timeout_message(where: str) -> str:
    return (
        f"GGUF self-test ran out of time {where} (raise {SELFTEST_TIMEOUT_ENV} "
        f"if this host is genuinely that slow)"
    )


def _iso_to_omnivoice_lang(code: Optional[str]) -> Optional[str]:
    """Map ISO-639 codes (and a few aliases) to omnivoice-tts language labels.

    ``omnivoice-tts`` expects names like ``English``, ``French``, etc.
    per the README example. Anything we don't recognize is dropped (the
    binary will auto-detect from the prompt).
    """
    if not code:
        return None
    c = code.strip().lower()
    if c in ("auto", "multi", ""):
        return None
    # App picker labels/tags ("Arabic", "ar", "Chinese (Simplified)") are not
    # in the pinned resolver's table; send the canonical ID it does accept
    # instead of an unknown label that silently drops to language-agnostic.
    from omnivoice.utils.lang_map import APP_LANGUAGE_IDS, APP_LANGUAGE_NAMES

    alias = APP_LANGUAGE_NAMES.get(c) or APP_LANGUAGE_IDS.get(c)
    if alias:
        return alias
    if c in _ISO_TO_OV:
        return _ISO_TO_OV[c]
    # Already a valid OmniVoice id ("ht", "ug"): pass through, never title-case.
    from omnivoice.utils.lang_map import LANG_IDS

    if c in LANG_IDS:
        return c
    return c.capitalize()


_ISO_TO_OV = {
    "en": "English",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "ar": "Arabic",
    "ru": "Russian",
}


def __getattr__(name: str):
    """Lazy-construct the backend class on first access.

    Mirrors the pattern used by ``backend/engines/indextts/__init__.py`` —
    keeps ``import engines.omnivoice_gguf.backend`` cheap (no torch /
    huggingface_hub pulled at import) while still supporting
    ``from .backend import OmniVoiceGGUFBackend``.
    """
    if name == "OmniVoiceGGUFBackend":
        return _make_backend_class()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── module-level default-engine resolver (GGUF-05) ──────────────────────────


def select_default_engine() -> str:
    """Return the engine id for the default cloning engine on this host.

    Returns ``"omnivoice-gguf"`` when:
        * the binary is present, checksum matches, not Gatekeeper-quarantined
        * ``probe_load`` succeeds (binary actually executes)

    Returns ``"omnivoice"`` (the existing in-process default) on any
    failure. The fallback is deliberately silent — a user who hits this
    code path still gets a working cloning engine; the failure surfaces
    in the Model Catalogue Compatibility Matrix (Plan 02-04) so the
    user can investigate if they care to.
    """
    cls = _make_backend_class()
    try:
        ok, reason = cls.is_available()
        if not ok:
            logger.info(
                "GGUF default-engine probe: not available (%s); falling back",
                reason,
            )
            return "omnivoice"
        cls.probe_load(timeout=cls._PROBE_TIMEOUT_S)
        return "omnivoice-gguf"
    except (RuntimeError, FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning(
            "GGUF default-engine probe failed; falling back to in-process: %s", exc,
        )
        return "omnivoice"
    except Exception:
        # Last-resort net so a bug in the probe can never block app start.
        logger.exception(
            "GGUF default-engine probe raised unexpectedly; falling back"
        )
        return "omnivoice"


__all__ = [
    "OmniVoiceGGUFBackend",  # noqa: F822 - built on first access by __getattr__ above
    "select_default_engine",
    "BACKEND_ENV", "DEVICE_ENV",
    "_allowed_quant_filenames", "_load_quant_map",
    "_platform_slug", "_binary_path",
]
