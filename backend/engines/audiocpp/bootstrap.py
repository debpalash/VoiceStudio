"""audio.cpp binary probe + model resolution.

audio.cpp (0xShug0/audio.cpp) is a pure-C++ ggml inference engine with
prebuilt release binaries — no Python venv, no ``transformers`` pin, so
none of the dependency-isolation machinery in ``engines._venv_probe`` or
``services.subprocess_backend`` applies. The parent instead:

1. locates a user-installed ``audiocpp_server`` (env var, user dir, or this
   package's ``bin/``), and
2. resolves an explicitly installed GGUF model file from a direct path or
   the shared Hugging Face cache.

Probe order for the server binary (existing installs win, zero migration):

    1. ``${OMNIVOICE_AUDIOCPP_BIN}`` — absolute path to the binary itself.
    2. ``${OMNIVOICE_AUDIOCPP_DIR}/audiocpp_server[.exe]`` — a user-managed
       install dir (e.g. an extracted release zip, or a self-built tree).
    3. The app-managed runtime for the pinned :data:`VERSION`.
    4. ``backend/engines/audiocpp/bin/audiocpp_server[.exe]`` — an explicitly
       installed local copy.
    5. An app-managed runtime from an earlier pin (:data:`LEGACY_VERSIONS`),
       so a version bump never disables a working engine before the user
       installs the new runtime.

``is_installed()`` is a cheap file-existence check — no spawn, no network.
VoiceStudio never downloads executable code for this engine.
"""
from __future__ import annotations

import errno
import logging
import os
import uuid
import platform
import subprocess  # nosec B404 -- fixed argv probes a user-selected executable
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path

logger = logging.getLogger("omnivoice.audiocpp.bootstrap")

#: Pinned audio.cpp release. BreezeTTS-2 support landed in 0.7.2 and
#: Sortformer v2.1 streaming in 0.7.4; 0.9.3 added the Fish Audio Drama 3
#: family (#3129). The ``breeze_tts``, ``dots_tts`` and ``sortformer_diar``
#: resource layouts are unchanged since 0.7.4, so GGUFs installed for the
#: earlier pin keep loading without a re-download.
VERSION = "v0.9.7"

#: Earlier pins whose app-managed runtime stays usable as a fallback until the
#: user installs :data:`VERSION`. Newest first.
LEGACY_VERSIONS: tuple[str, ...] = ("v0.9.4", "v0.7.4")

#: Legacy pins that predate the ``fish_drama3`` family (added in v0.9.3).
PRE_DRAMA3_VERSIONS: tuple[str, ...] = ("v0.7.4",)

#: GitHub repo serving the prebuilt binaries.
GH_REPO = "0xShug0/audio.cpp"

#: HuggingFace repo serving the GGUF model packages (not gated).
HF_MODEL_REPO = "audio-cpp/audio.cpp-gguf"

# Immutable repository revision used for the Breeze-TTS-2 package.
# Pinning prevents a later upstream file replacement from silently changing
# the model exercised by this backend.
HF_MODEL_REVISION = "dc6fecccc2b0c6bdda0a8b2f38fa61394fee0b9c"

#: Community GGUF repo serving self-contained Fish Audio Drama 3 packages (#3129).
DRAMA3_HF_MODEL_REPO = "Jmica/Drama-3-GGUF"

#: Pinned immutable revision for the Drama 3 GGUF package (#3129).
DRAMA3_HF_MODEL_REVISION = "060acc8e5d9e5d16baf647c775dfe1a1438f5f35"

#: Model id used in the generated ``server.json`` and in speech requests.
MODEL_ID = "breeze-tts-2"

#: audio.cpp family name for BreezeTTS 2 (``--family`` / server ``family``).
FAMILY = "breeze_tts"

#: GGUF package directory inside :data:`HF_MODEL_REPO`.
PACKAGE_DIR = "Breeze-TTS-2-GGUF"

#: Default package (Q8_0, the upstream-recommended GGUF). ``bf16`` is
#: available via ``OMNIVOICE_AUDIOCPP_PACKAGE``.
DEFAULT_PACKAGE = "breeze-tts-2-q8_0.gguf"

#: Env var pointing directly at the ``audiocpp_server`` binary.
BIN_ENV = "OMNIVOICE_AUDIOCPP_BIN"

#: Env var pointing at a directory containing ``audiocpp_server``.
DIR_ENV = "OMNIVOICE_AUDIOCPP_DIR"

#: Env var overriding the GGUF package filename (e.g. the bf16 package).
PACKAGE_ENV = "OMNIVOICE_AUDIOCPP_PACKAGE"

#: Optional advanced overrides for a binary that exposes several runtimes or
#: devices. Device indices are local to the selected backend registry.
BACKEND_ENV = "OMNIVOICE_AUDIOCPP_BACKEND"
DEVICE_ENV = "OMNIVOICE_AUDIOCPP_DEVICE"

#: Env var overriding the loopback port the managed server binds.
PORT_ENV = "OMNIVOICE_AUDIOCPP_PORT"

#: Default loopback port. High and engine-specific to avoid clashing with
#: the app itself or a user-run ``audiocpp_server`` (default 8080).
DEFAULT_PORT = 17860

@dataclass(frozen=True)
class ModelPackage:
    """One pinned package with its own loopback port and server.json directory."""

    family: str
    model_id: str
    package_dir: str
    default_package: str
    label: str
    default_port: int
    package_env: str
    port_env: str
    model_env: str
    workdir: str
    repo_id: str = HF_MODEL_REPO
    revision: str = HF_MODEL_REVISION
    min_vram_gb: float = 6.0
    expected_bytes: int | None = None


#: Breeze-TTS-2 — the original package. Its constants stay as above so
#: existing installs, env overrides and settings keep working unchanged.
BREEZE = ModelPackage(
    family=FAMILY,
    model_id=MODEL_ID,
    package_dir=PACKAGE_DIR,
    default_package=DEFAULT_PACKAGE,
    label="Breeze-TTS-2",
    default_port=DEFAULT_PORT,
    package_env=PACKAGE_ENV,
    port_env=PORT_ENV,
    model_env="OMNIVOICE_AUDIOCPP_MODEL",
    workdir="audiocpp",
)

#: dots.tts SOAR (Apache-2.0, multilingual voice cloning). The runtime ships
#: the ``dots_tts`` family since v0.7.4, and the pinned repository revision
#: holds the matching Q8_0 package (#2665).
DOTS = ModelPackage(
    family="dots_tts",
    model_id="dots-tts-soar",
    package_dir="DotTTS-SOAR-GGUF",
    default_package="dots-tts-soar-q8_0.gguf",
    label="dots.tts",
    default_port=DEFAULT_PORT + 1,
    package_env="OMNIVOICE_AUDIOCPP_DOTS_PACKAGE",
    port_env="OMNIVOICE_AUDIOCPP_DOTS_PORT",
    model_env="OMNIVOICE_AUDIOCPP_DOTS_MODEL",
    workdir="audiocpp-dots",
)

#: Fish Audio Drama 3 (35B-A3B MoE, multilingual, inline/scoped direction tags).
#: Requires audio.cpp >= v0.9.3. Keep the original Q3_K_S default for unknown
#: devices. The v0.9.7 routing policy lives in drama3.py (#4841).
DRAMA3 = ModelPackage(
    family="fish_drama3",
    model_id="drama-3",
    package_dir="",
    default_package="drama-3-backbone-8bit-experts-Q3_K_S.gguf",
    label="Drama 3",
    default_port=DEFAULT_PORT + 2,
    package_env="OMNIVOICE_AUDIOCPP_DRAMA3_PACKAGE",
    port_env="OMNIVOICE_AUDIOCPP_DRAMA3_PORT",
    model_env="OMNIVOICE_AUDIOCPP_DRAMA3_MODEL",
    workdir="audiocpp-drama3",
    repo_id=DRAMA3_HF_MODEL_REPO,
    revision=DRAMA3_HF_MODEL_REVISION,
    min_vram_gb=20.0,
)


#: This package's owned binary dir (probe 3).
_PKG_BIN_DIR: Path = Path(__file__).parent / "bin"

# Recommended (asset filename, sha256) per platform slug, from the digests
# GitHub publishes for the v0.9.7 release assets. Windows and Linux use the
# vendor-neutral Vulkan build, which also exposes the native CPU backend. Both use
# the portable build, which picks the processor's instructions as it starts. The
# plain Linux one dies with an illegal instruction on some processors (checked: an
# Intel i9-13900HX, v0.9.4 and v0.9.7). The plain Windows one needs AVX2, and
# without vulkan-1.dll (no graphics driver) Windows does not start it at all; the
# portable one loads Vulkan only when it is there.
# Upstream publishes the macOS builds under the Metal package name. No
# linux-aarch64 prebuilt exists in v0.9.7.
_ASSETS: dict[str, tuple[str, str]] = {
    "windows-x64": (
        "audio-v0.9.7-bin-windows-x64-vulkan-portable.zip",
        "8adbafdc9156f6ed5b5e2d15c9e4ece773f5b21a532ff3e28f106b5e5222ae36",
    ),
    "linux-x64": (
        "audio-v0.9.7-bin-ubuntu-x64-vulkan-portable.tar.gz",
        "31b238ae41289fd72829fd0bf83c0813eef9e4ba99dcb407baf64161875eb91a",
    ),
    "darwin-arm64": (
        "audio-v0.9.7-bin-macos-arm64-metal.tar.gz",
        "10a56675e169c68a3c61fbf87d9243e3cb549352e74babc919cdf93ab86f215f",
    ),
    "darwin-x64": (
        "audio-v0.9.7-bin-macos-x64-metal.tar.gz",
        "0f9a802e43ac100f62704e50858c2d1373b4e7d4803c0f1f7cbdc3485ae3779c",
    ),
}
_ASSET_SIZES = {
    "windows-x64": 55_515_226,
    "linux-x64": 87_567_326,
    "darwin-arm64": 42_090_031,
    "darwin-x64": 44_567_786,
}

#: Binary filename per platform.
_BINARY_NAMES = {"windows-x64": "audiocpp_server.exe"}

_REGISTRY_BACKENDS = {
    "CPU": "cpu",
    "CUDA": "cuda",
    "MUSA": "cuda",
    "HIP": "hip",
    "ROCm": "hip",
    "Vulkan": "vulkan",
    "Metal": "metal",
    "MTL": "metal",
}
_BACKEND_ALIASES = {
    "cpu": "cpu",
    "cuda": "cuda",
    "hip": "hip",
    "rocm": "hip",
    "vulkan": "vulkan",
    "metal": "metal",
}


@dataclass(frozen=True)
class AudioCPPDevice:
    """One immutable device from audio.cpp's backend-local registry."""

    registry: str
    backend: str
    index: int
    name: str
    kind: str
    target: str
    hardware_family: str


@dataclass(frozen=True)
class AudioCPPSelection:
    """The runtime/device chosen for the next managed server."""

    device: AudioCPPDevice
    fallback_reason: str | None = None
    verified_vram_gb: float = 0.0
    #: The devices could not be listed, so this is a stand-in and may improve.
    provisional: bool = False


@dataclass(frozen=True)
class _ProbeOutcome:
    devices: tuple[AudioCPPDevice, ...] = ()
    error: str | None = None
    #: When a slow start may be tried again; other failures stay until a change.
    retry_at: float | None = None


def _cpu_probe_fallback(error: RuntimeError) -> AudioCPPSelection:
    """A usable automatic fallback when native device discovery fails."""
    return AudioCPPSelection(
        AudioCPPDevice(
            registry="CPU",
            backend="cpu",
            index=0,
            name="Host CPU",
            kind="CPU",
            target="cpu",
            hardware_family="cpu",
        ),
        f"{error}; running on CPU",
        provisional=True,
    )


def _vulkan_hardware_family(name: str) -> str:
    low = name.casefold()
    if any(token in low for token in ("nvidia", "geforce", "quadro", "tesla")):
        return "cuda"
    if any(token in low for token in ("amd", "radeon")):
        return "rocm"
    if any(token in low for token in ("intel", "arc ")):
        return "xpu"
    return "vulkan"


def _device_families(registry: str, name: str, kind: str) -> tuple[str, str]:
    # Software adapters such as Vulkan llvmpipe may be listed by a GPU
    # registry but still execute on the CPU. Keep their runtime backend for
    # explicit overrides while reporting and routing them as CPU work.
    if kind == "CPU":
        return "cpu", "cpu"
    if registry in {"CUDA", "MUSA"}:
        return "cuda", "cuda"
    if registry in {"HIP", "ROCm"}:
        return "rocm", "rocm"
    if registry in {"Metal", "MTL"}:
        return "mps", "mps"
    if registry == "Vulkan":
        return "vulkan", _vulkan_hardware_family(name)
    return "cpu", "cpu"


def parse_device_list(output: str) -> tuple[AudioCPPDevice, ...]:
    """Parse the stable stdout contract of ``--list-devices``.

    Backend diagnostics are emitted on stderr and deliberately never enter
    this parser. Unknown future registries are ignored; malformed entries for
    a registry we understand fail closed instead of selecting the wrong GPU.
    """
    devices: list[AudioCPPDevice] = []
    seen: set[tuple[str, int]] = set()
    for raw in str(output or "").splitlines():
        line = raw.strip()
        registry, colon, detail = line.partition(":")
        if not colon or registry not in _REGISTRY_BACKENDS:
            continue
        index_text, space, remainder = detail.strip().partition(" ")
        if not space or not index_text.isascii() or not index_text.isdecimal():
            raise RuntimeError(
                f"malformed audio.cpp {registry} device entry"
            )
        index = int(index_text)
        remainder = remainder.strip()
        kind_start = remainder.rfind("[")
        if kind_start < 0 or not remainder.endswith("]"):
            raise RuntimeError(
                f"malformed audio.cpp {registry} device entry"
            )
        name_field = remainder[:kind_start].strip()
        if name_field:
            if len(name_field) < 2 or name_field[0] != '"' or name_field[-1] != '"':
                raise RuntimeError(
                    f"malformed audio.cpp {registry} device entry"
                )
            name = name_field[1:-1]
        else:
            name = ""
        kind = remainder[kind_start + 1:-1].strip().upper()
        if kind not in {"CPU", "GPU", "IGPU", "ACCEL", "META"}:
            raise RuntimeError("unknown audio.cpp device kind")
        # Registry aliases such as HIP/ROCm share one backend-local index
        # namespace and therefore cannot safely describe different devices.
        key = (_REGISTRY_BACKENDS[registry], index)
        if key in seen:
            raise RuntimeError(
                f"duplicate audio.cpp device entry: {registry}:{index}"
            )
        seen.add(key)
        target, hardware_family = _device_families(registry, name, kind)
        devices.append(AudioCPPDevice(
            registry=registry,
            backend=_REGISTRY_BACKENDS[registry],
            index=index,
            name=name,
            kind=kind,
            target=target,
            hardware_family=hardware_family,
        ))
    if not devices:
        raise RuntimeError("audio.cpp reported no recognized compute devices")
    return tuple(devices)


def _platform_slug() -> str:
    system = sys.platform
    machine = platform.machine().lower()
    if system == "win32":
        return "windows-x64"
    if system == "darwin":
        return "darwin-arm64" if machine in ("arm64", "aarch64") else "darwin-x64"
    if machine in ("x86_64", "amd64"):
        return "linux-x64"
    return f"linux-{machine}"


def binary_name(slug: str | None = None) -> str:
    """``audiocpp_server`` filename for ``slug`` (``.exe`` on Windows)."""
    return _BINARY_NAMES.get(slug or _platform_slug(), "audiocpp_server")


def _probe_paths() -> list[Path]:
    out: list[Path] = []
    direct = os.environ.get(BIN_ENV, "").strip()
    if direct:
        out.append(Path(direct))
    user_dir = os.environ.get(DIR_ENV, "").strip()
    if user_dir:
        out.append(Path(user_dir) / binary_name())
    out.append(managed_runtime_dir() / binary_name())
    out.append(_PKG_BIN_DIR / binary_name())
    out.extend(path / binary_name() for path in legacy_runtime_dirs())
    return out


def platform_slug() -> str:
    """Stable release-platform key used by the managed runtime installer."""
    return _platform_slug()


def _managed_dir(version: str) -> Path:
    from core.config import get_engines_dir

    return Path(get_engines_dir()) / "audio-cpp" / version.lstrip("v") / _platform_slug()


def managed_runtime_dir() -> Path:
    """Update-surviving location for the checksummed app-managed runtime."""
    return _managed_dir(VERSION)


def legacy_runtime_dirs() -> list[Path]:
    """App-managed runtimes installed for an earlier pin, newest first."""
    return [_managed_dir(version) for version in LEGACY_VERSIONS]


def legacy_runtime_version(binary: Path) -> str | None:
    """The earlier pin ``binary`` belongs to, or None for any other runtime."""
    try:
        resolved = binary.resolve()
        for version, folder in zip(LEGACY_VERSIONS, legacy_runtime_dirs()):
            if resolved == (folder / binary_name()).resolve():
                return version
    except OSError:
        return None
    return None


def is_installed() -> bool:
    """Cheap precedence-aware check for a usable server binary."""
    try:
        resolve_server_binary()
    except RuntimeError:
        return False
    return True


def resolve_server_binary() -> Path:
    """Resolve the ``audiocpp_server`` binary. Raises ``RuntimeError`` with
    install instructions when none is found."""
    for cand in _probe_paths():
        if cand.is_file():
            if os.name == "nt" or os.access(cand, os.X_OK):
                return cand
            raise RuntimeError(
                "audiocpp_server is not executable. Run `chmod +x "
                "audiocpp_server` on the configured binary, then restart "
                "VoiceStudio. See docs/engines/audio-cpp.md."
            )
    slug = _platform_slug()
    asset = _ASSETS.get(slug)
    if asset is None:
        raise RuntimeError(
            f"audio.cpp ships no prebuilt binary for this platform ({slug}). "
            "Build from https://github.com/0xShug0/audio.cpp and set "
            f"{BIN_ENV} to your audiocpp_server binary. See "
            "docs/engines/audio-cpp.md."
        )
    raise RuntimeError(
        "audiocpp_server not found. Download "
        f"https://github.com/{GH_REPO}/releases/download/{VERSION}/{asset[0]} "
        f"(SHA-256 {asset[1]}), verify and extract it, and set {BIN_ENV} to the "
        "audiocpp_server binary (or "
        f"{DIR_ENV} to its directory). See docs/engines/audio-cpp.md."
    )


#: The first start can take this long: the system scans a new program, and a GPU
#: driver may prepare itself (16 seconds on one Mac).
PROBE_SECONDS = 30
_PROBE_RETRY_SECONDS = 300
_probe_lock = threading.Lock()
_outcomes: dict[str, _ProbeOutcome] = {}
_probing_again: set[str] = set()


def _probe_device_outcome(binary: str) -> _ProbeOutcome:
    try:
        proc = subprocess.run(  # nosec B603 -- executable is the resolved engine binary
            [binary, "--list-devices"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _ProbeOutcome(
            error=f"audiocpp_server device discovery timed out after {PROBE_SECONDS} seconds",
            retry_at=time.monotonic() + _PROBE_RETRY_SECONDS,
        )
    except OSError as exc:
        return _ProbeOutcome(
            error=(
                "audiocpp_server device discovery could not start: "
                f"{type(exc).__name__}"
            )
        )
    if proc.returncode != 0:
        return _ProbeOutcome(
            error=(
                "audiocpp_server device discovery failed "
                f"(code {proc.returncode}). Check the audio.cpp server log "
                "for details."
            )
        )
    try:
        return _ProbeOutcome(devices=parse_device_list(proc.stdout))
    except RuntimeError as exc:
        return _ProbeOutcome(error=str(exc))


def _probe_again(binary: str, timed_out: _ProbeOutcome) -> None:
    outcome = _probe_device_outcome(binary)
    with _probe_lock:
        _probing_again.discard(binary)
        # An install may have replaced the runtime in the meantime.
        if _outcomes.get(binary) is timed_out:
            _outcomes[binary] = outcome


def _probe_devices(binary: str) -> tuple[AudioCPPDevice, ...]:
    # One at a time: several screens ask at once, and each start slows the others.
    with _probe_lock:
        outcome = _outcomes.get(binary)
        if outcome is None:
            outcome = _outcomes[binary] = _probe_device_outcome(binary)
        elif (outcome.retry_at is not None and time.monotonic() >= outcome.retry_at
              and binary not in _probing_again):
            # Remembering a timeout would keep the engine off the GPU until a
            # restart. In the background: speech on the CPU goes on meanwhile.
            _probing_again.add(binary)
            threading.Thread(
                target=_probe_again, args=(binary, outcome), name="audiocpp-probe", daemon=True
            ).start()
    if outcome.error:
        raise RuntimeError(outcome.error)
    return outcome.devices


def probe_devices() -> tuple[AudioCPPDevice, ...]:
    """Return the installed binary's devices without loading a model."""
    return _probe_devices(str(resolve_server_binary()))


def _priority(device: AudioCPPDevice) -> tuple[int, int]:
    if device.kind == "META":
        # Tensor-parallel meta devices are valid explicit targets, but their
        # resource footprint is not safe to choose implicitly over CPU.
        rank = 8
    elif device.backend != "cpu" and device.kind == "CPU":
        # Native CPU is the predictable fallback. Software adapters remain
        # available to an explicit backend override but never win auto mode.
        rank = 7
    elif device.backend == "cuda":
        rank = 0
    elif device.backend == "hip":
        rank = 1
    elif device.backend == "metal":
        rank = 2
    elif device.backend == "vulkan" and device.kind == "GPU":
        rank = 3
    elif device.backend == "vulkan" and device.kind in {"IGPU", "ACCEL"}:
        rank = 4
    elif device.backend == "cpu":
        rank = 6
    else:
        rank = 5
    return rank, device.index


def select_device(
    devices: tuple[AudioCPPDevice, ...],
    *,
    requested_family: str = "auto",
    backend_override: str | None = None,
    device_override: int | None = None,
    preferred_name: str = "",
) -> AudioCPPSelection:
    """Resolve one device with explicit overrides and discrete-GPU priority."""
    if backend_override:
        normalized = _BACKEND_ALIASES.get(backend_override.strip().lower())
        if normalized is None:
            valid = ", ".join(_BACKEND_ALIASES)
            raise RuntimeError(
                f"unknown audio.cpp backend '{backend_override}' (valid: {valid})"
            )
        candidates = [device for device in devices if device.backend == normalized]
        if device_override is not None:
            candidates = [
                device for device in candidates if device.index == device_override
            ]
        if not candidates:
            suffix = "" if device_override is None else f" device {device_override}"
            available = ", ".join(
                f"{device.backend}:{device.index}" for device in devices
            )
            raise RuntimeError(
                f"audio.cpp backend '{backend_override}'{suffix} is unavailable "
                f"(available: {available})"
            )
        # An explicit runtime request should still prefer a compute device to
        # a software adapter when no backend-local index was supplied. META is
        # valid here because the user explicitly chose this registry.
        return AudioCPPSelection(min(
            candidates,
            key=lambda device: (device.kind == "CPU", _priority(device)),
        ))

    if device_override is not None:
        raise RuntimeError(
            f"{DEVICE_ENV} requires {BACKEND_ENV} because device indices are "
            "backend-local"
        )

    family = (requested_family or "auto").strip().lower()
    if family != "auto":
        candidates = [
            device for device in devices if device.hardware_family == family
        ]
        if candidates:
            preferred = preferred_name.casefold().strip()
            if preferred:
                named = [
                    device for device in candidates
                    if device.name
                    and (
                        preferred in device.name.casefold()
                        or device.name.casefold() in preferred
                    )
                ]
                if named:
                    candidates = named
            return AudioCPPSelection(min(candidates, key=_priority))
        cpu = [device for device in devices if device.backend == "cpu"]
        if cpu:
            return AudioCPPSelection(
                min(cpu, key=_priority),
                f"requested {family.upper()} device is not exposed by the "
                "installed audio.cpp binary; running on CPU",
            )
        raise RuntimeError(
            f"requested {family.upper()} device is not exposed by the "
            "installed audio.cpp binary"
        )

    return AudioCPPSelection(min(devices, key=_priority))


#: (model family, backend, index) that failed, or that has spoken, since the
#: app started or the runtime changed. Per family: a card too small for one
#: model can still run another.
_devices_set_aside: set[tuple[str, str, int]] = set()
_devices_proven: set[tuple[str, str, int]] = set()


def _device_key(family: str, device: AudioCPPDevice) -> tuple[str, str, int]:
    return family, device.backend, device.index


def mark_device_proven(family: str, device: AudioCPPDevice) -> None:
    _devices_proven.add(_device_key(family, device))


def set_device_aside(family: str, device: AudioCPPDevice) -> bool:
    """Leave out a device that failed before it ever spoke for this model.

    ``False`` when it is the only choice, or not an automatic one.
    """
    from core.device_caps import detect_host_caps

    key = _device_key(family, device)
    requested = getattr(detect_host_caps(), "requested_family", "auto") or "auto"
    if (
        device.backend == "cpu"
        or key in _devices_proven
        or key in _devices_set_aside
        or requested != "auto"
        or os.environ.get(BACKEND_ENV, "").strip()
    ):
        return False
    try:
        others = {_device_key(family, found) for found in probe_devices()}
    except RuntimeError:
        return False
    if not others - _devices_set_aside - {key}:
        return False
    _devices_set_aside.add(key)
    return True


def restore_device(family: str, device: AudioCPPDevice) -> None:
    _devices_set_aside.discard(_device_key(family, device))


def resolve_compute_selection(caps=None, *, family: str = "") -> AudioCPPSelection:
    """Select the runtime from engine env overrides, Settings, then auto.

    ``family`` names the model, to pass over devices that failed for it.
    """
    backend_override = os.environ.get(BACKEND_ENV, "").strip() or None
    raw_device = os.environ.get(DEVICE_ENV, "").strip()
    device_override: int | None = None
    if raw_device:
        try:
            device_override = int(raw_device)
        except ValueError as exc:
            raise RuntimeError(
                f"{DEVICE_ENV} must be a non-negative integer"
            ) from exc
        if device_override < 0:
            raise RuntimeError(f"{DEVICE_ENV} must be a non-negative integer")

    if caps is None:
        from core.device_caps import detect_host_caps

        caps = detect_host_caps()
    requested = getattr(caps, "requested_family", "auto") or "auto"
    try:
        devices = probe_devices()
    except RuntimeError as exc:
        if backend_override or raw_device or requested != "auto":
            raise
        return _cpu_probe_fallback(exc)
    failed = () if backend_override or requested != "auto" else tuple(
        device for device in devices if _device_key(family, device) in _devices_set_aside
    )
    selection = select_device(
        tuple(device for device in devices if device not in failed) or devices,
        requested_family=requested,
        backend_override=backend_override,
        device_override=device_override,
        preferred_name=getattr(caps, "device_name", "") or "",
    )
    if failed and selection.device not in failed:
        selection = replace(
            selection,
            fallback_reason=(
                f"{failed[0].name or failed[0].backend} failed to run this model; "
                f"running on {selection.device.name or selection.device.backend}"
            ),
        )
    # HostCaps measures the preferred accelerator's device 0. Reuse that VRAM
    # only when the selected native registry has exactly one device with the
    # same normalized name. Multi-GPU peers with identical names stay unknown.
    selected_name = " ".join(selection.device.name.casefold().split())
    host_name = " ".join(
        str(getattr(caps, "device_name", "") or "").casefold().split()
    )
    peers = [
        device for device in devices
        if device.backend == selection.device.backend
        and " ".join(device.name.casefold().split()) == host_name
    ]
    if (
        selected_name
        and selected_name == host_name
        and len(peers) == 1
        and float(getattr(caps, "vram_gb", 0.0) or 0.0) > 0
    ):
        return AudioCPPSelection(
            selection.device,
            selection.fallback_reason,
            float(caps.vram_gb),
        )
    return selection


def runtime_targets(devices: tuple[AudioCPPDevice, ...] | None = None) -> tuple[str, ...]:
    """Actual compute backends compiled into the selected binary."""
    if devices is not None:
        found = devices
    else:
        try:
            found = probe_devices()
        except RuntimeError:
            if (
                os.environ.get(BACKEND_ENV, "").strip()
                or os.environ.get(DEVICE_ENV, "").strip()
            ):
                raise
            return ("cpu",)
    ordered: list[str] = []
    for device in sorted(found, key=_priority):
        if device.target not in ordered:
            ordered.append(device.target)
    return tuple(ordered)


def invalidate() -> None:
    """Forget cached binary capability discovery after an install change."""
    _outcomes.clear()
    _devices_set_aside.clear()
    _devices_proven.clear()


def default_asset() -> tuple[str, str] | None:
    """``(filename, sha256)`` of the release asset for this host, or None
    when upstream ships no prebuilt for it."""
    return _ASSETS.get(_platform_slug())


def default_asset_size() -> int | None:
    """Published byte size of this host's pinned release archive."""
    return _ASSET_SIZES.get(_platform_slug())


def server_port(package: ModelPackage = BREEZE) -> int:
    """Loopback port for the managed server (env override or default)."""
    raw = os.environ.get(package.port_env, "").strip()
    if raw:
        try:
            port = int(raw)
            if 1 <= port <= 65535:
                return port
            logger.warning("Ignoring %s=%r: out of range.", package.port_env, raw)
        except ValueError:
            logger.warning("Ignoring %s=%r: not a number.", package.port_env, raw)
    return package.default_port


def package_filename(package: ModelPackage = BREEZE) -> str:
    """GGUF package filename (env override or the package default)."""
    return os.environ.get(package.package_env, "").strip() or package.default_package


def _materialize_gguf_cache_path(model_file: Path, revision: str = HF_MODEL_REVISION) -> Path:
    """Return a real ``.gguf`` path when the HF snapshot is a symlink.

    audio.cpp canonicalizes model paths before inspecting the suffix. The
    Hugging Face cache points the friendly ``.gguf`` snapshot name at an
    extensionless content-addressed blob, so passing that symlink makes the
    server reject a valid model. A hard link beside the snapshot keeps the
    required suffix without copying a multi-gigabyte model or escaping the
    snapshot's cleanup lifecycle.
    """
    resolved = model_file.resolve()
    if resolved.suffix.lower() == ".gguf":
        return model_file
    if model_file.suffix.lower() != ".gguf":
        raise RuntimeError(f"audio.cpp model must be a .gguf file: {model_file}")

    def _link(alias: Path) -> Path:
        for attempt in range(2):
            try:
                os.link(resolved, alias)
            except FileExistsError:
                if (
                    not alias.is_symlink()
                    and alias.is_file()
                    and os.path.samefile(resolved, alias)
                ):
                    return alias
                # Only this function writes that name, so another file there is
                # left over from a model that was deleted and downloaded again.
                if attempt == 0 and (alias.is_symlink() or alias.is_file()):
                    # Replaced in one step: another load may use the name meanwhile.
                    fresh = alias.with_name(f".{uuid.uuid4().hex}.tmp")
                    os.link(resolved, fresh)
                    try:
                        os.replace(fresh, alias)
                    finally:
                        # rename() does nothing when both already name one file.
                        fresh.unlink(missing_ok=True)
                    continue
                raise RuntimeError(
                    f"audio.cpp model alias points at a different file: {alias}"
                ) from None
            return alias
        raise RuntimeError(f"audio.cpp model alias could not be created: {alias}")

    from services.model_cache_files import gguf_alias

    try:
        return _link(gguf_alias(model_file, revision))
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            # An explicit symlink may live on a different filesystem from its
            # target. Put the suffix-preserving hard link beside the resolved
            # file so no multi-gigabyte copy is needed.
            target_alias = resolved.with_name(
                f".{resolved.name}-{revision[:12]}.audiocpp.gguf"
            )
            try:
                return _link(target_alias)
            except OSError as target_exc:
                exc = target_exc
        raise RuntimeError(
            "audio.cpp cannot materialize the Hugging Face cache symlink as "
            f"a .gguf hard link: {exc}"
        ) from exc


def resolve_model_file(package: ModelPackage = BREEZE) -> Path:
    """Resolve an explicitly installed GGUF file for one model package.

    An explicit path in the package's model env var (``OMNIVOICE_AUDIOCPP_MODEL``
    for Breeze-TTS-2) wins (file or directory containing the package file).
    Otherwise only the local Hugging Face cache is inspected. Downloads must be
    started explicitly from Model Catalogue → Models, so generation can never
    silently transfer a multi-gigabyte package.
    """
    filename = package_filename(package)
    override = os.environ.get(package.model_env, "").strip()
    if override:
        cand = Path(override)
        if cand.is_file():
            return _materialize_gguf_cache_path(cand, revision=package.revision)
        if cand.is_dir():
            inner = cand / filename
            if inner.is_file():
                return _materialize_gguf_cache_path(inner, revision=package.revision)
        raise RuntimeError(
            f"{package.model_env}={override} is not a GGUF file or a "
            "directory containing one."
        )

    from huggingface_hub import snapshot_download
    from huggingface_hub.utils import LocalEntryNotFoundError

    rel_path = f"{package.package_dir}/{filename}" if package.package_dir else filename
    try:
        cached = Path(
            snapshot_download(
                repo_id=package.repo_id,
                # Full immutable commit SHA declared on the package; Bandit
                # cannot follow the constant through this call.
                revision=package.revision,  # nosec B615
                allow_patterns=[rel_path],
                local_files_only=True,
            )
        )
    except (LocalEntryNotFoundError, OSError) as exc:
        raise RuntimeError(
            f"{package.label} is not installed. Install the audio.cpp "
            f"{package.label} model from the engine's Weights list in Model "
            f"Catalogue, or set {package.model_env} to an existing GGUF file."
        ) from exc
    from services.model_cache_files import complete_file

    model_file = cached / rel_path
    if not complete_file(model_file, package.expected_bytes):
        raise RuntimeError(
            f"{package.label} package {filename} is not completely "
            "installed. Reinstall it from the engine's Weights list in Model Catalogue."
        )
    return _materialize_gguf_cache_path(model_file, revision=package.revision)


__all__ = [
    "BREEZE",
    "DOTS",
    "DRAMA3",
    "DRAMA3_HF_MODEL_REPO",
    "DRAMA3_HF_MODEL_REVISION",
    "ModelPackage",
    "AudioCPPDevice",
    "AudioCPPSelection",
    "BACKEND_ENV",
    "BIN_ENV",
    "DEFAULT_PACKAGE",
    "DEFAULT_PORT",
    "DEVICE_ENV",
    "DIR_ENV",
    "FAMILY",
    "HF_MODEL_REPO",
    "HF_MODEL_REVISION",
    "LEGACY_VERSIONS",
    "PRE_DRAMA3_VERSIONS",
    "MODEL_ID",
    "PACKAGE_DIR",
    "PACKAGE_ENV",
    "PORT_ENV",
    "VERSION",
    "_materialize_gguf_cache_path",
    "binary_name",
    "default_asset",
    "default_asset_size",
    "invalidate",
    "is_installed",
    "legacy_runtime_dirs",
    "legacy_runtime_version",
    "managed_runtime_dir",
    "package_filename",
    "platform_slug",
    "parse_device_list",
    "probe_devices",
    "resolve_compute_selection",
    "resolve_model_file",
    "resolve_server_binary",
    "runtime_targets",
    "server_port",
]
