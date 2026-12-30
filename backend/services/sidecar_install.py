"""One-click sidecar-engine provisioner.

Some engines (IndexTTS 2.5, MOSS-v1.5, dots.tts, and Confucius4) have the
same shape and can't live in the app venv because they pin a ``transformers``
version that conflicts with the parent's ``>=5.3``. They run as sidecars:
a source checkout + a dedicated venv + (for IndexTTS-2) model weights in
``<checkout>/checkpoints/``. Until now provisioning that trio was four
manual terminal steps; this module turns it into a resumable background
job the Model Catalogue UI can start and poll.

Design notes (single source of truth for the choices):

* **Fetch: git primary, tarball fallback.** ``git clone --depth 1`` is the
  primary path (fast, matches the documented manual flow, and leaves a
  repo the user can update). When git is absent — common on Windows — we
  fall back to downloading the GitHub source tarball over HTTPS (httpx,
  honours proxy env vars) and extracting it with :mod:`tarfile`. A
  ``pip install git+https://…`` path was rejected because the engine
  *directory* must exist on disk anyway: the sidecar resolves its venv
  and model weights relative to it.
* **Managed install root:** ``DATA_DIR/engines/<engine_id>/`` (or ``$OMNIVOICE_ENGINES_DIR/<engine_id>/``) — always
  user-writable (works in frozen/packaged builds where ``backend/`` is
  read-only), survives app updates, and never collides with a user's own
  clone. A user-managed install (env var already pointing at their clone)
  is left completely alone.
* **Weights ARE part of the install** for engines whose sidecar loads
  from ``<checkout>/<weights_subdir>/`` (IndexTTS 2.5's ``main.py`` reads
  ``$OMNIVOICE_INDEXTTS_DIR/checkpoints/config_v2_5.yaml`` — verified). The
  download goes through ``huggingface_hub.snapshot_download`` with the
  endpoint from :mod:`services.endpoint_race` (HF endpoint auto-select;
  **no hardcoded huggingface.co**) and the token from
  :mod:`services.token_resolver`.
* **Idempotent + resumable:** every step no-ops when its output is
  already healthy and repairs it when it is half-there (a checkout
  without ``pyproject.toml`` is re-fetched; a venv that can't import the
  probe module is re-installed; ``snapshot_download`` resumes weights).
* **Persistence:** on success the checkout path is written to
  ``os.environ[<env_var>]`` (the engine's bootstrap reads the env var, so
  it works immediately — no restart) and to ``prefs.json`` under
  ``env.<env_var>`` (restored into the environment at startup by
  ``main.py``), the same mechanism Settings' env panel uses.

Cross-platform: no symlinks, no shell strings (argv lists only), venv
layout resolved per-OS (``Scripts/python.exe`` vs ``bin/python``).
"""
from __future__ import annotations

import hashlib
import http.client
import itertools
import json
import logging
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, Optional

from core.config import DATA_DIR, get_engines_dir
from core.contained_subprocess import OwnedPopen, WindowsJobPopen, spawn_owned
from engines import ace_music, moss_sfx
from engines._pth_ascii import make_pth_files_ascii

logger = logging.getLogger("omnivoice.sidecar_install")

_GIB = 1024 ** 3

# Headroom kept free on the target volume on top of the estimated install
# size. Same needs-X/have-Y message shape as the model-install guard
# (api.routers.setup.models.disk_space_error), but a deliberately SMALLER
# floor than its MIN_FREE_GB=10: required_bytes here is already a
# conservative over-estimate, so stacking the full model-cache headroom on
# top would block legitimate installs on ~15 GB-free machines.
MIN_FREE_GB = 5

# Bounded in-memory log per job (last N lines survive; enough for the UI's
# log tail and for the failure remediation to quote real output).
_LOG_MAX_LINES = 200

_GIT_CLONE_TIMEOUT_S = 600
_TARBALL_TIMEOUT_S = 120  # of silence; also the longest a Cancel can wait for a dead line
# While another server is left to ask: give up on one that does not connect,
# goes silent, or stays under this speed.
_SOURCE_CONNECT_S = 20
_SOURCE_IDLE_S = 30
_SOURCE_MIN_BYTES_PER_S = 20 * 1024
# The largest engine archive is 33 MB: a server that sends this much is not sending it.
_SOURCE_MAX_BYTES = 300 * 1024 * 1024
_UV_VENV_TIMEOUT_S = 1800  # may download Python (~30 MB) first
_UV_PIP_INSTALL_TIMEOUT_S = 3600
_IMPORT_PROBE_TIMEOUT_S = 120

# Stalled-download guard for `uv pip install` (#4712). uv prints nothing
# between `Downloading <pkg> (<size>)` and `Downloaded <pkg>`, and a link that
# trickles bytes never trips its read timeout, so a multi-GB nvidia/torch wheel
# could sit for the whole hour-long step. While a download is announced, the
# install must either print something or grow uv's in-flight files by at least
# this rate over the window; otherwise its process tree is killed and retried
# once. Module-level so tests can shorten them.
_UV_STALL_WINDOW_S = 120.0
_UV_STALL_MIN_BYTES_PER_S = 50 * 1024
# Once every source was tried: a line this slow still finishes, a dead one does not.
_UV_PATIENT_MIN_BYTES_PER_S = 1024
_UV_STALL_POLL_S = 5.0
# `_run_logged` return code for a run the stall guard killed.
_RC_STALLED = -2


# ── Spec ───────────────────────────────────────────────────────────────────


# Reviewed commit -> SHA-256 over the paths and contents of the files in its
# GitHub archive (:func:`_archive_digest`; not over the archive itself, whose
# compression GitHub may change). An archive that matches is the reviewed
# source whichever server sent it, so these may also come from the proxy.
_SOURCE_DIGESTS = {
    "4e8e3e36d4d9c991d16a3e65a4b7099d406b9ed8":  # MOSS-SoundEffect on MLX
        "45c0169134b88862906c53ff348cff5eb22149c2636962f531979009ed4f9386",
    "929bfb7546387d5b4a5ef3135612af0c768a3977":  # ACE-Music
        "ad9fc98b5e1e6d54bbfc9e438095b4b63d3d3c2fd92bb5abcb51942cf8986b03",
    "074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc":  # CosyVoice
        "491c20a6a0568f0ceca11ab2a8e5d27c3ade3965dea9c65aa88a3992cce8c82d",
    "f31ad88d543fdaebbda2d0c9a5e4d4f991ae0b6c":  # PyWorld
        "4b91a340f65063b45404838e7139417fb02b6bf6953cf650aa37959334724bf2",
    "8b7bcc9341b3b4ef3a3a58ba1338a7d85ff133eb":  # MOSS-TTS-Nano
        "69c685f21ca33a958a050107a388093fb59d95fa4ecd77dbe9c8cdb0f61addb5",
    "934d6826b084c46a0d033402174d5f8ac4ed2519":  # MOSS-TTS
        "70997c6cc4df2759d04d35ea9ab09e0139381ad1ef17271a707cf6edbdc0d544",
    "c302cc23438b1d43b7c1b492f33b5b85ce422bee":  # mlx-audio
        "2f3a8279b982bc7d18f94cd40f96e535b76f784a50e4b4c57ae11c70e55eb78b",
    "a39b80660bdc5a4394d5e1d41af6dbfd9c443a54":  # Ming-3.0-tts
        "e29e55c11dd48549c8b6ffd135b196ef77f7fbaf3c2d8ecad4e2813b301e7b63",
    "bf2e967fac7933197143b017a60820b1ad40c448":  # index-tts
        "aec93d4233a968df658d0ba91d6490e57a908514601d058fbab5a73b394047ca",
    "d625e7608ca23a870018f01e7c562ac683d9847f":  # World
        "4b138c573e9525ec4b6cff0f60956ece4648f7951528d8d595443fa1d19af742",
    "4fb32c481302d8858c3aec6a1c2a8b4cea8894c0":  # Confucius4-TTS
        "99f3d2e7eb5560055b96aca20c5a6f899da358661fa0251bdfe299f4cbbf8e47",
    "32407a55228630475c48ecdb2c4e2c0f9c09e030":  # dots.tts
        "16df849cd52a7a101d8fa1ff899a3bc8f394b52813514eab7f75340be7097dc6",
    "dd9105b34bf2be2230f4aa1e4769fb586a3c824e":  # Matcha-TTS
        "84fe3d1fbc027db9862cb1a9b1fcabc961e69775d6595cc9a9cda6c8747741f1",
}
_GITHUB_PROXY = "https://gh-proxy.com/"


class ExtraSource(NamedTuple):
    """A second pinned source tree fetched into the checkout: an upstream git
    submodule, which neither a depth-1 clone nor GitHub's source tarball
    includes. Always fetched as the tarball of its pinned commit."""

    path: str           # where it goes, relative to the checkout
    revision: str       # reviewed upstream commit
    tarball_url: str    # GitHub archive of that commit
    required_path: str  # a file, relative to *path*, proving the tree is there


@dataclass(frozen=True)
class SidecarSpec:
    """Everything the provisioner needs to install one sidecar engine.

    Parametrized so future sidecar engines (MOSS-v1.5, dots.tts,
    Confucius4) become one SPECS entry, not another installer.
    """

    engine_id: str
    display_name: str
    repo_url: str                      # git clone URL (when no pinned archive arrives)
    tarball_url: str                   # source tarball (first choice when its digest is pinned)
    checkout_dirname: str              # directory name of the checkout under the managed root
    env_var: str                       # env var the engine's bootstrap reads (install dir)
    probe_module: str                  # python -c "import <probe_module>" proves the venv works
    repo_ref: Optional[str] = None     # branch/tag selected by git clone
    source_revision: Optional[str] = None  # reviewed upstream commit
    source_required_path: Optional[str] = None  # distinguishes incompatible source generations
    weights_repo_id: Optional[str] = None   # HF repo downloaded into <checkout>/<weights_subdir>
    weights_revision: Optional[str] = None  # reviewed HF commit
    weights_subdir: str = "checkpoints"
    # Model-config filenames accepted inside weights_subdir. A tuple, not a
    # single name: IndexTTS 2.5's weights repo ships config.yaml, but installs
    # predating #1611 were only usable after hand-renaming it to
    # config_v2_5.yaml, and those must keep working without a reinstall.
    weights_config_names: tuple[str, ...] = ("config.yaml",)
    docs_path: str = "docs/engines"         # where the manual-install fallback lives
    required_bytes: int = 12 * _GIB    # conservative source+venv+weights estimate for preflight
    weights_bytes: Optional[int] = None
    dependency_bytes: Optional[int] = None
    potentially_shared_bytes: Optional[int] = None
    temporary_free_bytes: Optional[int] = None
    disk_confidence: str = "unknown"
    # Called after a successful install/uninstall so the engine's memoised
    # venv resolution re-probes (import inside the lambda — never at module load).
    invalidate: Callable[[], None] = field(default=lambda: None)
    # Cheap "is a healthy install already present?" probe (file existence only).
    installed_probe: Callable[[], bool] = field(default=lambda: False)
    # Extra `uv venv` arguments — an interpreter pin for an upstream that
    # declares one, e.g. ("--python", "3.10").
    venv_args: tuple[str, ...] = ()
    # Existing environments may support more minors than the preferred pin.
    compatible_python: tuple[str, ...] = ()
    # `uv pip install` target, "{checkout}" substituted. Each upstream installs
    # differently (editable, editable with an extra, a requirements file, a
    # constraints file); the default is the editable install IndexTTS uses.
    install_args: tuple[str, ...] = ("-e", "{checkout}")
    # Add PyTorch's CUDA index on a CUDA host. Plain PyPI torch is CPU-only on
    # Windows, and `+cuNNN` local-version pins exist nowhere else.
    uses_cuda_index: bool = False
    # Python that proves the venv works; "{checkout}" / "{checkout_repr}"
    # substituted. None means `import <probe_module>`.
    probe_code: Optional[str] = None
    # The file whose presence proves a fetched checkout is the whole
    # repository. Most upstreams ship a pyproject.toml; Confucius4 ships
    # only requirements.txt and setup.py.
    source_manifest: str = "pyproject.toml"
    # False for an engine that is a PyPI package, not a repository: nothing
    # is fetched, and the managed root holds only the engine's own venv.
    has_source: bool = True
    # Add PyTorch's CPU index on every host, for an engine that only ever
    # runs torch on the CPU (see core.torch_indexes).
    cpu_torch_index: bool = False
    # The exact torch (and torchaudio) version an upstream pins itself, for an
    # engine without ``torch_pins``. On a ROCm host (or with
    # ``OMNIVOICE_TORCH_VARIANT=rocm``) it selects the matching build from
    # PyTorch's ROCm index (core.torch_indexes ROCM_INDEX_TAIL_FOR_TORCH), so
    # the sidecar can drive an AMD GPU while keeping the version upstream
    # tested. It must match upstream's own pin: a sidecar never takes the main
    # app's ROCm stack, whose torch an upstream pin may reject (#4760).
    upstream_torch: str = ""
    # Full ROCm torch pin for an upstream that installs torch through an extra
    # and never imports torchaudio (ACE Music), e.g. "torch==2.14.0+rocm7.2".
    # Linux ROCm hosts get this pin and its PyTorch index; other hosts keep
    # install_args.
    rocm_torch: str = ""
    # torch/torchaudio pins for an upstream that leaves torch unpinned. Left
    # to the resolver, PyPI's newest torch (CPU-only on Windows) pairs with a
    # CUDA torchaudio from the other index. The host picks the build of the
    # pinned pair: `+cu128` on a CUDA host, `+cpu` on other Windows and Linux
    # hosts, plain on macOS.
    torch_pins: tuple[str, ...] = ()
    # Submodule trees the upstream repository needs (see ExtraSource).
    extra_sources: tuple[ExtraSource, ...] = ()
    # Download only these files of the weights repo (huggingface_hub
    # allow_patterns). Empty downloads the whole repository.
    weights_allow_patterns: tuple[str, ...] = ()
    # Exact files for a platform-specific selection, also checked offline on reuse.
    weights_manifest: tuple[tuple[str, int], ...] = ()
    # Manifest of an earlier release that is still a valid installed engine.
    # An install holding these files stays usable; a repair downloads the
    # extra entries in weights_manifest without invalidating the old install.
    weights_manifest_legacy: tuple[tuple[str, int], ...] = ()
    # Require the completion marker the import probe writes. Only IndexTTS,
    # installed before the marker existed, opts out.
    requires_install_marker: bool = True
    # Opt-in recipe revision: legacy markers stay valid for unchanged engines.
    install_revision: str = ""
    # The weights repo is also an ordinary Model Catalogue download that the
    # engine's in-process path uses (CosyVoice). Otherwise it is one only the
    # installer can place, and a plain download is not offered for it.
    weights_catalogue_download: bool = False
    # Can the one-click install work on THIS machine? (ok, reason). Consulted
    # before an Install button is offered and again when an install starts, so
    # a host the upstream does not support never gets a job that can only fail.
    host_supported: Callable[[], tuple[bool, str]] = field(default=lambda: (True, ""))


def _indextts_invalidate() -> None:
    from engines.indextts import bootstrap
    bootstrap.invalidate()


def _indextts_installed() -> bool:
    from engines.indextts.bootstrap import is_indextts_installed
    return is_indextts_installed()


def _moss_invalidate() -> None:
    from engines.moss_tts_v15 import bootstrap
    bootstrap.invalidate()


def _moss_installed() -> bool:
    from engines.moss_tts_v15.bootstrap import is_moss_tts_v15_installed
    return is_moss_tts_v15_installed()


def _confucius4_invalidate() -> None:
    from engines.confucius4 import bootstrap
    bootstrap.invalidate()


def _confucius4_installed() -> bool:
    from engines.confucius4.bootstrap import is_confucius4_installed
    return is_confucius4_installed()


def _dots_invalidate() -> None:
    from engines.dots_tts import bootstrap
    bootstrap.invalidate()


def _dots_installed() -> bool:
    from engines.dots_tts.bootstrap import is_dots_tts_installed
    return is_dots_tts_installed()


def _ming_invalidate() -> None:
    from engines.ming_tts import bootstrap
    bootstrap.invalidate()


def _ming_installed() -> bool:
    from engines.ming_tts.bootstrap import is_ming_tts_installed
    return is_ming_tts_installed()


def _host_family() -> str:
    """The accelerator family this host runs, or "cpu" when it cannot tell."""
    try:
        from core.device_caps import detect_host_caps
        return str(detect_host_caps().family)
    except Exception:  # noqa: BLE001 — a probe failure must not break installs
        return "cpu"


def _host_machine() -> str:
    """This host's CPU architecture, lower-cased (``x86_64``, ``aarch64``…)."""
    import platform
    return platform.machine().lower()


def _local_build_pins(spec: "SidecarSpec", suffix: str) -> list[str]:
    """The spec's torch pins forced to one local build (``+cu128``/``+cpu``).

    On Linux ARM64 only torch is forced: PyTorch's cu128 and CPU indexes ship
    aarch64 torchaudio 2.7.0 without a local label, so a forced ``+cu128`` or
    ``+cpu`` torchaudio pin cannot resolve. An unlabelled pin is still
    satisfied by the labelled torch under PEP 440, but which index its wheel
    comes from is not guaranteed: on a version tie uv may take PyPI's build.

    This covers the cu128 and CPU branches only. The ROCm path forces its own
    local tags in ``_spec_rocm_torch_args`` and is not handled here.
    """
    arm_linux = sys.platform == "linux" and _host_machine() in ("aarch64", "arm64")
    # Matches exact ``torch==`` pins only, the format every spec uses today; a
    # looser specifier (``torch>=…``) would be left unlabelled on ARM64.
    return [
        pin if arm_linux and not pin.startswith("torch==") else f"{pin}{suffix}"
        for pin in spec.torch_pins
    ]


def _torch_pin_args(spec: "SidecarSpec") -> list[str]:
    from core.torch_indexes import UV_PIP_CPU_ARGS, UV_PIP_CU128_ARGS

    if _host_family() == "cuda":
        return _local_build_pins(spec, "+cu128") + list(UV_PIP_CU128_ARGS)
    if sys.platform in ("win32", "linux"):
        return _local_build_pins(spec, "+cpu") + list(UV_PIP_CPU_ARGS)
    return list(spec.torch_pins)


def _rocm_index_url() -> Optional[str]:
    """The ROCm wheel index when this sidecar should take a ROCm torch, else None.

    Two ways to be on ROCm, mirroring ``scripts/setup.py::_rocm_opt_in``:
    the host probe reports family ``rocm`` (the main venv's torch exposes HIP),
    or the user opted in with ``OMNIVOICE_TORCH_VARIANT=rocm`` (covers a swap
    that has not landed yet). ``OMNIVOICE_TORCH_INDEX`` overrides the index
    exactly as it does for the main venv. Linux only: ROCm wheels ship for
    Linux (incl. WSL2) nowhere else, and the main venv's swap degrades to a
    warning on other platforms — a sidecar install must not hard-fail where
    the main venv quietly keeps its default torch.
    """
    if sys.platform != "linux":
        return None
    variant = os.environ.get("OMNIVOICE_TORCH_VARIANT", "").strip().lower()
    if _host_family() == "rocm" or variant == "rocm":
        from core.torch_indexes import PYTORCH_ROCM_INDEX_URL
        return os.environ.get("OMNIVOICE_TORCH_INDEX") or PYTORCH_ROCM_INDEX_URL
    return None


def _spec_torch_versions(spec: "SidecarSpec") -> tuple[str, str] | None:
    """The exact (torch, torchaudio) versions this engine installs, if known.

    From the spec's own pins, its declared upstream pin, or (dots.tts) the
    ``torch==`` line of the upstream constraints file in the checkout.
    """
    pins = dict(
        pin.split("==", 1) for pin in spec.torch_pins
        if pin.startswith(("torch==", "torchaudio=="))
    )
    if "torch" in pins:
        return pins["torch"], pins.get("torchaudio", pins["torch"])
    if spec.upstream_torch:
        return spec.upstream_torch, spec.upstream_torch
    if spec.engine_id == "dots-tts":
        constraints = managed_checkout(spec) / "constraints" / "recommended.txt"
        try:
            text = constraints.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        found = dict(re.findall(
            r"(?m)^(torch|torchaudio)\s*==\s*([0-9][0-9.]*)\s*(?:#.*)?$", text,
        ))
        if "torch" in found:
            return found["torch"], found.get("torchaudio", found["torch"])
    return None


def _spec_rocm_torch_args(spec: "SidecarSpec") -> Optional[list[str]]:
    """Resolve ROCm pins without rewriting a user-selected mirror."""
    index = _rocm_index_url()
    if index is None:
        return None
    custom = bool(os.environ.get("OMNIVOICE_TORCH_INDEX"))
    if spec.rocm_torch:
        from services.rocm_sidecar_index import rocm_torch_only_args

        return rocm_torch_only_args(index, spec.rocm_torch, custom=custom)
    versions = _spec_torch_versions(spec)
    if versions is None:
        return None
    from services.rocm_sidecar_index import rocm_torch_args

    return rocm_torch_args(index, *versions, custom=custom)


def _rocm_host_requested() -> bool:
    variant = os.environ.get("OMNIVOICE_TORCH_VARIANT", "").strip().lower()
    return _host_family() == "rocm" or variant == "rocm"


def install_compute_device(engine_id: str) -> str | None:
    """Device family the one-click install pins into the sidecar venv.

    The Settings install button uses this instead of the host accelerator.
    It follows the torch arguments ``_step_install_deps`` appends. On Windows
    a ROCm host still gets the CPU wheel, because ``_rocm_index_url`` is
    Linux-only (#4827). None when this engine has no installer, or the
    install leaves torch to upstream's own requirements.
    """
    spec = get_spec(engine_id)
    if spec is None:
        return None
    if _spec_rocm_torch_args(spec):
        return "rocm"
    if spec.torch_pins:
        if _host_family() == "cuda":
            return "cuda"
        if sys.platform in ("win32", "linux"):
            return "cpu"
        return None
    if spec.cpu_torch_index:
        return "cpu"
    if spec.uses_cuda_index and _host_family() == "cuda":
        return "cuda"
    # uses_cuda_index engines take a ROCm build from upstream_torch on Linux.
    # Off Linux that index is absent, and a ROCm host does not add the CUDA
    # index either, so the unlabelled pin resolves to the CPU wheel.
    if (
        sys.platform != "linux"
        and _rocm_host_requested()
        and spec.uses_cuda_index
        and _spec_torch_versions(spec) is not None
    ):
        return "cpu"
    return None


def venv_torch_hip(venv_dir: Path) -> Optional[bool]:
    """``True``/``False`` when the venv's torch is/isn't a ROCm build, ``None``
    when that cannot be told (no torch wheel found, unreadable file).

    Reads the wheel's generated ``version.py`` instead of importing torch, so it
    is safe on every engine-list refresh."""
    matches = sorted((venv_dir / "lib").glob("python*/site-packages/torch/version.py"))
    if not matches:
        win_version = venv_dir / "Lib" / "site-packages" / "torch" / "version.py"
        if win_version.is_file():
            matches = [win_version]
    if not matches:
        return None
    try:
        text = matches[0].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    hip_set = re.search(r"^hip(?:\s*:[^=]*)?\s*=\s*['\"][^'\"]+['\"]", text, re.M)
    return bool(hip_set) or "+rocm" in text


def _venv_torch_is_rocm(venv_dir: Path) -> bool:
    """True when the venv's installed torch is a ROCm build.

    Reads the wheel's generated ``version.py`` — ``hip`` set, or a ``+rocm``
    local version — instead of importing torch: this runs inside ``_healthy``
    on every engine-list refresh, where an import probe would cost the
    seconds the completion marker exists to avoid (see
    ``_install_marker_valid``). Missing file = no torch = not ROCm, so a
    broken deps step is offered the repair too."""
    return bool(venv_torch_hip(venv_dir))


def _moss_host() -> tuple[bool, str]:
    if _host_family() == "cuda":
        return True, ""
    return False, (
        "MOSS-TTS-v1.5's one-click install uses its CUDA build of PyTorch, and "
        "this machine has no NVIDIA GPU available. Its guide covers a manual "
        "CPU install."
    )


def _sfx_installed() -> bool:
    from engines.moss_sfx.bootstrap import is_sfx_installed
    return is_sfx_installed()


def _sfx_host() -> tuple[bool, str]:
    from engines.moss_sfx import host_support
    return host_support()


def _dots_host() -> tuple[bool, str]:
    if sys.platform != "win32":
        return True, ""
    return False, (
        "dots.tts publishes no Windows install. Use the audio.cpp dots.tts "
        "engine instead, which runs natively on Windows."
    )


def _ming_host() -> tuple[bool, str]:
    # Upstream tests torch 2.6 + CUDA 12.4 on NVIDIA Linux only. Its pinned
    # torch==2.6.0 is the CUDA build from PyPI on Linux but CPU-only on Windows,
    # and the app's shared CUDA index (cu128) has no 2.6.0, so the one-click
    # install cannot give Windows a CUDA torch.
    if sys.platform == "linux" and _host_family() == "cuda":
        return True, ""
    return False, (
        "Ming-3.0-tts's one-click install is for Linux with an NVIDIA GPU "
        "(upstream tests CUDA only). On other machines pick another engine; "
        "its guide covers a manual install on a CUDA host."
    )


def _zonos3_small_host() -> tuple[bool, str]:
    from engines.zonos3_small import host_support

    return host_support()


def _zonos3_small_installed() -> bool:
    from engines.zonos3_small import own_venv_python

    return own_venv_python() is not None


def _no_intel_mac(message: str) -> Callable[[], tuple[bool, str]]:
    """A host gate for an engine whose pinned PyTorch has no Intel Mac build
    (PyTorch stopped publishing macOS x86_64 wheels after 2.2)."""
    def gate() -> tuple[bool, str]:
        import platform
        if sys.platform == "darwin" and platform.machine().lower() == "x86_64":
            return False, message
        return True, ""
    return gate


def _nvidia_compute_major() -> Optional[int]:
    """Device 0's CUDA compute-capability major, or None when it can't be read."""
    try:
        import torch
        if torch.cuda.is_available():
            return int(torch.cuda.get_device_capability(0)[0])
    except Exception:  # noqa: BLE001 — a probe failure must not break installs
        pass
    return None


def _qwen3_tts_host() -> tuple[bool, str]:
    # The engine and its venv's torch run on NVIDIA CUDA only (services.qwen_cuda
    # gpu_compat); the cu128 index carries the pinned torch for Linux and Windows.
    # That build has no kernels for pre-Volta cards (Maxwell/Pascal, compute
    # capability below 7.0), and this engine has no CPU path, so an install there
    # would report ready while every generation fails.
    if _host_family() == "cuda" and sys.platform in ("linux", "win32"):
        major = _nvidia_compute_major()
        if major is not None and major < 7:
            return False, (
                "Qwen3-TTS Base needs an NVIDIA GPU of the Volta generation or "
                "newer (RTX 20-series and later); its CUDA 12.8 PyTorch has no "
                "kernels for this card. Pick another engine on this machine."
            )
        return True, ""
    return False, (
        "Qwen3-TTS Base's one-click install needs an NVIDIA GPU on Linux or "
        "Windows. On other machines pick another engine (Apple Silicon has the "
        "MLX Qwen3-TTS models)."
    )


def _own_venv_installed(env_var: str) -> bool:
    return engine_venv_python(env_var) is not None


def _in_app_env(module: str) -> Callable[[], bool]:
    """An install made with ``uv sync --extra`` lives in the app's own
    environment. It counts as installed, so the installer never provisions a
    second copy over one that works."""
    def probe() -> bool:
        import importlib.util
        try:
            return importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            return False
    return probe


# The trimmed CosyVoice requirements ship with the app (see that file for
# what was dropped from upstream's list and why).
_COSYVOICE_REQUIREMENTS = str(
    Path(__file__).resolve().parents[1] / "engines" / "cosyvoice_subprocess" / "requirements.txt"
)

# Cohere Transcribe 2 Nano's trimmed requirements ship with the app (see that
# file for why the engine needs its own venv at all).
_COHERE_TRANSCRIBE_REQUIREMENTS = str(
    Path(__file__).resolve().parents[1] / "engines" / "cohere_transcribe" / "requirements.txt"
)


def _pyworld_install_args(
    system: str = sys.platform, machine: str = platform.machine(),
) -> tuple[str, ...]:
    """How CosyVoice's environment gets PyWORLD.

    Upstream publishes a Python 3.11 wheel of the release we pin for Windows
    x64 only. Using it there means no Visual Studio, whose detection fails even
    on machines that have it (#4853). Everywhere else it is built from source.
    """
    if system == "win32" and machine.lower() in ("amd64", "x86_64"):
        return ("pyworld==0.3.5", "--only-binary", "pyworld")
    return ("{checkout}/third_party/PyWorld",)


_SFX_CUDA_SPEC = SidecarSpec(
    engine_id="moss-soundeffect",
    display_name="MOSS-SoundEffect v2.0",
    repo_url="https://github.com/OpenMOSS/MOSS-TTS.git",
    tarball_url=(
        "https://github.com/OpenMOSS/MOSS-TTS/archive/"
        "934d6826b084c46a0d033402174d5f8ac4ed2519.tar.gz"
    ),
    checkout_dirname="MOSS-TTS",
    env_var="OMNIVOICE_MOSS_SFX_DIR",
    probe_module="moss_soundeffect_v2",
    source_revision="934d6826b084c46a0d033402174d5f8ac4ed2519",
    source_required_path="moss_soundeffect_v2/pyproject.toml",
    # Upstream requires-python is >=3.12.
    venv_args=("--python", "3.12"),
    install_args=("-e", "{checkout}/moss_soundeffect_v2"),
    torch_pins=("torch==2.9.0", "torchaudio==2.9.0", "torchvision==0.24.0"),
    weights_repo_id=moss_sfx.CUDA_WEIGHTS[0],
    weights_revision=moss_sfx.CUDA_WEIGHTS[1],
    weights_subdir="checkpoints",
    weights_config_names=("model_index.json",),
    host_supported=_sfx_host,
    docs_path="docs/engines/moss-soundeffect.md",
    # ~8 GB venv (CUDA torch + gradio + audiotools) and 11.2 GB of weights.
    required_bytes=22 * _GIB,
    weights_bytes=moss_sfx.CUDA_WEIGHTS[2],
    dependency_bytes=8 * _GIB,
    temporary_free_bytes=8 * _GIB,
    disk_confidence="estimated",
    installed_probe=_sfx_installed,
)

# The same engine on Apple Silicon: a community MLX port (Apache-2.0) at the
# reviewed commit, with its own 4-bit conversion of the weights. Its
# pyproject.toml leaves out four packages it imports, so they are named here.
_SFX_MLX_SPEC = SidecarSpec(
    engine_id="moss-soundeffect",
    display_name="MOSS-SoundEffect v2.0",
    repo_url="https://github.com/xocialize/moss-soundeffect-mlx.git",
    tarball_url=(
        "https://github.com/xocialize/moss-soundeffect-mlx/archive/"
        "4e8e3e36d4d9c991d16a3e65a4b7099d406b9ed8.tar.gz"
    ),
    checkout_dirname="moss-soundeffect-mlx",
    env_var="OMNIVOICE_MOSS_SFX_DIR",
    probe_module="moss_sfx_mlx.pipeline_mlx",
    source_revision="4e8e3e36d4d9c991d16a3e65a4b7099d406b9ed8",
    source_required_path="moss_sfx_mlx/pipeline_mlx.py",
    venv_args=("--python", "3.12"),
    install_args=("-e", "{checkout}", "mlx==0.32.4", "mlx-lm==0.29.1",
                  "transformers==4.57.1", "ftfy", "regex", "tqdm"),
    weights_repo_id=moss_sfx.MLX_WEIGHTS[0],
    weights_revision=moss_sfx.MLX_WEIGHTS[1],
    weights_subdir="checkpoints",
    weights_config_names=("model_index.json",),
    host_supported=_sfx_host,
    docs_path="docs/engines/moss-soundeffect.md",
    required_bytes=9 * _GIB,
    weights_bytes=moss_sfx.MLX_WEIGHTS[2],
    dependency_bytes=1 * _GIB,
    temporary_free_bytes=2 * _GIB,
    disk_confidence="estimated",
    installed_probe=_sfx_installed,
)


SPECS: dict[str, SidecarSpec] = {
    "indextts2": SidecarSpec(
        engine_id="indextts2",
        display_name="IndexTTS 2.5",
        repo_url="https://github.com/index-tts/index-tts.git",
        tarball_url=(
            "https://github.com/index-tts/index-tts/archive/"
            "bf2e967fac7933197143b017a60820b1ad40c448.tar.gz"
        ),
        checkout_dirname="index-tts-2.5",
        env_var="OMNIVOICE_INDEXTTS_DIR",
        probe_module="indextts.infer_v2_5",
        venv_args=("--python", "3.11"),
        compatible_python=("3.10", "3.11"),
        repo_ref="indextts-2.5",
        source_revision="bf2e967fac7933197143b017a60820b1ad40c448",
        source_required_path="indextts/infer_v2_5.py",
        weights_repo_id="IndexTeam/IndexTTS-2.5",
        weights_revision="d0aa86e75bb6f3437f3831e95056fa72842d89ef",
        weights_subdir="checkpoints",
        weights_config_names=("config.yaml", "config_v2_5.yaml"),
        docs_path="docs/engines/indextts.md",
        # ~0.1 GB source + up to ~6 GB venv (torch + transformers<5) +
        # ~6 GB weights. Deliberately conservative; the preflight subtracts
        # whatever a partial install already put on disk.
        required_bytes=12 * _GIB,
        weights_bytes=6 * _GIB,
        dependency_bytes=6 * _GIB,
        potentially_shared_bytes=None,
        temporary_free_bytes=12 * _GIB,
        disk_confidence="estimated",
        invalidate=_indextts_invalidate,
        installed_probe=_indextts_installed,
        # Installed before the completion marker existed; its weights
        # marker already proves a finished install.
        requires_install_marker=False,
        # Upstream pins torch/torchaudio 2.8.* and routes them to the cu128
        # index on Linux and Windows, which sees no AMD GPU. A ROCm host takes
        # 2.8.0+rocm6.4 instead (#2371); the app's own 2.10 ROCm stack fails
        # to resolve against that pin (#4760).
        upstream_torch="2.8.0",
    ),
    # Pinned to the upstream commits current on 2026-09-10. Weights are not
    # fetched here: each engine downloads them into the shared HF cache on its
    # first synthesis, as its manual install always has.
    "moss-tts-v15": SidecarSpec(
        engine_id="moss-tts-v15",
        display_name="MOSS-TTS-v1.5",
        repo_url="https://github.com/OpenMOSS/MOSS-TTS.git",
        tarball_url=(
            "https://github.com/OpenMOSS/MOSS-TTS/archive/"
            "934d6826b084c46a0d033402174d5f8ac4ed2519.tar.gz"
        ),
        checkout_dirname="MOSS-TTS",
        env_var="OMNIVOICE_MOSS_TTS_V15_DIR",
        probe_module="transformers",
        probe_code="import transformers, torch",
        source_revision="934d6826b084c46a0d033402174d5f8ac4ed2519",
        source_required_path="pyproject.toml",
        venv_args=("--python", "3.11"),
        # == permits the +cu128 decoder, which requires NVIDIA NPP even
        # for CPU reference-audio decoding. === excludes that local build.
        install_args=("-e", "{checkout}[torch-runtime]", "torchcodec===0.8.1"),
        install_revision="cpu-decoder-v1",
        uses_cuda_index=True,
        host_supported=_moss_host,
        docs_path="docs/engines/moss-tts-v15.md",
        # ~7 GB CUDA torch venv now, ~16 GB of weights on first synthesis.
        required_bytes=24 * _GIB,
        dependency_bytes=8 * _GIB,
        temporary_free_bytes=8 * _GIB,
        disk_confidence="estimated",
        invalidate=_moss_invalidate,
        installed_probe=_moss_installed,
    ),
    "confucius4-tts": SidecarSpec(
        engine_id="confucius4-tts",
        display_name="Confucius4-TTS",
        repo_url="https://github.com/netease-youdao/Confucius4-TTS.git",
        tarball_url=(
            "https://github.com/netease-youdao/Confucius4-TTS/archive/"
            "4fb32c481302d8858c3aec6a1c2a8b4cea8894c0.tar.gz"
        ),
        checkout_dirname="Confucius4-TTS",
        env_var="OMNIVOICE_CONFUCIUS4_TTS_DIR",
        probe_module="confuciustts",
        # Upstream is not pip-installable; the package resolves from the
        # checkout on sys.path, exactly as the engine's sidecar imports it.
        probe_code="import sys; sys.path.insert(0, {checkout_repr}); import confuciustts",
        source_revision="4fb32c481302d8858c3aec6a1c2a8b4cea8894c0",
        # No pyproject.toml upstream: requirements.txt is its manifest.
        source_manifest="requirements.txt",
        source_required_path="setup.py",
        venv_args=("--python", "3.10"),
        install_args=("-r", "{checkout}/requirements.txt"),
        # torch==2.7.0: CPU-only from PyPI on Windows; the CUDA index supplies
        # 2.7.0+cu128, which satisfies the same pin. A ROCm host takes
        # 2.7.0+rocm6.3 instead (upstream_torch).
        uses_cuda_index=True,
        upstream_torch="2.7.0",
        docs_path="docs/engines/confucius4-tts.md",
        # ~7 GB venv now, ~5 GB of weights on first synthesis.
        required_bytes=14 * _GIB,
        dependency_bytes=8 * _GIB,
        temporary_free_bytes=8 * _GIB,
        disk_confidence="estimated",
        invalidate=_confucius4_invalidate,
        installed_probe=_confucius4_installed,
    ),
    "dots-tts": SidecarSpec(
        engine_id="dots-tts",
        display_name="dots.tts",
        repo_url="https://github.com/rednote-hilab/dots.tts.git",
        tarball_url=(
            "https://github.com/rednote-hilab/dots.tts/archive/"
            "32407a55228630475c48ecdb2c4e2c0f9c09e030.tar.gz"
        ),
        checkout_dirname="dots.tts",
        env_var="OMNIVOICE_DOTS_TTS_DIR",
        probe_module="dots_tts.runtime",
        source_revision="32407a55228630475c48ecdb2c4e2c0f9c09e030",
        source_required_path="constraints/recommended.txt",
        # Upstream requires-python is >=3.10,<3.13.
        venv_args=("--python", "3.11"),
        install_args=("-e", "{checkout}", "-c", "{checkout_uri}/constraints/recommended.txt"),
        host_supported=_dots_host,
        docs_path="docs/engines/dots-tts.md",
        # ~7 GB venv now, ~9 GB checkpoint on first synthesis.
        required_bytes=18 * _GIB,
        dependency_bytes=8 * _GIB,
        temporary_free_bytes=8 * _GIB,
        disk_confidence="estimated",
        invalidate=_dots_invalidate,
        installed_probe=_dots_installed,
    ),
    # Ming-3.0-tts-0.5b (#3793). Upstream is not pip-installable (flat modules,
    # requirements.txt only); the sidecar puts the checkout on sys.path. The
    # ~3 GB weights come only from the Model Catalogue row the user starts.
    "ming-tts": SidecarSpec(
        engine_id="ming-tts",
        display_name="Ming-3.0-tts",
        repo_url="https://github.com/inclusionAI/Ming-3.0-tts.git",
        tarball_url=(
            "https://github.com/inclusionAI/Ming-3.0-tts/archive/"
            "a39b80660bdc5a4394d5e1d41af6dbfd9c443a54.tar.gz"
        ),
        checkout_dirname="Ming-3.0-tts",
        env_var="OMNIVOICE_MING_TTS_DIR",
        probe_module="ming_tts",
        probe_code="import sys; sys.path.insert(0, {checkout_repr}); import ming_tts",
        source_revision="a39b80660bdc5a4394d5e1d41af6dbfd9c443a54",
        # No pyproject.toml upstream: requirements.txt is its manifest.
        source_manifest="requirements.txt",
        source_required_path="ming_tts.py",
        # The upstream flash-attn wheel and the tiny model both target 3.10.
        venv_args=("--python", "3.10"),
        install_args=("-r", "{checkout}/requirements.txt"),
        host_supported=_ming_host,
        docs_path="docs/engines/ming-tts.md",
        # ~7 GB venv (torch 2.6 + CUDA libs), ~3 GB of weights from the Model Catalogue.
        required_bytes=12 * _GIB,
        dependency_bytes=8 * _GIB,
        temporary_free_bytes=8 * _GIB,
        disk_confidence="estimated",
        invalidate=_ming_invalidate,
        installed_probe=_ming_installed,
    ),
    # ZONOS3-Small: its runtime is an unreleased mlx-audio pull request, so only
    # the archive of the reviewed commit is fetched (no clone, no branch). The
    # 40 GB of weights come from the Model Catalogue row, not this install.
    "zonos3-small": SidecarSpec(
        engine_id="zonos3-small",
        display_name="ZONOS3-Small",
        repo_url="",
        tarball_url=(
            "https://github.com/cguldogan/mlx-audio/archive/"
            "c302cc23438b1d43b7c1b492f33b5b85ce422bee.tar.gz"
        ),
        checkout_dirname="mlx-audio-zonos3",
        env_var="OMNIVOICE_ZONOS3_SMALL_DIR",
        probe_module="mlx_audio.tts.models.zonos3_small",
        probe_code="import mlx_audio.tts.models.zonos3_small, psutil, tokenizers",
        source_revision="c302cc23438b1d43b7c1b492f33b5b85ce422bee",
        source_required_path="mlx_audio/tts/models/zonos3_small/model.py",
        venv_args=("--python", "3.11"),
        # psutil is for the sidecar's free-memory check before loading.
        install_args=("-e", "{checkout}", "mlx==0.32.4", "psutil"),
        host_supported=_zonos3_small_host,
        docs_path="docs/engines/zonos3-small.md",
        # MLX venv only; the weights are a Model Catalogue download.
        required_bytes=3 * _GIB,
        dependency_bytes=2 * _GIB,
        temporary_free_bytes=2 * _GIB,
        disk_confidence="estimated",
        installed_probe=_zonos3_small_installed,
    ),
    "ace-music-flash": SidecarSpec(
        engine_id="ace-music-flash",
        display_name="ACE Music v1 Flash",
        repo_url="https://github.com/ACE-Music/ACE-Music-V1-Flash.git",
        tarball_url="https://github.com/ACE-Music/ACE-Music-V1-Flash/archive/929bfb7546387d5b4a5ef3135612af0c768a3977.tar.gz",
        checkout_dirname="ACE-Music-V1-Flash",
        env_var="OMNIVOICE_ACE_MUSIC_DIR",
        probe_module="acemusic.generate",
        source_revision="929bfb7546387d5b4a5ef3135612af0c768a3977",
        source_required_path="acemusic/generate.py",
        venv_args=("--python", "3.12"),
        # The pytorch extra brings torch, flash-linear-attention for the DiT and
        # compressed-tensors for the captured-graph language model.
        install_args=("-e", "{checkout}[mlx]") if ace_music.MLX else ("-e", "{checkout}[pytorch]"),
        rocm_torch="" if ace_music.MLX else "torch==2.14.0+rocm7.2",
        weights_repo_id=ace_music.REPO,
        weights_manifest=tuple(ace_music.WEIGHTS),
        weights_manifest_legacy=tuple(ace_music.CORE_WEIGHTS) if not ace_music.MLX else (),
        weights_revision="24af681c6be59f85cca8213a898de2e0b854ea04",
        weights_config_names=("config.json",),
        weights_allow_patterns=("LICENSE", "LICENSE-APACHE-2.0.txt", "config.json",
                                "decoder/*", "dit/*", f"{ace_music.LM}/*")
                               + (() if ace_music.MLX else ("lm-int4/*",)),
        docs_path="docs/engines/ace-music-flash.md",
        host_supported=_no_intel_mac(
            "ACE Music v1 Flash needs a PyTorch version that has no Intel Mac build."
        ),
        required_bytes=(13 if ace_music.MLX else 23) * _GIB,
        weights_bytes=sum(size for _, size in ace_music.WEIGHTS),
        dependency_bytes=(2 if ace_music.MLX else 8) * _GIB,
        temporary_free_bytes=2 * _GIB,
        disk_confidence="estimated",
    ),
    # MOSS-SoundEffect v2.0 (#3577): text to sound effects, not speech. Upstream
    # pins numpy==1.26.4 / transformers==4.57.1 and CUDA 12.8 torch 2.9.0, so it
    # gets its own Python 3.12 venv; the weights are the diffusers-style v2.0
    # repository, downloaded only when the user clicks Install.
    "moss-soundeffect": _SFX_MLX_SPEC if moss_sfx.MLX else _SFX_CUDA_SPEC,
    # PyPI packages rather than repositories: nothing to clone, and the managed
    # root holds only the engine's own venv. The pins are the app's own
    # optional extras (a test ties the two together), so the engine runs the
    # same wheel whichever way it was installed.
    "supertonic3": SidecarSpec(
        engine_id="supertonic3",
        display_name="Supertonic-3",
        repo_url="",
        tarball_url="",
        checkout_dirname="supertonic3",
        env_var="OMNIVOICE_SUPERTONIC3_DIR",
        probe_module="supertonic",
        has_source=False,
        venv_args=("--python", "3.11"),
        install_args=("supertonic==1.3.1",),
        docs_path="docs/engines/supertonic3.md",
        # onnxruntime + numpy + huggingface_hub, no torch. The ~400 MB of
        # weights download on first synthesis into the shared HF cache.
        required_bytes=1 * _GIB,
        installed_probe=_in_app_env("supertonic"),
    ),
    "pockettts": SidecarSpec(
        engine_id="pockettts",
        display_name="PocketTTS",
        repo_url="",
        tarball_url="",
        checkout_dirname="pockettts",
        env_var="OMNIVOICE_POCKETTTS_DIR",
        probe_module="pocket_tts",
        has_source=False,
        venv_args=("--python", "3.11"),
        install_args=("pocket-tts==2.1.0",),
        cpu_torch_index=True,
        docs_path="docs/engines/pockettts.md",
        # CPU torch + scipy. The gated weights download on first use.
        required_bytes=3 * _GIB,
        installed_probe=_in_app_env("pocket_tts"),
        host_supported=_no_intel_mac(
            "PocketTTS needs a PyTorch version that has no Intel Mac build."
        ),
    ),
    # Run in a sidecar from its own venv (engines/voxcpm2_subprocess). voxcpm
    # leaves torch unpinned, so the pair is pinned here; each build of it was
    # resolved with voxcpm==2.0.3 on 2026-09-10 (Windows and Linux: +cu128 and
    # +cpu; Apple Silicon: plain). Weights download on first synthesis.
    # voxcpm -> wetext -> kaldifst, which has no MSVC-buildable sdist (openfst
    # uses __builtin_ctzll, #4316) and published 1.9.1's sdist before its wheels.
    # The pin is a release whose wheels cover every host, and --only-binary makes
    # a missing wheel fail fast instead of compiling from source.
    "voxcpm2": SidecarSpec(
        engine_id="voxcpm2",
        display_name="VoxCPM2",
        repo_url="",
        tarball_url="",
        checkout_dirname="voxcpm2",
        env_var="OMNIVOICE_VOXCPM2_DIR",
        probe_module="voxcpm",
        has_source=False,
        venv_args=("--python", "3.11"),
        install_args=("voxcpm==2.0.3", "kaldifst==1.9.0", "--only-binary", "kaldifst"),
        torch_pins=("torch==2.11.0", "torchaudio==2.11.0"),
        docs_path="docs/engines/voxcpm2.md",
        # CUDA torch (~5 GB unpacked) + transformers.
        required_bytes=10 * _GIB,
        installed_probe=_in_app_env("voxcpm"),
        host_supported=_no_intel_mac(
            "VoxCPM2 needs a PyTorch version that has no Intel Mac build."
        ),
    ),
    # Qwen3-TTS Base on CUDA (#4694). faster-qwen3-tts pins transformers>=5.15.1
    # and accelerate==1.12.0 through qwen-tts-hf; the server's newer
    # transformers fails to load the checkpoint (`_from_auto`), so the engine
    # gets its own venv instead of shadowing the app's packages. The 4.3 GB
    # Base checkpoint is its own Model Catalogue row; generation never downloads.
    "qwen3-tts": SidecarSpec(
        engine_id="qwen3-tts",
        display_name="Qwen3-TTS Base (CUDA)",
        repo_url="",
        tarball_url="",
        checkout_dirname="qwen3-tts",
        env_var="OMNIVOICE_QWEN3_TTS_DIR",
        probe_module="faster_qwen3_tts",
        has_source=False,
        venv_args=("--python", "3.11"),
        install_args=(
            "faster-qwen3-tts==0.5.4", "qwen-tts-hf==0.1.1.post1",
            "transformers==5.15.1", "accelerate==1.12.0",
        ),
        torch_pins=("torch==2.10.0", "torchaudio==2.10.0"),
        host_supported=_qwen3_tts_host,
        docs_path="docs/engines/qwen3-tts.md",
        # CUDA torch (~5 GB unpacked) + transformers + gradio/librosa.
        required_bytes=10 * _GIB,
        dependency_bytes=8 * _GIB,
        disk_confidence="estimated",
        # Only the engine's own venv counts: a manual install in the app's
        # environment is what this installer replaces, so it must not hide the
        # Install button (the in-process engine still serves it meanwhile).
        installed_probe=lambda: _own_venv_installed("OMNIVOICE_QWEN3_TTS_DIR"),
    ),
    # Upstream is unpinned and its entry point has moved before (#1287), so the
    # install pins a reviewed commit (2026-09-06) and the sidecar drives the
    # runtime that commit ships (moss_tts_nano_runtime.NanoTTSService). Its
    # pyproject pins torch==2.7.0 exactly, so the CUDA index yields +cu128.
    "moss-tts-nano": SidecarSpec(
        engine_id="moss-tts-nano",
        display_name="MOSS-TTS-Nano",
        repo_url="https://github.com/OpenMOSS/MOSS-TTS-Nano.git",
        tarball_url=(
            "https://github.com/OpenMOSS/MOSS-TTS-Nano/archive/"
            "8b7bcc9341b3b4ef3a3a58ba1338a7d85ff133eb.tar.gz"
        ),
        checkout_dirname="MOSS-TTS-Nano",
        env_var="OMNIVOICE_MOSS_TTS_NANO_DIR",
        probe_module="moss_tts_nano_runtime",
        probe_code=(
            "import moss_tts_nano_runtime, torchaudio\n"
            "if not torchaudio.list_audio_backends():\n"
            "    raise RuntimeError('torchaudio has no I/O backend (install soundfile)')"
        ),
        source_revision="8b7bcc9341b3b4ef3a3a58ba1338a7d85ff133eb",
        source_required_path="moss_tts_nano_runtime.py",
        docs_path="docs/engines/moss-tts-nano.md",
        venv_args=("--python", "3.11"),
        # Upstream's pyproject pins torchaudio==2.7.0 but ships no I/O backend
        # — torchaudio 2.7 dispatches load/save to soundfile/torchcodec, and
        # the engine cannot read its own bundled reference clip without one
        # (#2100). Pulling soundfile alongside the editable install keeps
        # every audio read inside this engine's own venv.
        install_args=("-e", "{checkout}", "soundfile"),
        install_revision="audio-backend-v1",
        uses_cuda_index=True,
        # Upstream pins torch/torchaudio==2.7.0; a ROCm host takes +rocm6.3.
        upstream_torch="2.7.0",
        # torch 2.7 (CUDA build on NVIDIA hosts) + transformers + onnxruntime.
        # The model and its audio tokenizer download on first synthesis.
        required_bytes=8 * _GIB,
        installed_probe=_in_app_env("moss_tts_nano"),
        host_supported=_no_intel_mac(
            "MOSS-TTS-Nano pins a PyTorch version that has no Intel Mac build."
        ),
    ),
    # A reviewed commit (2026-05-25) plus the Matcha-TTS submodule it imports.
    # No pyproject: its dependencies come from the trimmed requirements file,
    # and like upstream's example.py the sidecar puts the checkout and
    # third_party/Matcha-TTS on sys.path. Only the CosyVoice 3 weights it loads
    # are downloaded (about 5.4 of 9.8 GB).
    "cosyvoice": SidecarSpec(
        engine_id="cosyvoice",
        display_name="CosyVoice 3",
        repo_url="https://github.com/FunAudioLLM/CosyVoice.git",
        tarball_url=(
            "https://github.com/FunAudioLLM/CosyVoice/archive/"
            "074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc.tar.gz"
        ),
        checkout_dirname="CosyVoice",
        env_var="OMNIVOICE_COSYVOICE_DIR",
        probe_module="cosyvoice",
        probe_code=(
            "import os, sys; c = {checkout_repr}; "
            "sys.path[:0] = [c, os.path.join(c, 'third_party', 'Matcha-TTS')]; "
            "from cosyvoice.cli.cosyvoice import AutoModel; "
            "import cosyvoice.dataset.processor; import matcha.utils"
        ),
        source_revision="074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc",
        source_manifest="requirements.txt",
        source_required_path="cosyvoice/cli/cosyvoice.py",
        extra_sources=(
            ExtraSource(
                path="third_party/Matcha-TTS",
                revision="dd9105b34bf2be2230f4aa1e4769fb586a3c824e",
                tarball_url=(
                    "https://github.com/shivammehta25/Matcha-TTS/archive/"
                    "dd9105b34bf2be2230f4aa1e4769fb586a3c824e.tar.gz"
                ),
                required_path="matcha/__init__.py",
            ),
            ExtraSource(
                path="third_party/PyWorld",
                revision="f31ad88d543fdaebbda2d0c9a5e4d4f991ae0b6c",
                tarball_url="https://github.com/JeremyCCHsu/Python-Wrapper-for-World-Vocoder/archive/f31ad88d543fdaebbda2d0c9a5e4d4f991ae0b6c.tar.gz",
                required_path="pyworld/__init__.py",
            ),
            ExtraSource(
                path="third_party/PyWorld/lib/World",
                revision="d625e7608ca23a870018f01e7c562ac683d9847f",
                tarball_url="https://github.com/mmorise/World/archive/d625e7608ca23a870018f01e7c562ac683d9847f.tar.gz",
                required_path="src/dio.cpp",
            ),
        ),
        venv_args=("--python", "3.11"),
        # The pinned transformers has no Python 3.10 release: a repair of an
        # older environment rebuilds it.
        compatible_python=("3.11",),
        install_args=("-r", _COSYVOICE_REQUIREMENTS, *_pyworld_install_args()),
        install_revision="python311-v7",
        torch_pins=("torch==2.7.0", "torchaudio==2.7.0"),
        weights_repo_id="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
        weights_revision="29e01c4e8d000f4bcd70751be16fa94bf3d85a18",
        weights_subdir="pretrained_models/Fun-CosyVoice3-0.5B",
        weights_config_names=("cosyvoice3.yaml",),
        # Also a Model Catalogue download used by the in-process engine.
        weights_catalogue_download=True,
        weights_allow_patterns=(
            "cosyvoice3.yaml", "config.json", "configuration.json",
            "campplus.onnx", "speech_tokenizer_v3.onnx",
            "llm.pt", "flow.pt", "hift.pt", "CosyVoice-BlankEN/*",
        ),
        docs_path="docs/engines/cosyvoice.md",
        # ~0.1 GB source + ~7 GB venv (CUDA torch) + ~5.4 GB weights.
        required_bytes=14 * _GIB,
        weights_bytes=6 * _GIB,
        dependency_bytes=7 * _GIB,
        installed_probe=_in_app_env("cosyvoice"),
        host_supported=_no_intel_mac(
            "CosyVoice 3 needs a PyTorch version that has no Intel Mac build."
        ),
    ),
    # Cohere Transcribe 2 Nano (#4814): a pure PyPI engine that
    # pins its own transformers build, apart from the app's, so the venv
    # holds only the engine's own dependency set. The weights are NOT fetched
    # here: they ride the normal Model Catalogue snapshot (models.yaml,
    # engines: [cohere-transcribe]), which the backend resolves to a local
    # path and hands the sidecar at spawn.
    "cohere-transcribe": SidecarSpec(
        engine_id="cohere-transcribe",
        display_name="Cohere Transcribe 2 (Nano)",
        repo_url="",
        tarball_url="",
        checkout_dirname="cohere-transcribe",
        env_var="OMNIVOICE_COHERE_TRANSCRIBE_DIR",
        probe_module="transformers",
        probe_code="import transformers, torch",
        has_source=False,
        venv_args=("--python", "3.11"),
        install_args=("-r", _COHERE_TRANSCRIBE_REQUIREMENTS),
        torch_pins=("torch==2.11.0", "torchaudio==2.11.0"),
        docs_path="docs/engines/cohere-transcribe-nano.md",
        # CUDA torch (~5 GB unpacked) + transformers[torch,audio]; weights
        # come from the Model Catalogue and are not part of this estimate.
        required_bytes=10 * _GIB,
        dependency_bytes=8 * _GIB,
        temporary_free_bytes=8 * _GIB,
        disk_confidence="estimated",
        host_supported=_no_intel_mac(
            "Cohere Transcribe 2 pins a PyTorch version that has no Intel Mac build."
        ),
    ),
}


class HostUnsupported(RuntimeError):
    """The one-click install cannot work on this machine. The message is a
    VoiceStudio-owned sentence from the spec, safe to show the user."""


def host_support(spec: SidecarSpec) -> tuple[bool, str]:
    """Whether *spec*'s install can work here. A probe that raises counts as
    unsupported: offering a button that fails is worse than not offering it."""
    try:
        ok, why = spec.host_supported()
    except Exception:  # noqa: BLE001
        return False, (
            f"Could not check whether {spec.display_name} can be installed on "
            f"this machine. Its guide ({spec.docs_path}) has the manual steps."
        )
    return bool(ok), (why or "")


def installable_engine_ids() -> frozenset[str]:
    """Engines that get an Install button on THIS host."""
    return frozenset(eid for eid, spec in SPECS.items() if host_support(spec)[0])


def _expand(value: str, checkout: Path) -> str:
    return value.replace("{checkout_uri}", checkout.resolve().as_uri()).replace(
        "{checkout_repr}", repr(str(checkout))
    ).replace(
        "{checkout}", str(checkout)
    )


#: Every recipe, also the ones for another kind of computer than this one.
ALL_SPECS = (*(s for s in SPECS.values() if s.engine_id != "moss-soundeffect"), _SFX_CUDA_SPEC, _SFX_MLX_SPEC)


def get_spec(engine_id: str) -> Optional[SidecarSpec]:
    return SPECS.get(engine_id)


def persistent_env_vars() -> set[str]:
    """Env vars the provisioner persists — merged into the Settings env-var
    allowlist (api.routers.system.PERSISTENT_KEYS) so users can inspect or
    clear them from the same panel as every other persisted var."""
    return {s.env_var for s in SPECS.values()}


# ── Paths ──────────────────────────────────────────────────────────────────


def managed_root(spec: SidecarSpec) -> Path:
    """Per-engine managed install root (checkout lives inside it)."""
    return Path(get_engines_dir(DATA_DIR)) / spec.engine_id


def managed_checkout(spec: SidecarSpec) -> Path:
    from services.sidecar_generations import selected_generation

    root = managed_root(spec)
    return selected_generation(spec, root, os.environ.get(spec.env_var)) or root / spec.checkout_dirname


def _venv_fingerprint(venv_dir: Path) -> Optional[str]:
    """Digest of every file in the venv (path, size, mtime), bytecode aside.

    Equal digests prove no installed package changed. None when that cannot be
    told (no venv, unreadable entry).
    """

    def fail(exc: OSError) -> None:
        raise exc

    digest = hashlib.sha256()
    try:
        for root, dirs, files in os.walk(venv_dir, onerror=fail):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                path = os.path.join(root, name)
                info = os.lstat(path)
                rel = os.path.relpath(path, venv_dir)
                digest.update(f"{rel}\0{info.st_size}\0{info.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    except OSError:
        return None
    return digest.hexdigest()


def _set_marker_aside(checkout: Path) -> None:
    """Keep a valid completion marker, with proof of the venv it vouched for."""
    fingerprint = _venv_fingerprint(checkout / ".venv")
    if fingerprint is None:
        return
    record = {"marker": (checkout / _INSTALL_COMPLETE_MARKER).read_text(encoding="utf-8"),
              "venv": fingerprint}
    (checkout / _PREVIOUS_MARKER).write_text(json.dumps(record), encoding="utf-8")


def _restore_marker(checkout: Path) -> bool:
    """Put a set-aside marker back if the venv is exactly as it was; drop it if
    not. Also covers an app closed mid-repair."""
    aside = checkout / _PREVIOUS_MARKER
    if not aside.is_file():
        return False
    restored = False
    try:
        record = json.loads(aside.read_text(encoding="utf-8"))
        if (not (checkout / _INSTALL_COMPLETE_MARKER).is_file()
                and _venv_python(checkout / ".venv").is_file()
                and _venv_fingerprint(checkout / ".venv") == record["venv"]):
            (checkout / _INSTALL_COMPLETE_MARKER).write_text(record["marker"], encoding="utf-8")
            restored = True
            logger.info("A repair ended before changing %s; the engine stays installed", checkout.name)
        else:
            logger.info("A repair changed %s; it stays marked incomplete", checkout.name)
        aside.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Could not restore the previous install marker", exc_info=True)
    return restored


def _recover_interrupted_repair(engine_id: str, checkout: Path) -> None:
    """:func:`_restore_marker`, unless a repair of this engine is running now."""
    job = _jobs.get(engine_id)
    if not (job and job["state"] == "running"):
        _restore_marker(checkout)


def engine_venv_python(env_var: str) -> Optional[Path]:
    """The interpreter of the install *env_var* points at, if it has one.

    For engines that can live in the app's environment or in a venv of their
    own (PocketTTS, Supertonic-3): they prefer their own, and fall back to the
    app's interpreter for an install made with ``uv sync --extra``.
    """
    env_dir = os.environ.get(env_var)
    if not env_dir:
        return None
    py = _venv_python(Path(env_dir) / ".venv")
    spec = next((s for s in SPECS.values() if s.env_var == env_var), None)
    if spec:
        _recover_interrupted_repair(spec.engine_id, Path(env_dir))
    # The interpreter alone proves nothing: a reinstall that failed partway
    # leaves it behind. The completion marker is written only after the
    # engine's import probe passed in this venv, and removed when a new
    # dependency step starts, so it is the probe's verdict without running a
    # multi-second import on every engine-list refresh.
    if not py.is_file() or not (Path(env_dir) / _INSTALL_COMPLETE_MARKER).is_file():
        return None
    # Apply recipe upgrades only to app-managed environments. External source
    # installations keep their own dependency contract and marker format.
    if spec and Path(env_dir) == managed_checkout(spec):
        if not _install_marker_valid(spec, Path(env_dir)):
            return None
    return py


def _legacy_managed_checkouts(spec: SidecarSpec) -> tuple[Path, ...]:
    """App-owned predecessor checkouts retained during in-place upgrades."""
    if spec.engine_id == "indextts2":
        return (managed_root(spec) / "index-tts",)
    return ()


def _venv_python(venv_dir: Path) -> Path:
    """Venv python path, per-OS layout (Windows: Scripts/, POSIX: bin/)."""
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _locate_uv() -> Optional[str]:
    """Find uv: bundled (shell-set OMNIVOICE_BUNDLED_UV) first, then PATH.

    Same resolution order as engines.indextts.bootstrap._locate_uv — the
    canonical uv-resolution pattern for sidecar venvs.

    The desktop shell sets OMNIVOICE_BUNDLED_UV because PATH alone cannot find
    the packaged uv: it ships in the app's own resources directory, which is on
    nobody's PATH, and a GUI launch does not inherit the shell's PATH additions
    either (#2215). Without it every sidecar installer fails preflight on a
    clean install even though the binary is right there in the bundle.
    """
    bundled = os.environ.get("OMNIVOICE_BUNDLED_UV")
    if bundled and Path(bundled).is_file():
        return bundled
    return shutil.which("uv")


# ── uv volume co-location ──────────────────────────────────────────────────
#
# uv keeps its wheel cache (and managed Pythons) under the OS cache/data
# roots on the SYSTEM drive (%LOCALAPPDATA%\uv\cache, ~/.cache/uv, …). When a
# sidecar venv lives on a different volume — DATA_DIR on D:, portable mode —
# every wheel (the sidecar's own multi-GB torch included) is downloaded and
# unpacked on the system drive first and then cross-volume *copied* into the
# venv (hardlinks can't cross volumes): the system drive silently needs as
# much space as the whole install and fills up even though the user pointed
# the install at another drive precisely because C: was tight (Discord
# report, tarbol6457 — same class as the Tauri bootstrap fix in
# frontend/src-tauri/src/setup.rs::uv_env_overrides_for).


def _nearest_existing(path: Path) -> Path:
    """Deepest existing ancestor of *path* (the target may not exist yet)."""
    p = Path(path).absolute()
    while not p.exists():
        parent = p.parent
        if parent == p:
            break
        p = parent
    return p


def _same_volume(a: Path, b: Path) -> bool:
    """True when *a* and *b* live on the same filesystem/volume.

    Windows drive letters, POSIX mount points, and not-yet-created targets
    (compared via their nearest existing ancestor) are all handled by
    ``st_dev``. Errs on ``True`` (→ no env override) when it can't tell, so a
    probe failure can never change behavior for default installs.
    """
    try:
        return os.stat(_nearest_existing(a)).st_dev == os.stat(_nearest_existing(b)).st_dev
    except OSError:
        return True


def _default_uv_cache_root() -> Path:
    """Volume anchor of uv's default cache (mirrors uv's platform defaults).

    Only the VOLUME matters — the exact subpath never has to match uv's."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "uv"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "uv"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "uv"


_PACKAGE_STORE_RE = re.compile(r"[\\/]Packages[\\/][^\\/]+[\\/]LocalCache(?:[\\/]|$)", re.I)


def _package_store_folder(folder: "Path | str") -> Optional[str]:
    """Where files written to *folder* really land, when Windows redirects them.

    A Microsoft Store (MSIX) app's new AppData files go into its package folder
    while junctions keep the unredirected path, which breaks uv's version links
    and managed Python (#4835). ``None`` for every folder that is not redirected.
    """
    if sys.platform != "win32":
        return None
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        handle, probe = tempfile.mkstemp(dir=folder, prefix=".store-probe-")
        os.close(handle)
        try:
            real = os.path.dirname(os.path.realpath(probe))
        finally:
            os.remove(probe)
    except OSError:
        return None
    redirected = _PACKAGE_STORE_RE.search(real) and not _PACKAGE_STORE_RE.search(str(folder))
    return real if redirected else None


def uv_subprocess_env(cache_parent: Path) -> "dict[str, str]":
    """Environment for ``uv`` subprocesses that install into *cache_parent*'s volume.

    Always a copy of ``os.environ`` with ``UV_NO_CONFIG=1``: an engine's
    install resolves its own requirements, never VoiceStudio's. The backend
    runs inside the app's tree, so uv would otherwise discover the app's
    ``pyproject.toml`` and apply its ``[tool.uv] constraint-dependencies``
    (``torch==2.8.0``) to the engine's venv. An engine pinning another torch
    (MOSS-TTS-v1.5, Confucius4) could then never resolve, and one that pins
    none got the app's torch instead of its own. Mirrors still apply: they
    arrive as ``UV_INDEX_URL``, an environment variable, not a config file.

    When uv's default cache is on another volume than *cache_parent*, the
    copy also places the *unset* one(s) of ``UV_CACHE_DIR`` /
    ``UV_PYTHON_INSTALL_DIR`` placed inside *cache_parent*, so downloads, the
    unpacked wheel cache, managed Pythons, and the venv all stay on the
    target volume — and same-volume hardlink installs work again. The two
    variables are independent (mirrors ``uv_env_overrides_for`` in
    ``frontend/src-tauri/src/setup.rs``): a user-pinned value is never
    overridden, but pinning one must not leave the other's multi-GB state on
    the system drive.

    Canonical helper for every sidecar/engine bootstrap (like ``_locate_uv``):
    pass the directory that should hold the shared ``.uv-cache`` — typically
    the common parent of the engine venvs on that volume.
    """
    env = dict(os.environ)
    env["UV_NO_CONFIG"] = "1"
    # A Store app cannot use uv's default AppData folders either (#4835).
    store = _package_store_folder(cache_parent)
    appdata = env.get("APPDATA")
    redirected = store or (appdata and _package_store_folder(appdata))
    if redirected:
        logger.info("Windows redirects AppData for this Store app; keeping uv's files in its own folder")
        cache_parent = Path(store or cache_parent)
    elif _same_volume(cache_parent, _default_uv_cache_root()):
        return env
    if not env.get("UV_CACHE_DIR"):  # explicit user choice always wins
        env["UV_CACHE_DIR"] = str(Path(cache_parent) / ".uv-cache")
    if not env.get("UV_PYTHON_INSTALL_DIR"):
        env["UV_PYTHON_INSTALL_DIR"] = str(Path(cache_parent) / ".uv-python")
    return env


# ── Disk preflight ─────────────────────────────────────────────────────────


def _dir_size_bytes(path: Path) -> int:
    """Best-effort recursive size (bytes already spent by a partial install)."""
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    continue
    except OSError:
        pass  # unreadable dir — treat as zero bytes spent
    return total


def _preserved_install_bytes(spec: SidecarSpec, checkout: Path) -> tuple[int, int]:
    """Return bytes preserved for the final install and dependency peak.

    Resumable weights reduce the final download requirement, but they do not
    reduce uv's separate environment-build peak. Only source and a usable
    existing venv count against that peak.
    """
    if not _source_present(spec, checkout):
        return 0, 0

    weights_dir = checkout / spec.weights_subdir
    weights = _dir_size_bytes(weights_dir) if spec.weights_repo_id else 0
    venv_dir = checkout / ".venv"
    venv = _dir_size_bytes(venv_dir)
    source = max(0, _dir_size_bytes(checkout) - weights - venv)
    usable_venv = venv if _venv_python(venv_dir).is_file() else 0
    return source + usable_venv + weights, source + usable_venv


def disk_free_bytes(path: Path) -> int:
    """Free bytes on the volume backing *path* (nearest existing ancestor).
    Never raises; 0 when the volume can't be probed."""
    try:
        p = path.resolve()
        while not p.exists():
            parent = p.parent
            if parent == p:
                break
            p = parent
        return int(shutil.disk_usage(str(p)).free)
    except Exception:
        return 0


def disk_space_error(spec: SidecarSpec, *, job: Optional[dict] = None) -> Optional[str]:
    """Actionable message when the estimated remaining install won't fit
    (needs X + headroom Y, have Z — same shape as the model-install guard);
    ``None`` when it fits or the volume can't be probed."""
    root = managed_root(spec)
    # A preserved predecessor is not a partial copy of the new install: the
    # upgrade needs its full space until the new sidecar is verified.
    checkout = managed_checkout(spec)
    # Credit only bytes the later steps preserve. An invalid layout or revision
    # marker makes _step_fetch_source delete the whole checkout.
    preserved, dependency_peak_credit = _preserved_install_bytes(spec, checkout)
    remaining = max(0, spec.required_bytes - preserved)
    rocm_args = _spec_rocm_torch_args(spec)
    if (rocm_args is not None or
            (spec.engine_id == "dots-tts" and _rocm_index_url() is not None)):
        from services.rocm_sidecar_index import rocm_minimum_install_bytes

        torch_pin = next((arg for arg in rocm_args or () if arg.startswith("torch==")), None)
        version = torch_pin.split("==", 1)[1].split("+", 1)[0] if torch_pin else None
        remaining = max(remaining, rocm_minimum_install_bytes(spec.required_bytes, preserved, version))
    if spec.temporary_free_bytes is not None:
        # Resumable model weights are unrelated to uv's dependency-build peak.
        remaining = max(
            remaining,
            max(0, spec.temporary_free_bytes - dependency_peak_credit),
        )
    free = disk_free_bytes(root)
    if free <= 0:
        return None  # can't probe → never block on missing information
    required = remaining + MIN_FREE_GB * _GIB
    if free >= required:
        return None

    if job is not None:
        job["disk_space"] = {"required": required, "free": free}

    def _gb(n: int) -> str:
        return f"{n / _GIB:.1f} GB"

    return (
        f"Not enough disk space to install {spec.display_name}: it needs about "
        f"{_gb(remaining)} plus {MIN_FREE_GB} GB free headroom ({_gb(required)} total), "
        f"but only {_gb(free)} is free at {root}. Free up space and retry."
    )


# ── Job state ──────────────────────────────────────────────────────────────

STEP_IDS = (
    "preflight",
    "fetch_source",
    "create_venv",
    "install_deps",
    "verify",
    "fetch_weights",
    "persist",
)

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()

from core import activity as _activity  # noqa: E402

_activity.register_probe("engine-installs", lambda: any(
    job.get("state") == "running" for job in list(_jobs.values())))

# Guards each job's log deque: the worker thread appends while the status
# poll copies it, and list() over a deque raises RuntimeError if it mutates
# mid-iteration. One module-level lock is plenty — appends are tiny and at
# most one job runs per engine.
_log_lock = threading.Lock()


class _StepError(Exception):
    """Install-step failure carrying user-facing remediation text."""

    def __init__(self, message: str, remediation: str):
        super().__init__(message)
        self.remediation = remediation


class _DiskFull(_StepError):
    """No other source is tried after this: each would write more."""


class _InstallCancelled(BaseException):
    """The user stopped the install. Not an ``Exception``: no retry, fallback
    source or error report may treat it as a failure to recover from."""


#: How soon a running program notices a cancel.
_CANCEL_POLL_S = 0.5


def _check_cancelled(job: dict) -> None:
    cancel = job.get("_cancel")
    if cancel is not None and cancel.is_set():
        raise _InstallCancelled


def _pause(job: dict, seconds: float) -> None:
    """The wait before a retry, ended early by a cancel."""
    cancel = job.get("_cancel")
    if cancel is None:
        time.sleep(seconds)
    else:
        cancel.wait(seconds)
        _check_cancelled(job)


def _new_job(engine_id: str) -> dict:
    return {
        "engine_id": engine_id,
        "state": "running",
        # True from the user's cancel until the job has stopped.
        "cancelling": False,
        "_cancel": threading.Event(),
        "steps": [{"id": s, "state": "pending", "detail": None} for s in STEP_IDS],
        "log": deque(maxlen=_LOG_MAX_LINES),
        "error": None,
        "remediation": None,
        "weights_progress": None,
        "started_at": time.time(),
        "finished_at": None,
    }


def _job_step(job: dict, step_id: str) -> dict:
    return next(s for s in job["steps"] if s["id"] == step_id)


_DISK_FULL_REMEDIATION = (
    "The disk is full. Free up space (or move VoiceStudio's data directory to a "
    "larger volume), then re-run the install — it resumes from where it stopped."
)


def _redact(exc: BaseException) -> str:
    """Exception text with home-directory paths and tokens scrubbed, since a
    step error is persisted in the job record and log."""
    from core.failure import sanitize

    return sanitize(str(exc))


def _is_disk_full(exc: BaseException) -> bool:
    from core.failure import is_disk_full_error

    return is_disk_full_error(exc)


def _output_shows_disk_full(lines: Iterable[str]) -> bool:
    """uv reports a full volume only as output text with a bare non-zero exit.
    Pass the failing process's own output, never the shared job log: an earlier
    step's recovered "No space left" line must not relabel a later failure."""
    from core.failure import is_disk_full_error

    return is_disk_full_error("\n".join(lines))


# Output a source build prints when no C/C++ compiler is installed. CosyVoice
# builds PyWORLD from source (except on Windows x64) and dots.tts builds pynini, so on a machine
# without build tools the one-click install died with only "a network hiccup,
# re-run" (#3423). Lower-cased substrings from setuptools/distutils, MSVC
# detection, Xcode's stub tools and meson/CMake.
_MISSING_COMPILER_MARKERS = (
    "microsoft visual c++ 14.0 or greater is required",
    "unable to find vcvarsall.bat",
    "unable to find a compatible visual studio installation",
    "xcrun: error: invalid active developer path",
    "no developer tools were found",
    "unable to execute 'gcc'",
    "unable to execute 'g++'",
    "unable to execute 'c++'",
    "command 'gcc' failed: no such file",
    "command 'g++' failed: no such file",
    "command 'c++' failed: no such file",
    "unknown compiler(s)",
    "no cmake_cxx_compiler could be found",
    "no cmake_c_compiler could be found",
)


def _flat_output(lines: Iterable[str]) -> str:
    """Output as one lower-case line, so a wrapped message still matches.

    Build tools wrap long messages ("... 14.0 or greater is\\n required", #4559),
    and uv also draws its error tree (``│``, ``├─▶``) through the wrapped text.
    """
    return " ".join(re.sub(r"[│├╰─▶×]", " ", " ".join(lines)).split()).lower()


def _output_shows_missing_compiler(lines: Iterable[str]) -> bool:
    """True when a failing build's own output says no compiler is installed."""
    text = _flat_output(lines)
    return any(marker in text for marker in _MISSING_COMPILER_MARKERS)


# Failures that pass on their own: a dropped connection, a server hiccup, or (on
# Windows) antivirus / the indexer holding a file that was just written.
_RETRY_DELAY_S = 3.0
_TRANSIENT_NETWORK_MARKERS = (
    "error sending request",
    "connection reset",
    "connection closed before",
    "connection error",
    "connectionerror",
    "operation timed out",
    "read timed out",
    "error decoding response body",
    "end of file before message length",
    "http status server error",
    "429 too many requests",
    "dns error",
)
# An untrusted issuer, which a proxy or antivirus causes; not an expired
# certificate (the clock) or a wrong host name.
_UNTRUSTED_CERTIFICATE = re.compile(
    r"unknown ?issuer|unable to get local issuer|self[- ]signed certificate")
# Either one set by the user is their choice; uv rejects an empty value.
_UV_CERTIFICATE_ENV_VARS = ("UV_SYSTEM_CERTS", "UV_NATIVE_TLS")
_CERTIFICATE_REMEDIATION = (
    "A company proxy or antivirus replaces the download server's certificate and "
    "this computer does not trust it either. Ask IT to install its certificate, "
    "turn off HTTPS scanning, or use another network, then re-run the install."
)
_WINDOWS_LOCK_MARKERS = ("(os error 32)", "(os error 5)", "[winerror 32]", "[winerror 5]")
_NETWORK_REMEDIATION = (
    "Check your internet connection, VPN or firewall; behind a proxy, set "
    "HTTPS_PROXY in Settings → Environment. Then re-run the install."
)


def _certificate_untrusted(lines: Iterable[str]) -> bool:
    return bool(_UNTRUSTED_CERTIFICATE.search(_flat_output(lines)))


def _packages_unreachable(lines: Iterable[str]) -> bool:
    """Whether uv failed because the package servers are down or blocked here."""
    # A firewall's own answer; trying the same server again would not help.
    blocked = any(m in _flat_output(lines) for m in ("403 forbidden", "451 unavailable"))
    return blocked or _transient_cause(lines) == "network"


def _transient_cause(lines: Iterable[str]) -> Optional[str]:
    """``"network"``, ``"file-lock"`` or None for a failed step's own output."""
    text = _flat_output(lines)
    if sys.platform == "win32" and any(m in text for m in _WINDOWS_LOCK_MARKERS):
        return "file-lock"
    if any(m in text for m in _TRANSIENT_NETWORK_MARKERS):
        return "network"
    return None


def _failed_package(lines: Iterable[str]) -> "tuple[str, str] | None":
    """``(reason, remedy)`` when a package itself is the problem, else None.

    Running the install again gives the same answer, so these must not read as a
    network failure. The wording is uv's own (0.11).
    """
    text = _flat_output(lines)
    if "hash mismatch for" in text:
        return "a downloaded package does not match its expected checksum", (
            "The file was changed on the way (a proxy, antivirus or mirror) or replaced "
            "at its source, so it was not installed. Turn off the mirror or proxy if you "
            "use one, then re-run the install. If it happens again, please report it."
        )
    gone = "http status client error (404" in text or "http status client error (410" in text
    if gone or "no solution found when resolving dependencies" in text:
        return "a package version this engine needs is not available", (
            "Running the install again will not help. Update VoiceStudio and try again. "
            "If you are on the latest version, please report it with this log."
        )
    return None


def _missing_compiler_remediation(platform: str = sys.platform) -> str:
    if platform == "win32":
        tools = (
            "install Visual Studio Build Tools with the \"Desktop development "
            "with C++\" workload (free from Microsoft)"
        )
    elif platform == "darwin":
        tools = "run `xcode-select --install` to add Apple's Command Line Tools"
    else:
        tools = (
            "install your distribution's C++ build tools (for example "
            "`sudo apt install build-essential`)"
        )
    return (
        "This engine builds part of its code on your machine and no C++ "
        f"compiler was found. To fix it, {tools}, then re-run the install. It "
        "resumes from where it stopped."
    )


def _log(job: dict, line: str) -> None:
    """Append one line of install output to the job record and the logger.

    Every streamed line here is raw ``git``/``uv`` output, and uv runs with an
    environment derived from ``os.environ`` (``uv_subprocess_env``) -- so a
    regional-mirror or proxy URL of the form ``https://user:token@host``, which
    the sanctioned-call list explicitly supports, is echoed back into a log the
    install panel renders and a user may paste into a bug report. Redact before
    either sink, exactly as ``subprocess_backend`` does for sidecar stderr.
    A redaction failure never fails an install, but it never records the raw
    line either: a marker is logged instead.
    """
    line = line.rstrip()
    if not line:
        return
    try:
        from core.scrub import scrub_text

        line = scrub_text(line)
    except Exception:  # noqa: BLE001 - never fatal, never raw
        # No exc_info: a traceback would add source and home paths to the log.
        logger.debug("Install log redaction unavailable; line withheld")
        line = "***REDACTED*** (install output withheld: redaction unavailable)"
    with _log_lock:
        job["log"].append(line)
    logger.info("[%s install] %s", job["engine_id"], line)


def _serialize_job(job: Optional[dict]) -> Optional[dict]:
    if job is None:
        return None
    out = {k: v for k, v in job.items() if not k.startswith("_")}
    with _log_lock:
        out["log"] = list(job["log"])
    out["steps"] = [dict(s) for s in job["steps"]]
    return out


def _has_entries(path: Path) -> bool:
    try:
        return path.is_dir() and any(path.iterdir())
    except OSError:
        return False


def _manifest_download_bytes(root: Path, manifest: tuple[tuple[str, int], ...]) -> int:
    """Estimate local progress when the Hub callback only reports the initial zero."""
    total = 0
    pending = set()
    for name, size in manifest:
        try:
            total += min(size, (root / name).stat().st_size)
        except OSError:
            pending.add(Path(name).parent)
    for folder in pending:
        try:
            for part in (root / ".cache/huggingface/download" / folder).glob("*.incomplete"):
                total += part.stat().st_size
        except OSError:
            continue  # A file can be renamed during polling.
    return total


def get_status(engine_id: str) -> dict:
    """Install state + last/current job for one engine. Cheap (file probes)."""
    spec = get_spec(engine_id)
    if spec is None:
        raise KeyError(engine_id)
    with _jobs_lock:
        job = _serialize_job(_jobs.get(engine_id))
    installed = _healthy(spec, check_rocm=False)
    repair_available = installed and not _healthy(spec)
    checkout = managed_checkout(spec)
    if spec.weights_manifest and job and job["state"] == "running" and job.get("weights_progress"):
        total = sum(size for _, size in spec.weights_manifest)
        done = min(
            total, _manifest_download_bytes(checkout / spec.weights_subdir, spec.weights_manifest)
        )
        job["weights_progress"] = {
            "filename": "download", "downloaded": done, "total": total, "pct": done / total,
        }
    env_dir = os.environ.get(spec.env_var)
    return {
        "engine_id": engine_id,
        "installed": installed,
        "repair_available": repair_available,
        # True when the on-disk install is the app-managed one (uninstallable
        # from the app). A user's own clone is never "managed".
        "managed": bool(
            (checkout.is_dir() and (not env_dir or Path(env_dir) == checkout))
            or (env_dir and Path(env_dir) in _legacy_managed_checkouts(spec))
            # Files an incomplete delete left behind stay ours to delete again.
            or (not env_dir and _has_entries(managed_root(spec)))
        ),
        "install_dir": env_dir or (str(checkout) if checkout.is_dir() else None),
        "job": job,
    }


def _safe_installed(spec: SidecarSpec) -> bool:
    try:
        return bool(spec.installed_probe())
    except Exception:
        return False


def _user_managed_dir(spec: SidecarSpec) -> Optional[Path]:
    """The user's own install dir when the env var points anywhere but the
    app-managed checkout; None for managed/unset (ours to provision)."""
    env_dir = os.environ.get(spec.env_var)
    managed_paths = (managed_checkout(spec), *_legacy_managed_checkouts(spec))
    if env_dir and Path(env_dir) not in managed_paths:
        return Path(env_dir)
    return None


def _healthy(spec: SidecarSpec, *, check_rocm: bool = True) -> bool:
    """A COMPLETE install: for a user-managed dir, trust the engine's own
    probe (their clone, their layout); for the app-managed install require
    the venv AND the fully-downloaded weights, so a partial install repairs
    instead of reporting already_installed."""
    if _user_managed_dir(spec) is not None:
        return _safe_installed(spec)
    checkout = managed_checkout(spec)
    if not checkout.is_dir():
        # A working app-managed predecessor stays available to the engine,
        # but the install endpoint must still offer the reviewed 2.5 upgrade.
        env_dir = os.environ.get(spec.env_var)
        if env_dir and Path(env_dir) in _legacy_managed_checkouts(spec):
            return False
        # No managed install at all. A legacy install may still exist (e.g.
        # IndexTTS's old lazy-bootstrap venv under backend/engines/) — trust
        # the engine's own probe so we never re-provision over a working one.
        return _safe_installed(spec)
    if not _source_present(spec, checkout):
        return False
    if _venv_broken(checkout / ".venv"):
        return False
    if spec.weights_repo_id and not _weights_present(spec):
        return False
    # A legacy install stays valid (check_rocm=False asks "is it usable?"),
    # but the full health check offers the repair that fetches manifest files
    # added since, such as ACE Music's INT4 language model.
    if check_rocm and spec.weights_manifest_legacy and not _weights_present(spec, complete=True):
        return False
    # Weights left by an earlier run do not prove this run's dependencies
    # finished; only the marker the import probe writes does. IndexTTS
    # predates the marker and keeps its weights check, so no existing install
    # is asked to reinstall.
    if not spec.requires_install_marker:
        # #2371 recipe change: on a host where the installer WOULD place a
        # ROCm torch, a managed venv provisioned before it still carries
        # CUDA wheels that see no AMD GPU — the engine would run on CPU
        # while routing reports acceleration. Offer the repair exactly
        # where it applies (the deps step is idempotent: venv and weights
        # stay, torch is swapped). User-managed clones keep their own
        # layout; every other host keeps "installed means installed".
        if check_rocm and _spec_rocm_torch_args(spec) is not None:
            return _venv_torch_is_rocm(checkout / ".venv")
        return True
    # Same repair for marker-based engines that now take a ROCm torch on this
    # host: a venv provisioned before still carries the CUDA/CPU wheel.
    if check_rocm and _spec_rocm_torch_args(spec) is not None and not _venv_torch_is_rocm(checkout / ".venv"):
        return False
    return _install_marker_valid(spec, checkout)


def _install_marker_valid(spec: SidecarSpec, checkout: Path) -> bool:
    """Share the completion verdict between inventory and runtime selection."""
    _recover_interrupted_repair(spec.engine_id, checkout)
    marker = checkout / _INSTALL_COMPLETE_MARKER
    if not spec.install_revision:
        return marker.is_file()
    try:
        lines = marker.read_text(encoding="utf-8").splitlines()
        accepted = {spec.install_revision}
        # v5 changed only requirements comments and external Torch selection,
        # v6 raised transformers past a flaw in its `serve` command, which
        # VoiceStudio never runs, v7 raised pyarrow past a flaw in reading
        # Brotli-compressed files, which the engine only does for training data.
        # Keep them all working instead of asking for a
        # multi-GB reinstall; _healthy separately enforces HIP on AMD.
        if spec.engine_id == "cosyvoice" and spec.install_revision == "python311-v7":
            accepted.update(("security-floors-v4", "rocm-routing-v5", "python311-v6"))
        return len(lines) == 2 and lines[0] == spec.probe_module and lines[1] in accepted
    except (OSError, UnicodeError):
        return False


# Settings and the install worker must agree on the running and next-start
# checkout. The preferences lock alone only protects the file.
_selection_lock = threading.RLock()


def save_selection(key: str, value: str) -> None:
    """Save a managed or desktop-authorized sidecar folder, or clear it."""
    from core import prefs
    with _selection_lock:
        if value:
            prefs.set_(f"env.{key}", value)
            os.environ[key] = value
        else:
            prefs.delete(f"env.{key}")
            os.environ.pop(key, None)


def _persist(spec: SidecarSpec) -> None:
    """Point the engine at the managed checkout: process env for immediate
    use, prefs.json ``env.*`` for the next launch, and invalidate the
    engine's memoised venv resolution so it re-probes without a restart."""
    checkout = managed_checkout(spec)
    save_selection(spec.env_var, str(checkout))
    try:
        spec.invalidate()
    except Exception:
        pass  # best-effort cache invalidation — the env var is already set
    from services.sidecar_revisions import advance
    advance(spec.engine_id)


class EngineBeingRemoved(RuntimeError):
    """An install or repair was asked for while the engine's files are deleted."""


def start_install(engine_id: str) -> dict:
    """Start (or report) the install job for *engine_id*.

    Returns ``{"status": "started"|"already_running"|"already_installed", ...}``.
    Raises KeyError for an engine with no sidecar spec.
    """
    spec = get_spec(engine_id)
    if spec is None:
        raise KeyError(engine_id)
    ok, why = host_support(spec)
    if not ok:
        raise HostUnsupported(why)
    from services import engine_removal

    with _jobs_lock:
        existing = _jobs.get(engine_id)
        if existing and existing["state"] == "running":
            return {"status": "already_running", "engine": engine_id}
        # Never write into a checkout that a delete is removing.
        if engine_removal.is_removing(engine_id):
            raise EngineBeingRemoved(engine_id)
        # A healthy install (user-managed or app-managed) never reinstalls;
        # a PARTIAL managed install falls through so the job repairs it.
        if _healthy(spec):
            # Self-heal: a healthy MANAGED install whose env var was lost
            # (e.g. prefs.json wiped) just needs re-pointing, not a reinstall.
            if (
                _user_managed_dir(spec) is None
                and _venv_python(managed_checkout(spec) / ".venv").is_file()
                and not _safe_installed(spec)
            ):
                _persist(spec)
            return {"status": "already_installed", "engine": engine_id}
        job = _new_job(engine_id)
        job["_expected_env"] = os.environ.get(spec.env_var)
        job["_preserve_existing"] = _healthy(spec, check_rocm=False)
        _jobs[engine_id] = job
    from core import diagnostic_reports
    # The user-started install owns its observed grant through subprocess
    # completion and output-drain cleanup, including an explicitly OFF owner.
    th = threading.Thread(
        target=diagnostic_reports.bind_callable(_run_install), args=(spec, job),
        name=f"sidecar-install-{engine_id}", daemon=True,
    )
    th.start()
    return {"status": "started", "engine": engine_id}


def cancel_install(engine_id: str) -> dict:
    """Ask the running install to stop; it ends as ``cancelled`` shortly after.

    Finished downloads are kept, so installing again continues from them. A
    repair built beside a working engine is removed, like a failed one, and the
    engine is left as it was. An install that is already complete is still saved.
    Returns ``{"status": "cancelling"|"not_running", ...}``.
    """
    if get_spec(engine_id) is None:
        raise KeyError(engine_id)
    with _jobs_lock:
        job = _jobs.get(engine_id)
        if not job or job["state"] != "running" or job.get("_committing"):
            return {"status": "not_running", "engine": engine_id}
        job["cancelling"] = True
        job["_cancel"].set()
    return {"status": "cancelling", "engine": engine_id}


# Windows will not delete a file with the read-only attribute set.
_READ_ONLY_FILES_BLOCK_DELETE = os.name == "nt"


def _remove_tree(path: Path) -> None:
    """Best-effort recursive delete that also removes read-only files.

    Windows marks git pack files read-only, so ``rmtree(ignore_errors=True)``
    leaves ``.git`` behind. Anything still locked by another process stays, for
    the caller to report.
    """
    def _writable(func: Callable, target: str, _exc) -> None:
        # Only a removal is retried: rmtree also reports os.open/os.scandir
        # failures here, and those need arguments this callback does not have.
        if func not in (os.unlink, os.remove, os.rmdir):
            return
        try:
            # A read-only folder blocks deleting its entries (POSIX); it is
            # inside the tree being removed. Only Windows refuses to delete a
            # read-only file itself; on POSIX a file's mode lives on its inode,
            # shared with any hard link outside the tree, so it is left alone.
            # A symlink is never chmodded: chmod would follow it to the target
            # (a venv's python -> the shared interpreter).
            parent = os.path.dirname(target)
            if parent:
                os.chmod(parent, stat.S_IRWXU)
            if _READ_ONLY_FILES_BLOCK_DELETE and not os.path.islink(target):
                os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            # Still locked by another process: leave it, uninstall reports it.
            return

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_writable)
    else:
        shutil.rmtree(path, onerror=_writable)


def uninstall(engine_id: str) -> dict:
    """Remove the app-managed install and clear the persisted path.

    Refuses to touch a user-managed install (env var pointing anywhere but
    the managed checkout) — those were never ours to delete.
    """
    spec = get_spec(engine_id)
    if spec is None:
        raise KeyError(engine_id)
    with _jobs_lock:
        job = _jobs.get(engine_id)
        if job and job["state"] == "running":
            return {"status": "install_in_progress", "engine": engine_id}
    env_dir = os.environ.get(spec.env_var)
    checkout = managed_checkout(spec)
    managed_paths = (checkout, *_legacy_managed_checkouts(spec))
    if env_dir and Path(env_dir) not in managed_paths:
        return {
            "status": "not_managed",
            "engine": engine_id,
            "detail": (
                f"{spec.display_name} points at {env_dir}, which VoiceStudio did not "
                f"install. Remove that directory yourself if you want it gone, or "
                f"clear {spec.env_var} in Settings."
            ),
        }
    # The caller stops the engine's sidecar first and keeps requests away
    # meanwhile (``subprocess_backend.exclusive_engine``): a running sidecar
    # holds its interpreter and weights open, which locks them on Windows.
    root = managed_root(spec)
    removed = root.is_dir()
    if removed:
        _remove_tree(root)
    # The install is unusable either way, so clear its configuration below, but
    # never report a delete that left gigabytes behind as done.
    leftover = root.exists()
    from core import prefs
    with _selection_lock:
        if prefs.get(f"env.{spec.env_var}") in {str(path) for path in managed_paths}:
            prefs.delete(f"env.{spec.env_var}")
        if env_dir and os.environ.get(spec.env_var) == env_dir:
            os.environ.pop(spec.env_var, None)
    try:
        spec.invalidate()
    except Exception:
        pass  # best-effort cache invalidation — uninstall already succeeded
    with _jobs_lock:
        _jobs.pop(engine_id, None)
    if leftover:
        return {
            "status": "incomplete",
            "engine": engine_id,
            "detail": (
                f"Some {spec.display_name} files in {root} could not be deleted, usually "
                "because another program is using them. Close it and delete again, or "
                "remove that folder yourself."
            ),
        }
    return {"status": "uninstalled" if removed else "not_installed", "engine": engine_id}


# ── Worker ─────────────────────────────────────────────────────────────────


def _cosyvoice_only_needs_weights(spec: SidecarSpec, job: dict) -> bool:
    """Resume in place when the verified environment and all sources are intact."""
    if spec.engine_id != "cosyvoice" or not spec.weights_repo_id:
        return False
    checkout = managed_checkout(spec)
    if not (
        checkout.is_dir()
        and not _weights_present(spec)
        and _healthy(replace(spec, weights_repo_id=None))
        and all(_extra_source_present(extra, checkout / extra.path) for extra in spec.extra_sources)
    ):
        return False
    # A dependency may have disappeared since the last successful install.
    # Check the actual imports without rewriting the legacy recipe marker.
    try:
        _probe_venv_import(spec, checkout)
    except _StepError:
        _log(job, "CosyVoice import check failed. Repairing the Python environment first.")
        return False
    return True


def _cosyvoice_needs_separate_repair(spec: SidecarSpec) -> bool:
    """Keep the old Python until a replacement works, even if weights are missing."""
    if spec.engine_id != "cosyvoice":
        return False
    checkout = managed_checkout(spec)
    venv = checkout / ".venv"
    if _venv_broken(venv):
        return False
    # An incomplete source tree is removed before the interpreter check.
    return not _source_present(spec, checkout) or not _existing_venv_compatible(
        spec, _venv_python(venv)
    )


def _run_install(spec: SidecarSpec, job: dict) -> None:
    stage = None
    require_rocm = False
    promotion_started = False
    original_checkout = None
    ended: Optional[str] = None
    expected_env = job.get("_expected_env", os.environ.get(spec.env_var))
    step_fns: list[tuple[str, Callable[[SidecarSpec, dict], None]]] = [
        ("preflight", _step_preflight),
        ("fetch_source", _step_fetch_source),
        ("create_venv", _step_create_venv),
        ("install_deps", _step_install_deps),
        ("verify", _step_verify),
        ("fetch_weights", _step_fetch_weights),
        ("persist", _step_persist),
    ]
    try:
        try:
            if _user_managed_dir(spec) is not None:
                raise _StepError("The engine now points to a user-managed install.",
                                 "Repair that installation manually or restore the managed path.")
            rocm_repair = job.get("_preserve_existing") or (
                _healthy(spec, check_rocm=False) and _spec_rocm_torch_args(spec) is not None
            )
            weights_only = not rocm_repair and _cosyvoice_only_needs_weights(spec, job)
            job["_weights_only"] = weights_only
            if not weights_only and (rocm_repair or _cosyvoice_needs_separate_repair(spec)):
                # A staged repair can also be a legacy-weight upgrade on a
                # host that does not use ROCm at all; only demand the ROCm
                # torch when this host's installer actually asks for it.
                require_rocm = _spec_rocm_torch_args(spec) is not None
                from core import prefs
                from services.sidecar_generations import new_generation
                if prefs.is_env_shadowed(spec.env_var):
                    raise _StepError("The engine path is pinned by an external environment variable.",
                                     "Remove that external setting and restart before repairing the managed engine.")
                original_checkout = managed_checkout(spec)
                stage = new_generation(spec, managed_root(spec))
                spec = stage
        except _StepError:
            raise
        except Exception as exc:
            raise _StepError(f"Could not create a separate repair: {_redact(exc)}",
                             "Free space or check the engine directory permissions, then retry.") from exc
        for step_id, fn in step_fns:
            # Once everything is in place, stopping would leave a finished
            # engine that is not selected: save it instead.
            if job["_cancel"].is_set() and not (step_id == "persist" or (
                    step_id == "fetch_weights"
                    and (not spec.weights_repo_id or _weights_present(spec, complete=True)))):
                _check_cancelled(job)
            step = _job_step(job, step_id)
            step["state"] = "running"
            try:
                if weights_only:
                    if os.environ.get(spec.env_var) != expected_env:
                        raise _StepError("The selected engine path changed during repair.",
                                         "The newer selection was kept; retry only if needed.")
                    if step_id in {"fetch_source", "create_venv", "install_deps", "verify"}:
                        step.update(state="done", detail="Using the verified CosyVoice installation")
                        continue
                if step_id == "fetch_source" and stage is not None:
                    from services.sidecar_generations import copy_preserved_checkout
                    if os.environ.get(spec.env_var) != expected_env:
                        raise _StepError("The selected engine path changed during repair.",
                                         "The newer selection was kept; retry only if needed.")
                    copy_preserved_checkout(original_checkout, managed_checkout(spec), managed_root(spec),
                                            before_each=lambda: _check_cancelled(job))
                if (step_id == "persist" and stage is not None and require_rocm
                        and not _venv_torch_is_rocm(managed_checkout(spec) / ".venv")):
                    raise _StepError("The replacement does not contain ROCm Torch.",
                                     "Check the selected package index and retry; the existing engine remains available.")
                if step_id == "persist":
                    with _jobs_lock:  # from here a cancel is refused: the install counts
                        job["_committing"] = True
                        job["cancelling"] = False
                        job["_cancel"].clear()  # an earlier one lost: a failed save is a failure
                    with _selection_lock:
                        if os.environ.get(spec.env_var) != expected_env:
                            raise _StepError("The selected engine path changed during repair.",
                                             "The newer selection was kept; retry only if needed.")
                        promotion_started = stage is not None
                        fn(spec, job)
                else:
                    fn(spec, job)
            except _StepError:
                step["state"] = "error"
                raise
            except Exception as exc:  # noqa: BLE001 — surfaced into the job
                step["state"] = "error"
                if _is_disk_full(exc):
                    raise _StepError(f"{type(exc).__name__}: {_redact(exc)}", _DISK_FULL_REMEDIATION) from exc
                raise _StepError(
                    f"{type(exc).__name__}: {_redact(exc)}",
                    "Re-run the install — it resumes from where it stopped. If it "
                    f"keeps failing, see {spec.docs_path} for the manual steps.",
                ) from exc
            if step["state"] == "running":
                step["state"] = "done"
        job["state"] = "succeeded"
        _log(job, f"{spec.display_name} installed successfully.")
    except (_InstallCancelled, _StepError) as exc:
        with _jobs_lock:  # a cancel is either honoured here or refused from now on
            cancelled = isinstance(exc, _InstallCancelled) or job["_cancel"].is_set()
            if not cancelled:
                job.update(state="failed", error=str(exc), remediation=exc.remediation)
        if cancelled:
            for step in job["steps"]:
                if step["state"] in {"running", "error"}:
                    step["state"] = "pending"
            _log(job, "Install cancelled.")
            ended = "cancelled"
            return  # the cleanup below still runs, then sets the state
        from core import diagnostic_reports
        diagnostic_reports.capture_failure("install", error=exc, engine_id=spec.engine_id)
        _log(job, f"FAILED: {exc}")
    finally:
        if stage is not None and (ended or job["state"] == "failed") and not promotion_started:
            from services.sidecar_generations import cleanup_failed_generation
            if os.environ.get(stage.env_var) != str(managed_checkout(stage)):
                try:
                    cleanup_failed_generation(stage, managed_root(stage))
                except OSError:
                    _log(job, "Could not remove the failed repair generation.")
        job["finished_at"] = time.time()
        if ended:
            # Last: until then a new install must not start on the same files.
            job.update(cancelling=False, state=ended)


def _step_preflight(spec: SidecarSpec, job: dict) -> None:
    weights_only = job.get("_weights_only", False)
    if not weights_only and _locate_uv() is None:
        raise _StepError(
            "uv was not found (checked the bundled path via OMNIVOICE_BUNDLED_UV, "
            "then PATH).",
            "Install uv from https://docs.astral.sh/uv/ and relaunch VoiceStudio, or "
            "set OMNIVOICE_BUNDLED_UV to the absolute path of a uv binary.",
        )
    err = disk_space_error(spec, job=job)
    if err:
        raise _StepError(err, "Free up disk space (or move VoiceStudio's data directory "
                              "to a larger volume) and retry.")
    managed_root(spec).mkdir(parents=True, exist_ok=True)
    detail = "disk space OK" if weights_only else "uv found, disk space OK"
    _job_step(job, "preflight")["detail"] = detail
    _log(job, f"Preflight OK — {detail}.")


def _step_fetch_source(spec: SidecarSpec, job: dict) -> None:
    _fetch_main_source(spec, job)
    if spec.has_source and spec.extra_sources:
        _ensure_extra_sources(spec, job, managed_checkout(spec))


def _clone_source(spec: SidecarSpec, job: dict, checkout: Path) -> bool:
    """Shallow-clone the engine's branch at the reviewed commit; False if that failed."""
    if not spec.repo_url:
        return False
    git = shutil.which("git")
    if not git:
        _log(job, "git not found — cannot clone the source.")
        return False
    _log(job, f"Cloning {spec.repo_url} (git, depth 1) …")
    clone_argv = [git, "clone", "--depth", "1"]
    if spec.repo_ref:
        clone_argv.extend(["--branch", spec.repo_ref])
    clone_argv.extend([spec.repo_url, str(checkout)])
    rc = _run_logged(job, clone_argv, timeout=_GIT_CLONE_TIMEOUT_S)
    if rc == 0 and spec.source_revision:
        rc = _run_logged(
            job,
            [git, "-C", str(checkout), "checkout", "--detach", spec.source_revision],
            timeout=_GIT_CLONE_TIMEOUT_S,
        )
    if rc == 0 and _source_layout_ok(spec, checkout):
        _write_source_marker(spec, checkout)
        return True
    _log(job, f"git clone failed (exit {rc}).")
    # Windows leaves a failed clone's .git packs read-only; ignore_errors
    # kept them, and the tarball then landed one folder too deep.
    _remove_tree(checkout)
    return False


def _fetch_main_source(spec: SidecarSpec, job: dict) -> None:
    step = _job_step(job, "fetch_source")
    checkout = managed_checkout(spec)
    if not spec.has_source:
        checkout.mkdir(parents=True, exist_ok=True)
        step["state"] = "done"
        step["detail"] = "PyPI package, no source to fetch"
        return
    if _source_present(spec, checkout):
        step["state"] = "done"
        step["detail"] = "source already present"
        _log(job, f"Source already present at {checkout} — skipping fetch.")
        return
    if checkout.exists():
        # Half-fetched checkout — repair by refetching. Superseded managed
        # generations live at a different path and remain usable until this
        # replacement has completed successfully.
        _log(job, f"Removing incomplete or outdated checkout at {checkout} …")
        _remove_tree(checkout)

    # A pinned archive is smaller, checked, and needs neither git nor a branch
    # that still ends at the reviewed commit; a clone is then the last resort.
    pinned = _source_digest(spec.tarball_url) is not None
    if not pinned and _clone_source(spec, job, checkout):
        step["detail"] = "git clone"
        return
    try:
        _fetch_tarball(spec, job, checkout)
    except _StepError:
        if not pinned or not _clone_source(spec, job, checkout):
            raise
        step["detail"] = "git clone"
        return
    if not _source_layout_ok(spec, checkout):
        raise _StepError(
            f"Fetched source at {checkout} has no {spec.source_manifest} — the download "
            "appears incomplete or the upstream layout changed.",
            "Re-run the install; if it keeps failing, clone the repository "
            f"manually and set {spec.env_var} to the clone (see the engine docs).",
        )
    _write_source_marker(spec, checkout)
    step["detail"] = "source tarball"


_SOURCE_REVISION_MARKER = ".voicestudio_source_revision"
# Written once the import probe passes. For an engine with no weights
# download, the venv interpreter existing proves nothing: a dependency
# install that died halfway leaves one behind.
_INSTALL_COMPLETE_MARKER = ".voicestudio_install_complete"
# The marker of a working install while its dependencies are being repaired.
_PREVIOUS_MARKER = ".voicestudio_install_previous"


def _source_layout_ok(spec: SidecarSpec, checkout: Path) -> bool:
    if not (checkout / spec.source_manifest).is_file():
        return False
    return not spec.source_required_path or (checkout / spec.source_required_path).is_file()


def _write_source_marker(spec: SidecarSpec, checkout: Path) -> None:
    if spec.source_revision:
        (checkout / _SOURCE_REVISION_MARKER).write_text(
            f"{spec.source_revision}\n", encoding="utf-8",
        )


def _source_present(spec: SidecarSpec, checkout: Path) -> bool:
    if not spec.has_source:
        return checkout.is_dir()
    if not _source_layout_ok(spec, checkout):
        return False
    if not spec.source_revision:
        return True
    try:
        marker = (checkout / _SOURCE_REVISION_MARKER).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return False
    return marker == spec.source_revision


_DOWNLOAD_ATTEMPTS = 3


class _WrongSource(Exception):
    """An archive arrived whole but does not hold the reviewed files."""


def _source_digest(url: str) -> Optional[str]:
    commit = url.rsplit("/", 1)[-1].removesuffix(".tar.gz")
    return _SOURCE_DIGESTS.get(commit) if url.startswith("https://github.com/") else None


def _archive_digest(tf: "tarfile.TarFile") -> str:
    """SHA-256 over every file's path (below the top folder) and content."""
    files = []
    tops = set()
    for member in tf.getmembers():
        if member.isreg():
            tops.add(member.name.partition("/")[0])
            data = tf.extractfile(member)
            assert data is not None  # a regular file always has data
            files.append((member.name.partition("/")[2], hashlib.file_digest(data, "sha256").hexdigest()))
    if len(tops) != 1 or tops & {"", ".", ".."}:
        raise _WrongSource("its files are not in one folder")  # some would be unpacked elsewhere
    digest = hashlib.sha256()
    for path, content in sorted(files):
        digest.update(f"{path}\0{content}\n".encode())
    return digest.hexdigest()


def _download_and_extract(job: dict, url: str, dest: Path, work_root: Path, env_var: str) -> None:
    """:func:`_download_and_extract_once`, retried for transient failures.

    A source with a pinned digest also has a second server. It is asked as soon
    as GitHub fails, refuses or crawls, and trusted only for the same files.
    """
    import gzip
    import zlib
    from urllib.parse import urlsplit

    import httpx

    expected = _source_digest(url)
    sources = [url, _GITHUB_PROXY + url] if expected else [url]
    for attempt in range(1, _DOWNLOAD_ATTEMPTS + 1):
        failure: Optional[Exception] = None
        for source in list(sources):
            _check_cancelled(job)
            host = urlsplit(source).hostname
            # The last round takes a slow server rather than none.
            impatient = len(sources) > 1 and attempt < _DOWNLOAD_ATTEMPTS
            try:
                return _download_and_extract_once(
                    job, source, dest, work_root, env_var, expected=expected, impatient=impatient)
            except Exception as exc:
                network = isinstance(exc, httpx.TransportError) or (
                    isinstance(exc, httpx.HTTPStatusError)
                    and (exc.response.status_code == 429 or exc.response.status_code >= 500)
                )
                # A truncated archive, or a freshly unpacked file still being scanned.
                damaged = isinstance(exc, (tarfile.ReadError, gzip.BadGzipFile, EOFError, zlib.error))
                locked = sys.platform == "win32" and isinstance(exc, PermissionError)
                if isinstance(exc, (_WrongSource, httpx.HTTPStatusError)) and not network:
                    # This server's answer will not change; another's may differ.
                    sources.remove(source)
                    if not sources:
                        if not expected:
                            raise
                        raise _StepError(
                            f"Could not get the source from {host}: {_redact(exc)}",
                            _NETWORK_REMEDIATION,
                        ) from exc
                    _log(job, f"{host} cannot provide the source ({_redact(exc)}); trying another server …")
                    continue
                if not (network or damaged or locked):
                    raise
                failure = exc
                if source != sources[-1]:
                    _log(job, f"Source download from {host} failed ({type(exc).__name__}); trying another server …")
        assert failure is not None  # every other way out of the round returned or raised
        if attempt == _DOWNLOAD_ATTEMPTS:
            if isinstance(failure, PermissionError):
                raise failure
            raise _StepError(
                f"Could not download the source from {urlsplit(url).hostname}: "
                f"{type(failure).__name__}: {_redact(failure)}",
                _NETWORK_REMEDIATION,
            ) from failure
        _log(job, f"Source download failed ({type(failure).__name__}); "
                  f"retry {attempt} of {_DOWNLOAD_ATTEMPTS - 1} …")
        _pause(job, _RETRY_DELAY_S * attempt)


def _download_and_extract_once(
    job: dict, url: str, dest: Path, work_root: Path, env_var: str,
    *, expected: Optional[str] = None, impatient: bool = False,
) -> None:
    """Download a GitHub source tarball and move its one top-level directory
    to *dest* (no git required).

    Extraction is member-validated (no absolute paths / parent escapes) and
    never uses symlinks, so it behaves identically on Windows.
    """
    import httpx

    root = work_root
    root.mkdir(parents=True, exist_ok=True)
    _log(job, f"Downloading {url} …")
    fd, tmp_tar = tempfile.mkstemp(suffix=".tar.gz", dir=str(root))
    try:
        with os.fdopen(fd, "wb") as out:
            with httpx.stream(
                "GET", url, follow_redirects=True,
                timeout=httpx.Timeout(
                    _SOURCE_IDLE_S if impatient else _TARBALL_TIMEOUT_S, connect=_SOURCE_CONNECT_S),
            ) as resp:
                resp.raise_for_status()
                started, received = time.monotonic(), 0
                for chunk in resp.iter_bytes():
                    _check_cancelled(job)
                    out.write(chunk)
                    received += len(chunk)
                    if expected and received > _SOURCE_MAX_BYTES:
                        raise _WrongSource("it sends far more than the source")
                    elapsed = time.monotonic() - started
                    if impatient and elapsed > _SOURCE_IDLE_S and received / elapsed < _SOURCE_MIN_BYTES_PER_S:
                        raise httpx.ReadTimeout(f"only {received / elapsed / 1024:.0f} KB/s")
        _log(job, "Extracting source tarball …")
        with tempfile.TemporaryDirectory(dir=str(root)) as tmp_dir:
            with tarfile.open(tmp_tar, "r:gz") as tf:
                if expected and _archive_digest(tf) != expected:
                    raise _WrongSource("the files do not match the reviewed version")
                try:
                    tf.extractall(tmp_dir, members=_members_without_links(tf), filter="data")
                except TypeError:  # pragma: no cover — pre-filter= interpreters
                    _safe_extract_members(tf, tmp_dir)
            entries = [p for p in Path(tmp_dir).iterdir() if p.is_dir()]
            if len(entries) != 1:
                raise _StepError(
                    f"Unexpected tarball layout ({len(entries)} top-level dirs).",
                    "Re-run the install; if it keeps failing, clone the repository "
                    f"manually and set {env_var} (see the engine docs).",
                )
            # shutil.move into an existing folder nests the source inside it,
            # so the manifest check would fail with a misleading message.
            if dest.exists():
                _remove_tree(dest)
            if dest.exists():
                raise _StepError(
                    f"Could not clear {dest} before unpacking the source; a file in it is still in use.",
                    "Close programs using that folder (editor, terminal, antivirus scan), then retry the install.",
                )
            # os.replace-style move keeps this atomic-ish on the same volume.
            shutil.move(str(entries[0]), str(dest))
    finally:
        try:
            os.unlink(tmp_tar)
        except OSError:
            pass  # temp tarball already gone / locked — harmless leftover


def _fetch_tarball(spec: SidecarSpec, job: dict, checkout: Path) -> None:
    """Download + extract the engine's GitHub source tarball (no git required)."""
    _download_and_extract(job, spec.tarball_url, checkout, managed_root(spec), spec.env_var)


def _extra_source_present(extra: ExtraSource, dest: Path) -> bool:
    if not (dest / extra.required_path).is_file():
        return False
    try:
        marker = (dest / _SOURCE_REVISION_MARKER).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return False
    return marker == extra.revision


def _ensure_extra_sources(spec: SidecarSpec, job: dict, checkout: Path) -> None:
    for extra in spec.extra_sources:
        dest = checkout / extra.path
        if _extra_source_present(extra, dest):
            continue
        _remove_tree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        _log(job, f"Fetching {extra.path} at {extra.revision[:8]} …")
        _download_and_extract(job, extra.tarball_url, dest, managed_root(spec), spec.env_var)
        if not (dest / extra.required_path).is_file():
            raise _StepError(
                f"Fetched {extra.path} has no {extra.required_path}; the download "
                "appears incomplete or the upstream layout changed.",
                "Re-run the install; if it keeps failing, see the engine docs.",
            )
        (dest / _SOURCE_REVISION_MARKER).write_text(f"{extra.revision}\n", encoding="utf-8")


def _members_without_links(tf: "tarfile.TarFile") -> "list[tarfile.TarInfo]":
    """Every member except links.

    The stdlib "data" filter raises on a link to an absolute path, and the
    pinned Matcha-TTS tarball (a CosyVoice submodule) ships one: ``data``
    points at its author's own training-data folder. That aborted the whole
    fetch. No installer here uses a link from a source tree, symlinks need
    privileges on Windows, and the pre-3.11.4 path below already drops them,
    so both paths behave the same. Everything that IS extracted still goes
    through the "data" filter.
    """
    return [m for m in tf.getmembers() if not (m.issym() or m.islnk())]


def _safe_extract_members(tf: "tarfile.TarFile", dest: str) -> None:
    """Tar-slip-guarded extraction for interpreters without
    ``extractall(filter="data")`` (Python < 3.11.4).

    Mirrors what the "data" filter enforces: only regular files and
    directories (no symlinks/hardlinks/devices — also keeps Windows
    behaviour identical), no absolute paths, and every resolved target must
    stay inside *dest*.
    """
    dest_abs = os.path.abspath(dest)
    for member in tf.getmembers():
        if not (member.isreg() or member.isdir()):
            continue  # drop symlinks/hardlinks/devices/fifos
        name = member.name
        if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
            continue  # absolute path or parent-dir escape
        target = os.path.abspath(os.path.join(dest, name))
        if os.path.commonpath([dest_abs, target]) != dest_abs:
            continue  # resolved outside the extraction dir
        tf.extract(member, dest)


def _existing_venv_compatible(spec: SidecarSpec, py: Path) -> bool:
    if not spec.compatible_python:
        return True
    accepted = spec.compatible_python
    try:
        result = subprocess.run(
            [str(py), "-I", "-c", "import sys; print('%s.%s' % sys.version_info[:2])"],
            capture_output=True, text=True, errors="replace", timeout=15,
        )
        version = result.stdout.strip()
        if result.returncode != 0 or not version or not all(
            part.isdigit() for part in version.split(".")
        ) or len(version.split(".")) != 2:
            raise ValueError("interpreter did not report its Python version")
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        # TimeoutExpired includes the full command and OSError may include the
        # user's home path. Keep job errors useful without copying either.
        if isinstance(exc, subprocess.TimeoutExpired):
            reason = "interpreter check timed out after 15 seconds"
        elif isinstance(exc, OSError):
            reason = f"{type(exc).__name__} (error {exc.errno})"
        else:
            reason = "interpreter did not report its Python version"
        raise _StepError(
            f"Could not check the existing {spec.display_name} Python environment: {reason}",
            "Check that the environment's Python can run, then retry. "
            "The existing environment has not been removed.",
        ) from exc
    return version in accepted


def _venv_broken(venv_dir: Path) -> bool:
    """True when this venv can never run: no interpreter (a half-made venv, or a
    link to a Python that was removed), or on Windows, where ``python.exe`` is a
    launcher that outlives it, the base Python in ``pyvenv.cfg`` is gone."""
    if not _venv_python(venv_dir).is_file():
        return True
    if sys.platform != "win32":
        return False
    try:
        lines = (venv_dir / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return False
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == "home" and value.strip():
            try:
                os.stat(value.strip())
            except (FileNotFoundError, NotADirectoryError):
                return True
            except OSError:
                return False  # cannot tell: keep it
    return False


def _owns_venv(checkout: Path) -> bool:
    """False when ``.venv`` is a link the user made to an environment elsewhere."""
    return (checkout / ".venv").resolve() == checkout.resolve() / ".venv"


def _step_create_venv(spec: SidecarSpec, job: dict) -> None:
    step = _job_step(job, "create_venv")
    checkout = managed_checkout(spec)
    venv_dir = checkout / ".venv"
    py = _venv_python(venv_dir)
    # ``uv venv`` refuses any existing folder, so a leftover from an interrupted
    # install has to go first or every later attempt fails the same way.
    if os.path.lexists(venv_dir):
        # An install from a folder with non-English characters could leave a
        # Python that cannot start; repair it instead of failing the check below.
        if _owns_venv(checkout):
            make_pth_files_ascii(venv_dir)
        broken = _venv_broken(venv_dir)
        if not broken and _existing_venv_compatible(spec, py):
            step["state"] = "done"
            step["detail"] = "venv already present"
            _log(job, "Compatible .venv already present — skipping.")
            return
        # Never follow a user-provided venv symlink/junction when repairing.
        if not _owns_venv(checkout):
            raise _StepError(
                "Incompatible Python environment is linked outside its managed checkout.",
                "Repair the linked environment manually or remove its link, then retry.",
            )
        _log(job, "Rebuilding the .venv: it is incomplete or its Python is gone."
             if broken else "Rebuilding incompatible .venv Python environment …")
        (checkout / _INSTALL_COMPLETE_MARKER).unlink(missing_ok=True)
        (checkout / _PREVIOUS_MARKER).unlink(missing_ok=True)
        _remove_tree(venv_dir)
        if os.path.lexists(venv_dir):
            _pause(job, _RETRY_DELAY_S)
            _remove_tree(venv_dir)
        if os.path.lexists(venv_dir):
            raise _StepError(
                f"Could not remove the old environment at {venv_dir}; a file in it is still in use.",
                "Quit programs using it (including another VoiceStudio or antivirus scan), "
                "then retry the install.",
            )
        spec.invalidate()
    uv = _locate_uv()
    _log(job, "Creating managed .venv …")
    # Keep uv's cache on the engines volume (D:-install class) — see
    # uv_subprocess_env. The cache parent is the shared engines root, so
    # every sidecar engine reuses one cache.
    uv_env = uv_subprocess_env(Path(get_engines_dir(DATA_DIR)))
    argv = [uv, "venv", str(venv_dir), *spec.venv_args]
    rc = _run_logged(job, argv, timeout=_UV_VENV_TIMEOUT_S, env=uv_env)
    output = job.get("_last_run_output") or ()
    cause = _transient_cause(output) if rc > 0 and not _certificate_untrusted(output) else None
    if cause:
        _log(job, f"uv venv hit a temporary {cause} error; retrying once …")
        _pause(job, _RETRY_DELAY_S)
        _remove_tree(venv_dir)
        rc = _run_logged(job, argv, timeout=_UV_VENV_TIMEOUT_S, env=uv_env)
    if rc != 0 or not py.is_file():
        if _certificate_untrusted(job.get("_last_run_output") or ()):
            raise _StepError(f"uv venv failed (exit {rc}): untrusted certificate.",
                             _CERTIFICATE_REMEDIATION)
        network = _transient_cause(job.get("_last_run_output") or ()) == "network"
        raise _StepError(
            f"uv venv failed (exit {rc}) at {venv_dir}.",
            f"Python could not be downloaded. {_NETWORK_REMEDIATION}" if network else
            "Check the log above for the uv error; free disk space or fix "
            "permissions on the data directory, then re-run the install.",
        )
    step["detail"] = "venv created"


def _step_install_deps(spec: SidecarSpec, job: dict) -> None:
    """:func:`_install_deps`, keeping a working engine usable if it fails
    before changing anything."""
    checkout = managed_checkout(spec)
    _restore_marker(checkout)  # left by a repair the app was closed during
    if _venv_python(checkout / ".venv").is_file() and _install_marker_valid(spec, checkout):
        _set_marker_aside(checkout)
    try:
        _install_deps(spec, job)
    except BaseException:
        if _restore_marker(checkout):
            spec.invalidate()
            _log(job, "The repair changed nothing; the installed engine is still usable.")
        raise


def _install_deps(spec: SidecarSpec, job: dict) -> None:
    """`uv pip install -e <checkout>` into the dedicated venv.

    Deliberately NOT `uv sync` — sync would apply the sidecar's lockfile
    semantics; `uv pip install -e` resolves the sidecar's own pins
    (e.g. transformers<5) inside ITS venv, never touching the parent app.
    Idempotent: re-running repairs a partial dependency set.
    """
    checkout = managed_checkout(spec)
    py = _venv_python(checkout / ".venv")
    # A reinstall that fails must not leave the previous run's marker.
    (checkout / _INSTALL_COMPLETE_MARKER).unlink(missing_ok=True)
    uv = _locate_uv()
    _log(job, f"Installing {spec.display_name} into its venv (this can take several minutes) …")
    job.pop("_last_run_stall", None)
    target = [_expand(arg, checkout) for arg in spec.install_args]
    if spec.engine_id == "dots-tts":
        from engines.dots_tts.install import compatible_constraints
        constraint = compatible_constraints(checkout / "constraints" / "recommended.txt")
        target[target.index("-c") + 1] = constraint.resolve().as_uri()
    rocm_args = _spec_rocm_torch_args(spec)
    if rocm_args is not None:
        target += rocm_args
    elif spec.torch_pins:
        target += _torch_pin_args(spec)
    elif spec.cpu_torch_index:
        from core.torch_indexes import UV_PIP_CPU_ARGS
        target += list(UV_PIP_CPU_ARGS)
    elif spec.uses_cuda_index and _host_family() == "cuda":
        from core.torch_indexes import UV_PIP_CU128_ARGS
        target += list(UV_PIP_CU128_ARGS)
    # Always `--python <this engine's venv>`: the install can only ever land in
    # the venv this engine owns, never the app's interpreter.
    job.pop("_last_run_output", None)
    argv = [uv, "pip", "install", "--python", str(py), *target]
    env = uv_subprocess_env(Path(get_engines_dir(DATA_DIR)))
    job.pop("_slow_sources", None)
    stalled: Optional[_StepError] = None
    try:
        rc = _run_uv_install(job, argv, env)
    except _DiskFull:
        raise
    except _StepError as exc:  # stalled twice
        rc, stalled = _RC_STALLED, exc
    output = job.get("_last_run_output") or ()
    if stalled or (rc > 0 and _packages_unreachable(output) and not _output_shows_disk_full(output)):
        settled = 0 if _install_locked_packages(spec, job, py, env) else None
        if settled is None and stalled:
            mirror = _user_index_mirror(env)  # the second stalled try went without it
            settled = _install_with_fetched_wheels(job, argv, _env_without_host(env, mirror) if mirror else env)
        if settled is None:
            settled = _install_from_slow_source(job)
        if settled is not None:
            rc, stalled = settled, None
    if stalled:
        raise stalled
    if rc == 0:
        shutil.rmtree(managed_root(spec) / ".fetched-wheels", ignore_errors=True)
    if rc != 0:
        if _output_shows_disk_full(job.get("_last_run_output") or ()):
            raise _StepError(f"uv pip install failed (exit {rc}): no space left on device.",
                             _DISK_FULL_REMEDIATION)
        if _output_shows_missing_compiler(job.get("_last_run_output") or ()):
            raise _StepError(
                f"uv pip install failed (exit {rc}): no C++ compiler found.",
                _missing_compiler_remediation(),
            )
        if _certificate_untrusted(job.get("_last_run_output") or ()):
            raise _StepError(f"uv pip install failed (exit {rc}): untrusted certificate.",
                             _CERTIFICATE_REMEDIATION)
        output = job.get("_last_run_output") or ()
        package = None if _transient_cause(output) else _failed_package(output)
        if package:
            reason, remedy = package
            # None when a retry had already gone to PyPI instead.
            mirror = job.get("_last_install_mirror")
            if mirror:
                setting = " and ".join(k for k in ("UV_DEFAULT_INDEX", "UV_INDEX_URL") if env.get(k))
                remedy = (
                    f"Your package mirror ({mirror}) may be out of date: clear {setting} "
                    f"in Settings → Environment and re-run the install. {remedy}"
                )
            raise _StepError(f"uv pip install failed (exit {rc}): {reason}.", remedy)
        hint = (
            "Usually a network hiccup — re-run the install to resume. Behind a "
            "proxy, set HTTPS_PROXY in Settings → Environment first."
        )
        if spec.engine_id == "dots-tts":
            hint = (
                "If the log mentions pynini or fst/util.h, install OpenFst and a "
                "C++ compiler first (macOS: brew install openfst; Debian/Ubuntu: "
                "sudo apt install libfst-dev libfst-tools build-essential), then "
                "retry. See docs/engines/dots-tts.md for include/library paths. "
            ) + hint
        if sys.platform == "win32":
            # Packages built from source (openai-whisper, for CosyVoice) nest
            # deep build folders under uv's cache; past Windows' 260-character
            # limit the build fails with "No such file or directory".
            hint += (
                " If the log shows \"No such file or directory\" while building a "
                "package, the path is too long for Windows: turn on Windows "
                "long-path support (the LongPathsEnabled setting) and re-run."
            )
        raise _StepError(f"uv pip install failed (exit {rc}).", hint)
    # In an environment the user linked in, only the file this install wrote.
    make_pth_files_ascii(checkout / ".venv", naming=None if _owns_venv(checkout) else checkout)
    _job_step(job, "install_deps")["detail"] = "dependencies installed"


def _install_locked_packages(spec: SidecarSpec, job: dict, py: Path, env: "dict[str, str]") -> bool:
    """Install the engine's hash-pinned list from a mirror after PyPI failed.

    Never where the user chose the package source, and not for an engine that
    needs ROCm PyTorch, which the mirror does not carry. False when there is no
    list for this host or it failed too; the original error is then the one to
    report.
    """
    from services.engine_package_locks import PYPI_MIRROR, mirror_install_steps

    # This same mirror, set by the user, does not carry PyTorch's builds on its own.
    chosen = {env.get(key, "").strip().rstrip("/") for key in _UV_INDEX_ENV_VARS} - {""}
    if chosen - {PYPI_MIRROR.rstrip("/")} or env.get("UV_OFFLINE", "").strip():
        return False
    if _spec_rocm_torch_args(spec) is not None:
        return False
    if not _owns_venv(managed_checkout(spec)):
        return False  # a linked environment may serve other programs; its versions stay
    steps = mirror_install_steps(spec, _host_machine(), _host_family() == "cuda", managed_checkout(spec))
    if steps is None:
        return False
    # An older environment that is still supported (IndexTTS on 3.10) has no list.
    listed = replace(spec, compatible_python=(spec.venv_args[spec.venv_args.index("--python") + 1],))
    try:
        if not _existing_venv_compatible(listed, py):
            _log(job, "This older environment uses another Python version than the checked package list.")
            return False
    except _StepError:
        return False
    failed = _first_failure(job)
    _log(job, "PyPI cannot be reached; installing the same engine from checked files on mirrors.aliyun.com …")

    def run(patient: bool) -> int:
        for args in steps:
            argv = [_locate_uv(), "pip", "install", "--python", str(py), *args]
            rc = _run_logged(job, argv, timeout=_UV_PIP_INSTALL_TIMEOUT_S, env=env,
                             stall_watch=_UvStallWatch(_uv_cache_dir(env), patient=patient))
            if rc != 0:
                _raise_if_disk_full(job, rc)
                return rc
        return 0

    rc = run(patient=False)
    if rc == _RC_STALLED:
        _remember_slow_source(job, lambda: run(patient=True))
    if rc == 0:
        return True
    _log(job, f"The mirror could not provide the packages either (exit {rc}).")
    job.update(failed)
    return False


def _raise_if_disk_full(job: dict, rc: int) -> None:
    """End the install when the run that just failed filled the disk: another
    source would only write more, and restoring the first failure would hide it.
    A stalled or timed-out run (``rc`` below 0) is left to the caller."""
    if rc > 0 and _output_shows_disk_full(job.get("_last_run_output") or ()):
        raise _DiskFull(f"uv pip install failed (exit {rc}): no space left on device.",
                        _DISK_FULL_REMEDIATION)


def _first_failure(job: dict) -> dict:
    """What the error to report is built from, kept while other sources are tried."""
    return {key: job.get(key) for key in (
        "_last_run_output", "_last_run_pending", "_last_run_stall", "_last_install_mirror")}


def _remember_slow_source(job: dict, run: Callable[[], int]) -> None:
    """Keep a source that stalled but was sending something."""
    received = (job.get("_last_run_stall") or {}).get("bytes") or 0
    if received:
        job.setdefault("_slow_sources", []).append((received, run))


def _install_from_slow_source(job: dict) -> Optional[int]:
    """Finish from a source that was only slow, now that all were tried.

    The one that sent the most goes first. Returns the exit code of the run
    that settled it, or None (with the first failure restored) when every one
    stalled again or there was none.
    """
    failed = _first_failure(job)
    for _received, run in sorted(job.pop("_slow_sources", ()), key=lambda s: s[0], reverse=True):
        _log(job, "The connection is very slow but working; continuing without the usual minimum speed …")
        rc = run()
        if rc != _RC_STALLED:
            return rc
    job.update(failed)
    return None


def _index_hosts(argv: list[str], env: "dict[str, str]") -> list[str]:
    """Hosts *argv* under *env* downloads packages from, in uv's priority order.

    Hostnames only: a mirror URL may carry credentials (``user:token@host``).
    """
    from urllib.parse import urlsplit

    def host(url: str) -> Optional[str]:
        url = re.sub(r"^[A-Za-z0-9_-]+=(?=[a-z][a-z0-9+.-]*://)", "", url.strip(), flags=re.I)
        try:
            return urlsplit(url).hostname
        except ValueError:
            return None

    extra: list[str] = []
    default: Optional[str] = None
    for flag, value in zip(argv, argv[1:]):
        if flag in ("--extra-index-url", "--index"):
            extra.append(value)
        elif flag in ("--index-url", "--default-index", "-i"):
            default = value
    for key in ("UV_INDEX", "UV_EXTRA_INDEX_URL"):
        extra.extend(env.get(key, "").split())
    if default is None:
        configured = (env.get("UV_DEFAULT_INDEX") or env.get("UV_INDEX_URL") or "").split()
        default = configured[0] if configured else None
    hosts = [h for h in (host(u) for u in extra) if h]
    index = host(default) if default else None
    # PyPI's simple index is pypi.org; its wheels come from files.pythonhosted.org.
    hosts.append("files.pythonhosted.org" if index in (None, "pypi.org") else index)
    return list(dict.fromkeys(hosts))


def _user_index_mirror(env: "dict[str, str]") -> Optional[str]:
    """Host of the PyPI mirror the user chose through the environment, if any."""
    for key in ("UV_DEFAULT_INDEX", "UV_INDEX_URL"):
        hosts = _index_hosts([], {key: env.get(key, "")})
        if env.get(key, "").strip() and hosts[-1] != "files.pythonhosted.org":
            return hosts[-1]
    return None


# Every environment variable that adds or selects a package source for uv.
_UV_INDEX_ENV_VARS = ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "UV_INDEX", "UV_EXTRA_INDEX_URL",
                      "UV_FIND_LINKS")


def _entry_host(entry: str) -> Optional[str]:
    """Hostname of one index/find-links *entry*; None for a local path.

    PyPI's index (pypi.org) serves its files from files.pythonhosted.org, so
    both count as that host. ``name=url`` UV_INDEX entries are unwrapped.
    """
    from urllib.parse import urlsplit

    url = re.sub(r"^[A-Za-z0-9_-]+=(?=[a-z][a-z0-9+.-]*://)", "", entry.strip(), flags=re.I)
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, flags=re.I):
        return None
    try:
        name = urlsplit(url).hostname
    except ValueError:
        return None
    return "files.pythonhosted.org" if name == "pypi.org" else name


def _env_without_host(env: "dict[str, str]", host: str) -> "dict[str, str]":
    """*env* with every index entry served from *host* removed (empty variables dropped)."""
    out = dict(env)
    for key in _UV_INDEX_ENV_VARS:
        value = env.get(key, "")
        if not value.strip():
            continue
        # uv separates UV_FIND_LINKS entries with commas (a local folder may
        # contain spaces); the index lists are space-separated.
        sep = "," if key == "UV_FIND_LINKS" else " "
        entries = value.split(",") if sep == "," else value.split()
        kept = [u.strip() for u in entries if u.strip() and _entry_host(u) != host]
        if kept:
            out[key] = sep.join(kept)
        else:
            out.pop(key, None)
    return out


def _run_uv_install(job: dict, argv: list[str], env: "dict[str, str]") -> int:
    """The stall-guarded install, run once more after a temporary failure.

    Finished wheels stay in uv's cache, so the second run resumes. A network
    failure against a user's PyPI mirror retries from PyPI, as a stall does.
    """
    rc = _run_uv_install_with_stall_retry(job, argv, env)
    if rc <= 0:  # success, timeout, spawn failure
        return rc
    output = list(job.get("_last_run_output") or ())
    # Running again cannot change a refused certificate; other sources still follow.
    cause = None if _certificate_untrusted(output) else _transient_cause(output)
    if not cause or _output_shows_disk_full(output) or _output_shows_missing_compiler(output):
        return rc
    mirror = _user_index_mirror(env) if cause == "network" else None
    if cause == "network" and not mirror:
        # The same command again would start every unfinished file over.
        settled = _install_with_fetched_wheels(job, argv, env)
        if settled is not None:
            return settled
    if mirror:
        env = _env_without_host(env, mirror)
    _log(job, f"uv pip install hit a temporary {cause} error; retrying once"
              f"{f' from PyPI instead of {mirror}' if mirror else ''} …")
    _pause(job, _RETRY_DELAY_S)
    rc = _run_uv_install_with_stall_retry(job, argv, env)
    output = job.get("_last_run_output") or ()
    if (mirror and rc > 0 and _transient_cause(output) == "network"
            and not _output_shows_disk_full(output)):
        settled = _install_with_fetched_wheels(job, argv, env)  # PyPI's connection drops too
        if settled is not None:
            return settled
    return rc


def _index_urls(argv: list[str], env: "dict[str, str]") -> list[str]:
    """The package indexes *argv* under *env* uses, in uv's priority order."""
    from services.resumable_wheels import PYPI

    extra: list[str] = []
    default: Optional[str] = None
    for flag, value in zip(argv, argv[1:]):
        if flag in ("--extra-index-url", "--index"):
            extra.append(value)
        elif flag in ("--index-url", "--default-index", "-i"):
            default = value
    for key in ("UV_INDEX", "UV_EXTRA_INDEX_URL"):
        extra.extend(env.get(key, "").split())
    if default is None:
        default = (env.get("UV_DEFAULT_INDEX") or env.get("UV_INDEX_URL") or PYPI).strip()
    return [re.sub(r"^[A-Za-z0-9_-]+=(?=https?://)", "", url) for url in (*extra, default)]


def _install_with_fetched_wheels(job: dict, argv: list[str], env: "dict[str, str]") -> Optional[int]:
    """Finish an install whose big files keep breaking off (uv cannot resume one).

    Fetches what was in flight with resume, then runs *argv* again with those
    files at hand, for as long as each round brings another package. Returns the
    exit code that settled it, or None (with the first failure restored) when
    this could not help.
    """
    from services import pinned_download, resumable_wheels

    failed = _first_failure(job)
    folder = Path(get_engines_dir(DATA_DIR)) / job["engine_id"] / ".fetched-wheels"
    versions: dict = {}
    python: Optional[tuple[int, int]] = None
    tried: set[str] = set()
    ready: list[str] = []  # checked in this run; older files are never offered
    indexes = [*resumable_wheels.project_indexes(argv), *_index_urls(argv, env)]
    rc: Optional[int] = None
    while True:
        names = [n for n in (job.get("_last_run_pending") or ()) if n not in tried]
        if not names or env.get("UV_OFFLINE", "").strip():
            break
        if not versions:
            _log(job, "The connection breaks off before a large package is complete; fetching it in resumable parts …")
            python = _python_version(argv[argv.index("--python") + 1]) if "--python" in argv else None
            resolved = _ResolvedVersions(None)
            if python is None:
                break
            planned = _run_logged(job, [*argv, "--dry-run"], timeout=600, env=env, stall_watch=resolved)
            if planned != 0:
                _raise_if_disk_full(job, planned)
                break
            versions = resolved.versions
        fetched = False
        for name in names:
            tried.add(name)
            version = versions.get(name.lower())
            wheel = version and resumable_wheels.find_wheel(name, version, indexes, python)
            if not wheel:
                _log(job, f"{name}: no resumable copy found; leaving it to uv.")
                continue
            # The download and uv's unpacked copy, less what is already here.
            have = resumable_wheels.bytes_on_disk(wheel, folder)
            if disk_free_bytes(folder) < 2 * wheel.size - have + _GIB:
                _log(job, f"{name}: not enough free space to fetch it separately.")
                continue
            shown = [-1]

            def progress(share: float, name: str = name, wheel: Any = wheel, shown: list = shown) -> None:
                if int(share * 20) > shown[0]:
                    shown[0] = int(share * 20)
                    _log(job, f"{name}: {shown[0] * 5}% of {wheel.size / 1024 ** 2:.0f} MB")

            try:
                folder.mkdir(parents=True, exist_ok=True)
                found = resumable_wheels.fetch(wheel, folder, lambda: _check_cancelled(job), progress)
                ready.append(found.resolve().as_uri())  # uv splits a plain path at commas
                fetched = True
            except (OSError, RuntimeError, ValueError, http.client.HTTPException) as exc:
                if pinned_download.disk_is_full(exc):
                    raise _DiskFull("Fetching packages failed: no space left on device.",
                                    _DISK_FULL_REMEDIATION) from exc
                _log(job, f"{name}: could not be fetched either ({_redact(exc)}).")
        if not fetched:
            break
        links = [*filter(None, map(str.strip, env.get("UV_FIND_LINKS", "").split(","))), *ready]
        rc = _run_logged(job, [*argv, *(part for link in links for part in ("--find-links", link))],
                         timeout=_UV_PIP_INSTALL_TIMEOUT_S, env=env,
                         stall_watch=_UvStallWatch(_uv_cache_dir(env)))
        if rc == 0:
            return 0
        _raise_if_disk_full(job, rc)
        if rc != _RC_STALLED and not (rc > 0 and _packages_unreachable(job.get("_last_run_output") or ())):
            return rc
    job.update(failed)
    return None


def _python_version(py: str) -> Optional[tuple[int, int]]:
    try:
        out = subprocess.run([py, "-I", "-c", "import sys; print(*sys.version_info[:2])"], capture_output=True,
                             text=True, errors="replace", timeout=15).stdout.split()
        return int(out[0]), int(out[1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def _run_uv_install_with_stall_retry(job: dict, argv: list[str], env: "dict[str, str]") -> int:
    """Run ``uv pip install``; retry a stalled download once, then fail naming the host.

    The retry uses the other sanctioned source when there is one: a user's
    PyPI mirror (``UV_INDEX_URL``/``UV_DEFAULT_INDEX``) falls back to PyPI.
    Engine installs sanction no mirror the user did not choose, so a PyPI
    install retries PyPI over fresh connections. Finished wheels stay in uv's
    cache, so the retry only re-downloads what was in flight.
    """
    watch = _UvStallWatch(_uv_cache_dir(env))
    job["_last_install_mirror"] = _user_index_mirror(env)

    def patient(run_env: "dict[str, str]") -> Callable[[], int]:
        def run() -> int:
            job["_last_install_mirror"] = _user_index_mirror(run_env)
            return _run_logged(job, argv, timeout=_UV_PIP_INSTALL_TIMEOUT_S, env=run_env,
                               stall_watch=_UvStallWatch(watch.cache_dir, patient=True))
        return run

    rc = _run_logged(job, argv, timeout=_UV_PIP_INSTALL_TIMEOUT_S, env=env, stall_watch=watch)
    if rc != _RC_STALLED:
        return rc
    _remember_slow_source(job, patient(env))
    hosts = " / ".join(_index_hosts(argv, env))
    mirror = _user_index_mirror(env)
    retry_env = env
    if mirror:
        # Also drop the mirror where UV_INDEX / UV_EXTRA_INDEX_URL / UV_FIND_LINKS
        # name it: uv tries those before the default index.
        retry_env = _env_without_host(env, mirror)
        job["_last_install_mirror"] = None
        _log(job, f"Download from {hosts} stalled; retrying once from PyPI instead of {mirror} …")
    else:
        _log(job, f"Download from {hosts} stalled; retrying once over fresh connections …")
    rc = _run_logged(job, argv, timeout=_UV_PIP_INSTALL_TIMEOUT_S, env=retry_env,
                     stall_watch=_UvStallWatch(watch.cache_dir))
    if rc != _RC_STALLED:
        return rc
    _remember_slow_source(job, patient(retry_env))
    stall = job.get("_last_run_stall") or {}
    hosts = " / ".join(_index_hosts(argv, retry_env))
    packages = ", ".join(stall.get("packages") or ()) or "a package"
    floor_kb = _UV_STALL_MIN_BYTES_PER_S // 1024
    raise _StepError(
        f"Dependency download stalled twice: {packages} made no progress from {hosts} "
        f"for {stall.get('seconds', int(_UV_STALL_WINDOW_S))} s.",
        f"The connection to {hosts} stopped delivering data (under {floor_kb} KB/s). "
        "Check your internet connection, VPN or firewall; behind a proxy, set "
        "HTTPS_PROXY in Settings → Environment; or set UV_INDEX_URL there to a "
        "PyPI mirror you trust. Then re-run the install — finished downloads are kept.",
    )


def _probe_venv_import(spec: SidecarSpec, checkout: Path) -> None:
    py = _venv_python(checkout / ".venv")
    try:
        probe = (
            _expand(spec.probe_code, checkout)
            if spec.probe_code
            else f"import {spec.probe_module}"
        )
        proc = subprocess.run(
            [str(py), "-c", probe],
            capture_output=True, timeout=_IMPORT_PROBE_TIMEOUT_S,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise _StepError(
            f"Import probe failed to run: {exc}",
            "Re-run the install; if it keeps failing, delete the engine in "
            "Model Catalogue and install again.",
        ) from exc
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", errors="replace")[-500:]
        raise _StepError(
            f"`import {spec.probe_module}` failed in the new venv: {tail}",
            "Re-run the install — dependency resolution resumes and repairs "
            "partial installs. If it keeps failing, use the manual install in "
            "the engine docs.",
        )


def _step_verify(spec: SidecarSpec, job: dict) -> None:
    checkout = managed_checkout(spec)
    _log(job, f"Verifying `import {spec.probe_module}` inside the venv …")
    (checkout / _PREVIOUS_MARKER).unlink(missing_ok=True)
    _probe_venv_import(spec, checkout)
    _check_cancelled(job)
    _job_step(job, "verify")["detail"] = f"import {spec.probe_module} OK"
    marker_text = f"{spec.probe_module}\n"
    if spec.install_revision:
        marker_text += f"{spec.install_revision}\n"
    (checkout / _INSTALL_COMPLETE_MARKER).write_text(marker_text, encoding="utf-8")
    _log(job, "Venv verified.")


# Written into the weights dir after snapshot_download COMPLETES. A partial
# multi-shard download can leave a config + several plausible shards on
# disk, so file heuristics alone would declare a killed-mid-download install
# healthy and never resume it (the sidecar edition of #352). Only this
# installer writes the marker; user-managed clones never hit this path.
_WEIGHTS_COMPLETE_MARKER = ".omnivoice_weights_complete"


def _weights_present(spec: SidecarSpec, *, complete: bool = False) -> bool:
    """True only for a COMPLETED weights download: the completion marker
    plus a sanity floor (the expected config + one ≥5 MB weight file — the same
    truncated-download floor the model store uses).

    With ``complete=True`` every entry of ``weights_manifest`` must be present.
    Otherwise an install that still holds the earlier release's
    ``weights_manifest_legacy`` counts as usable and only offers the repair
    that fetches the new files.
    """
    wdir = managed_checkout(spec) / spec.weights_subdir
    try:
        marker = (wdir / _WEIGHTS_COMPLETE_MARKER).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return False
    expected = [spec.weights_repo_id or "", spec.weights_revision or ""]
    actual = marker[:2] if len(marker) >= 2 else marker + [""]
    if actual != expected:
        return False
    if not spec.weights_manifest:
        return _weights_floor_ok(wdir, config_names=spec.weights_config_names)
    if not _missing_weight_files(wdir, spec.weights_manifest):
        return True
    if not complete and spec.weights_manifest_legacy:
        return not _missing_weight_files(wdir, spec.weights_manifest_legacy)
    return False


def _missing_weight_files(
    wdir: Path, expected: Iterable[tuple[str, int]],
) -> "list[str]":
    """Names of expected files that are absent, empty, or the wrong size.

    ``snapshot_download(local_dir=...)`` puts each repo-relative name directly
    under *wdir*, so the file list the Hub reports for the revision is the
    completeness proof. The floor below is only the fallback for a Host that
    cannot be asked: one finished shard of a multi-shard model satisfies it.
    """
    missing = []
    for name, size in expected:
        try:
            actual = (wdir / name).stat().st_size
        except OSError:
            missing.append(name)
            continue
        if actual <= 0 or (size > 0 and actual != size):
            missing.append(name)
    return missing


def _weights_floor_ok(wdir: Path, *, config_names: tuple[str, ...] = ("config.yaml",)) -> bool:
    if not any((wdir / name).is_file() for name in config_names):
        return False
    floor = 5 * 1024 * 1024
    try:
        for root, _dirs, files in os.walk(wdir):
            for f in files:
                try:
                    if os.path.getsize(os.path.join(root, f)) >= floor:
                        return True
                except OSError:
                    continue
    except OSError:
        pass  # unreadable weights dir — treat as not present
    return False


def _cancellable_tqdm(job: dict, base: "type | None") -> type:
    """*base* that raises on its next update once the install is cancelled, the
    only way to stop ``snapshot_download``. Its partial files stay for a resume."""
    if base is None:
        from huggingface_hub.utils import tqdm as base  # type: ignore[no-redef]

    class CancellableTqdm(base):  # type: ignore[misc, valid-type]
        def update(self, n=1):
            _check_cancelled(job)
            return super().update(n)

    return CancellableTqdm


def _weights_from_modelscope(spec: SidecarSpec, job: dict, wdir: Path, files: list) -> None:
    """Put the listed *files* into *wdir*, each checked by its SHA-256."""
    from services import modelscope_source
    from services.segmented_download import DownloadCancelled

    total = sum(f.size for f in files)
    got: dict[str, int] = {}

    def progress(path: str, count: int, *, resumed: bool = False) -> None:
        got[path] = count if resumed else got.get(path, 0) + count
        done = min(sum(got.values()), total)
        job["weights_progress"] = {
            "filename": path, "downloaded": done, "total": total,
            "pct": done / total if total else 0.0,
        }

    for file in files:
        dest = wdir / file.path
        if not dest.is_file():
            continue
        _check_cancelled(job)
        with dest.open("rb") as fh:
            same = dest.stat().st_size == file.size and (
                hashlib.file_digest(fh, "sha256").hexdigest() == file.sha256)
        if same:
            got[file.path] = file.size
        else:
            dest.unlink()  # another revision's file
    try:
        modelscope_source.fetch(
            spec.weights_repo_id or "", files, lambda f: str(wdir / f.path),
            cancelled=job["_cancel"].is_set, on_bytes=progress,
            on_resume=lambda path, kept: progress(path, kept, resumed=True))
    except DownloadCancelled:
        _check_cancelled(job)
        raise
    except Exception as exc:
        if _is_disk_full(exc):
            raise _StepError(f"Model weight download failed: {_redact(exc)}", _DISK_FULL_REMEDIATION) from exc
        raise _StepError(
            f"Model weight download failed on Hugging Face, its mirror and ModelScope: {_redact(exc)}",
            "Re-run the install — the download resumes where it stopped. "
            "Check Settings → Network (HF endpoint / proxy) if it keeps failing.",
        ) from exc


def _step_fetch_weights(spec: SidecarSpec, job: dict) -> None:
    step = _job_step(job, "fetch_weights")
    if not spec.weights_repo_id:
        step["state"] = "skipped"
        step["detail"] = "engine has no bundled-weights requirement"
        return
    # A legacy install is usable, but a repair must still fetch the manifest
    # entries added since (e.g. ACE Music's INT4 language model).
    if _weights_present(spec, complete=True):
        step["state"] = "done"
        step["detail"] = "weights already present"
        _log(job, "Model weights already present — skipping download.")
        return

    wdir = managed_checkout(spec) / spec.weights_subdir
    wdir.mkdir(parents=True, exist_ok=True)
    _log(job, f"Downloading {spec.weights_repo_id} → {wdir} (several GB — resumable) …")

    from huggingface_hub import snapshot_download
    from services import endpoint_race
    from services import hf_revisions, modelscope_source
    from services.hf_auth import token_for_endpoint
    from services.token_resolver import resolve as resolve_token
    from utils import hf_progress

    # Mirror per-file byte progress into the job so the polling UI can show
    # it — same tqdm hook the model store's SSE feed uses.
    def _listener(ev: dict) -> None:
        try:
            # Only mirror events for OUR repo — a concurrent model-store
            # download must not scribble its progress into this job.
            if ev.get("repo_id") not in (None, spec.weights_repo_id):
                return
            job["weights_progress"] = {
                "filename": ev.get("filename"),
                "downloaded": ev.get("downloaded"),
                "total": ev.get("total"),
                "pct": ev.get("pct"),
            }
        except Exception:
            pass  # progress mirroring is advisory — never break the download

    listener_id = hf_progress.register_listener(_listener)
    repo_token = hf_progress.current_repo_id.set(spec.weights_repo_id)
    try:
        # Tracks the repo's default branch on purpose (same policy as every
        # other model download in the app — see setup/download.py): the
        # source checkout is unpinned upstream `main` anyway, and hf_hub
        # checksum-verifies each artifact. Hence the B615 waiver below.
        # resolve() returns a record (or None); huggingface_hub needs the string.
        _record = resolve_token()
        _bearer = getattr(_record, "token", None) if _record else None
        endpoint = endpoint_race.effective_endpoint()
        kwargs: dict = {
            "repo_id": spec.weights_repo_id,
            "local_dir": str(wdir),
            "token": token_for_endpoint(endpoint, _bearer),
        }
        if spec.weights_revision:
            kwargs["revision"] = spec.weights_revision
        if spec.weights_allow_patterns:
            kwargs["allow_patterns"] = list(spec.weights_allow_patterns)
        if endpoint:
            kwargs["endpoint"] = endpoint
        kwargs["tqdm_class"] = _cancellable_tqdm(job, hf_progress.tracked_tqdm_class())
        # What this revision is supposed to hold, asked before the transfer.
        # snapshot_download can return an existing incomplete snapshot instead of
        # raising (a Hub metadata timeout), so "it returned" proves nothing — the
        # same reasoning services/hf_revisions records for the model store. The
        # list comes from the Hub's tree for the revision, not a local_dir dry
        # run, which can report an older local file's size. A failed listing
        # (offline, restricted mirror) is not proof either, so the size floor
        # below remains the documented fallback.
        expected = spec.weights_manifest or hf_revisions.fetch_revision_files(**kwargs)
        tried = {(endpoint or endpoint_race.CANONICAL_ENDPOINT).rstrip("/")}
        for attempt in itertools.count():
            try:
                snapshot_download(**kwargs)  # nosec B615 — deliberate default-branch policy, see above
                break
            except Exception as exc:
                _check_cancelled(job)  # the Hub client may have wrapped it
                if _is_disk_full(exc):
                    raise _StepError(f"Model weight download failed: {_redact(exc)}", _DISK_FULL_REMEDIATION) from exc
                # A public probe cannot prove that this repository's files
                # work. Match setup/cache repair: only an automatic, network-
                # classified failure that changes the winner gets one retry.
                if attempt == 0 and endpoint_race.reselect_after_failure(spec.weights_repo_id, str(exc)):
                    endpoint = endpoint_race.effective_endpoint()
                    if endpoint:
                        kwargs["endpoint"] = endpoint
                    else:
                        kwargs.pop("endpoint", None)
                    kwargs["token"] = token_for_endpoint(endpoint, _bearer)
                    tried.add((endpoint or endpoint_race.CANONICAL_ENDPOINT).rstrip("/"))
                    _log(job, "Download endpoint changed — retrying model weights once.")
                    continue
                # A scanner holding a just-written file; network errors are
                # already retried inside huggingface_hub.
                if attempt == 0 and _transient_cause((f"{type(exc).__name__}: {exc}",)) == "file-lock":
                    _log(job, "A downloaded model file was in use; resuming once …")
                    _pause(job, _RETRY_DELAY_S)
                    continue
                from core.failure import hub_failure_cause, is_hf_connectivity_error

                files = modelscope_source.files_for(
                    spec.weights_repo_id, spec.weights_revision or "", spec.weights_allow_patterns)
                if files and is_hf_connectivity_error(str(exc)) and modelscope_source.allowed():
                    other = next((h for h in modelscope_source.HUB_HOSTS if h not in tried), None)
                    if other and not modelscope_source.hub_blocked():
                        tried.add(other)
                        kwargs.update(endpoint=other, token=token_for_endpoint(other, _bearer))
                        _log(job, f"Trying {other} …")
                        continue
                    _log(job, "Hugging Face and its mirror failed; downloading the same files from ModelScope …")
                    _weights_from_modelscope(spec, job, wdir, files)
                    expected = [(f.path, f.size) for f in files]
                    break
                raise _StepError(
                    f"Model weight download failed: {_redact(exc)} {hub_failure_cause(exc)}".rstrip(),
                    "Re-run the install — the download resumes where it stopped. "
                    "Check Settings → Network (HF endpoint / proxy) if it keeps failing.",
                ) from exc
    finally:
        hf_progress.unregister_listener(listener_id)
        hf_progress.current_repo_id.reset(repo_token)

    missing = _missing_weight_files(wdir, expected) if expected else []
    if missing:
        raise _StepError(
            f"Weight download finished but {len(missing)} file(s) this revision "
            f"declares are missing or short (first: {missing[0]}) — the download "
            "was interrupted.",
            "Re-run the install to resume the download.",
        )
    if not expected and not _weights_floor_ok(wdir, config_names=spec.weights_config_names):
        raise _StepError(
            "Weight download finished but no plausible weight files were found — "
            "the download was likely interrupted.",
            "Re-run the install to resume the download.",
        )
    # Either the Hub named every expected file and all of them are on disk at
    # their declared size, or the Hub could not be asked and the size floor
    # stands in. Only then is the dir marked complete, so _weights_present and
    # the health check stop treating it as a partial.
    (wdir / _WEIGHTS_COMPLETE_MARKER).write_text(
        f"{spec.weights_repo_id}\n{spec.weights_revision or ''}\n{time.time():.0f}\n",
        encoding="utf-8",
    )
    step["detail"] = "weights downloaded"
    _log(job, "Model weights downloaded.")


def _step_persist(spec: SidecarSpec, job: dict) -> None:
    _persist(spec)
    _job_step(job, "persist")["detail"] = f"{spec.env_var}={managed_checkout(spec)}"
    _log(job, f"Saved {spec.env_var} — the engine is ready to use, no restart needed.")


# ── Subprocess runner with live log capture ────────────────────────────────


def _install_containment_kwargs() -> dict:
    """Nested process-group/Job ownership is supplied by ``spawn_owned``."""
    return {}


def _uv_cache_dir(env: "dict[str, str]") -> Path:
    """The cache directory uv uses under *env* (uv's documented defaults)."""
    if env.get("UV_CACHE_DIR"):
        return Path(env["UV_CACHE_DIR"])
    if sys.platform == "win32":
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "uv" / "cache"
    return Path(env.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "uv"


def _uv_temp_sizes(cache_dir: Path) -> dict[str, int]:
    """Bytes in each of uv's in-flight ``.tmp*`` entries at the cache root.

    uv streams a wheel into a temporary entry at the cache root and moves it
    into place when finished (the same signal Electron's setup watches)."""
    sizes: dict[str, int] = {}
    try:
        entries = [e for e in os.scandir(cache_dir) if e.name.startswith(".tmp")]
    except OSError:
        return sizes
    for entry in entries:
        try:
            sizes[entry.name] = (
                _dir_size_bytes(Path(entry.path)) if entry.is_dir() else entry.stat().st_size
            )
        except OSError:
            continue
    return sizes


# Prints every path a file of the given process tree has open, one JSON string
# per line. Run in a child on Windows; see _open_file_paths.
_OPEN_FILES_SCRIPT = """
import json, sys
import psutil
try:
    parent = psutil.Process(int(sys.argv[1]))
    procs = [parent, *parent.children(recursive=True)]
except (psutil.Error, OSError):
    procs = []
for p in procs:
    try:
        files = p.open_files()
    except (psutil.Error, OSError):
        continue
    for f in files:
        print(json.dumps(f.path), flush=True)
"""


def _open_file_paths(pid: int) -> list[str]:
    """Paths open in *pid*'s process tree; empty when that cannot be told.

    On Windows psutil walks raw system handles, which can fault natively: it
    ended the whole backend with 0xC0000005 during an engine install (#4861).
    There it runs in a throwaway child, so a fault only loses one sample.
    """
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                [sys.executable, "-c", _OPEN_FILES_SCRIPT, str(pid)],
                capture_output=True, encoding="utf-8", errors="replace",
                timeout=30, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        paths = []
        for line in (out or "").splitlines():
            try:
                paths.append(str(json.loads(line)))
            except ValueError:
                continue  # cut off by a fault mid-line
        return paths
    try:
        import psutil
    except ImportError:
        return []
    try:
        parent = psutil.Process(pid)
        procs = [parent, *parent.children(recursive=True)]
    except (psutil.Error, OSError):
        return []
    paths = []
    for p in procs:
        try:
            paths += [f.path for f in p.open_files()]
        except (psutil.Error, OSError):
            continue
    return paths


def _uv_temp_entries_open_by(pid: int, cache_dir: Path) -> set[str]:
    """Cache-root ``.tmp*`` entries (normcased names) a file of *pid*'s tree has open.

    The uv cache is shared by every install, so this is how a run tells its
    own in-flight downloads from another engine's. A file that is open but
    has no name (uv's buffered fallback on Linux/macOS) is not listed, so such
    a download is never attributed — and therefore never judged stalled.
    """
    root = os.path.normcase(os.path.realpath(cache_dir)) + os.sep
    owned: set[str] = set()
    for opened in _open_file_paths(pid):
        path = os.path.normcase(opened)
        if not path.startswith(root):
            path = os.path.normcase(os.path.realpath(opened))
        if path.startswith(root):
            name = path[len(root):].split(os.sep, 1)[0]
            if name.startswith(".tmp"):
                owned.add(name)
    return owned


_UV_DOWNLOADING_RE = re.compile(r"^\s*Downloading\s+(\S+)(?:\s+\(([^)]*)\))?\s*$")
_UV_DOWNLOADED_RE = re.compile(r"^\s*Downloaded\s+(\S+)\s*$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclass
class _UvStallWatch:
    """Detects a uv download that stopped making progress.

    Progress is any new output line, or growth of this run's own in-flight
    files of at least ``_UV_STALL_MIN_BYTES_PER_S`` over
    ``_UV_STALL_WINDOW_S`` (``_UV_PATIENT_MIN_BYTES_PER_S`` when patient).
    Measured growth also renews the step timeout, so a large download may take
    as long as it needs. Only judged while uv has announced a download it
    has not finished, and only while one of the cache's in-flight entries is
    observably this run's (a file in it is open by the uv process tree).
    Without such an entry — no cache directory, uv's unnamed buffered-fallback
    file, a platform that cannot list open files — a slow but healthy
    download cannot be told from a stall, so it is never killed; the step
    timeout still bounds it. Another engine's download in the shared cache
    never counts as this run's progress."""

    cache_dir: Optional[Path]
    patient: bool = False
    downloading: dict = field(default_factory=dict)
    last_line: float = field(default_factory=time.monotonic)
    # The drain thread writes `downloading` while the waiting thread reads it.
    lock: threading.Lock = field(default_factory=threading.Lock)

    def observe(self, line: str) -> None:
        text = _ANSI_RE.sub("", line).rstrip()
        with self.lock:
            self.last_line = time.monotonic()
            if m := _UV_DOWNLOADING_RE.match(text):
                self.downloading[m.group(1)] = m.group(2)
            elif m := _UV_DOWNLOADED_RE.match(text):
                self.downloading.pop(m.group(1), None)

    def quiet_since(self, since: float) -> bool:
        """True when a download is pending and no line arrived after *since*.

        Read under the lock ``observe`` takes, so the decision to kill and the
        drain thread's newest line are judged against the same state."""
        with self.lock:
            return self.last_line <= since and bool(self.downloading)

    def stalled_packages(self) -> list[str]:
        with self.lock:
            return [f"{name} ({size})" if size else name for name, size in self.downloading.items()]


@dataclass
class _ResolvedVersions(_UvStallWatch):
    """Reads ``+ name==version`` from a uv dry run instead of watching it."""

    versions: dict = field(default_factory=dict)

    def observe(self, line: str) -> None:
        if m := re.match(r"\s*\+ ([A-Za-z0-9._-]+)==(\S+)", _ANSI_RE.sub("", line)):
            self.versions[m.group(1).lower()] = m.group(2)


def _wait_unless_cancelled(job: dict, proc: "subprocess.Popen", timeout: float) -> int:
    """``proc.wait(timeout)`` that raises as soon as the install is cancelled."""
    end = time.monotonic() + timeout
    while True:
        _check_cancelled(job)
        left = end - time.monotonic()
        try:
            return proc.wait(timeout=max(0.0, min(left, _CANCEL_POLL_S)))
        except subprocess.TimeoutExpired:
            if left <= _CANCEL_POLL_S:
                raise


def _run_logged(job: dict, argv: list[str], *, timeout: float,
                env: "dict[str, str] | None" = None,
                stall_watch: "_UvStallWatch | None" = None) -> int:
    """:func:`_run_logged_once`, and every uv call of an install trusts this
    computer's certificates once one of them met an issuer uv does not know.

    A company proxy or antivirus adds its certificate to the system store, not
    to uv's own list. Hashes are checked as before.
    """
    def run(run_env: "dict[str, str] | None") -> int:
        return _run_logged_once(job, argv, timeout=timeout, env=run_env, stall_watch=stall_watch)

    if Path(argv[0] or "").stem.lower() != "uv":
        return run(env)

    def trusting() -> int:
        return run({**(os.environ if env is None else env), "UV_SYSTEM_CERTS": "1"})

    if job.get("_uv_system_certs"):
        return trusting()
    rc = run(env)
    chosen = any(k in (os.environ if env is None else env) for k in _UV_CERTIFICATE_ENV_VARS)
    if rc <= 0 or chosen or not _certificate_untrusted(job.get("_last_run_output") or ()):
        return rc
    job["_uv_system_certs"] = True
    _log(job, "The download's certificate is not known to uv; using this computer's own certificates.")
    return trusting()


def _run_logged_once(job: dict, argv: list[str], *, timeout: float,
                     env: "dict[str, str] | None" = None,
                     stall_watch: "_UvStallWatch | None" = None) -> int:
    """Run *argv*, streaming combined stdout+stderr lines into the job log.

    Returns the exit code; -1 on timeout (process tree killed) or spawn
    failure. argv-list only — never a shell string — so paths with spaces
    are safe on every platform. ``env=None`` inherits the parent environment.
    This process's own lines are also kept in ``job["_last_run_output"]`` (reset
    per call, hidden from the status payload) so a caller can diagnose its own
    failure without reading earlier steps' log output.

    The stdout drain runs on its own daemon thread and the main flow blocks
    on ``proc.wait(timeout=…)``. That bounds the step even when a grandchild
    (uv resolver worker, git helper) inherits the pipe and outlives the
    killed child — a blocking ``for line in proc.stdout`` on this thread
    would hang past the timeout waiting for pipe EOF.
    """
    # ``spawn_owned`` creates the local timeout group/Job before the operation
    # starts. POSIX links it to backend death through a control pipe; Windows
    # retains a kill-on-close Job handle in this backend process.
    _check_cancelled(job)
    popen_kwargs = _install_containment_kwargs()
    tail: deque[str] = deque(maxlen=60)
    job["_last_run_output"] = tail
    # The live record: a long install pushes early announcements out of `tail`.
    job["_last_run_pending"] = stall_watch.downloading if stall_watch is not None else {}
    try:
        proc = spawn_owned(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **popen_kwargs,
        )
    except OSError as exc:
        _log(job, f"failed to spawn {argv[0]}: {exc}")
        return -1

    def _drain() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                _log(job, line)
                tail.append(line)
                if stall_watch is not None:
                    stall_watch.observe(line)
        except (OSError, ValueError):
            pass  # pipe closed by the timeout kill — nothing left to read

    drain = threading.Thread(target=_drain, daemon=True)
    drain.start()
    deadline = time.monotonic() + timeout
    window_start = time.monotonic()
    # Growth per in-flight entry this window; summed over `owned` only when
    # judging, so an entry attributed late still counts its earlier growth.
    window_growth: dict[str, int] = {}
    owned: set[str] = set()
    floor = _UV_PATIENT_MIN_BYTES_PER_S if stall_watch and stall_watch.patient else _UV_STALL_MIN_BYTES_PER_S
    # The same growth since the step timeout was last renewed, output or not.
    renew_start = window_start
    renew_growth: dict[str, int] = {}
    ever_owned: set[str] = set()
    sizes = _uv_temp_sizes(stall_watch.cache_dir) if stall_watch and stall_watch.cache_dir else {}
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _kill_tree(proc)
            _log(job, f"process timed out after {timeout:.0f}s — killed")
            return -1
        try:
            rc = _wait_unless_cancelled(
                job, proc, min(remaining, _UV_STALL_POLL_S) if stall_watch else remaining)
            break
        except _InstallCancelled:
            _kill_tree(proc)
            while proc.poll() is None:
                # Stays "cancelling" until its files are really free again.
                _kill_tree(proc)
            drain.join(5.0)
            raise
        except subprocess.TimeoutExpired:
            if stall_watch is None:
                continue
        cache = stall_watch.cache_dir
        if cache is None or not cache.is_dir():
            continue
        now = time.monotonic()
        current = {os.path.normcase(name): n for name, n in _uv_temp_sizes(cache).items()}
        # Growth per entry, so a finished download moving out of the cache
        # root never reads as negative progress for the others.
        for name, n in current.items():
            grown = max(0, n - sizes.get(name, 0))
            window_growth[name] = window_growth.get(name, 0) + grown
            renew_growth[name] = renew_growth.get(name, 0) + grown
        sizes = current
        quiet = stall_watch.quiet_since(window_start)
        owned = (owned & current.keys()) | (
            _uv_temp_entries_open_by(proc.pid, cache) & current.keys()
        )
        ever_owned |= owned
        if now - renew_start >= _UV_STALL_WINDOW_S:
            # uv cannot resume a file: ending a slow download that moves would
            # start it over on every attempt and never finish.
            if sum(renew_growth.get(name, 0) for name in ever_owned) >= max(1, floor * (now - renew_start)):
                deadline = now + timeout
            renew_start, renew_growth = now, {}
        if not quiet:
            window_start, window_growth = now, {}
            continue
        elapsed = now - window_start
        if elapsed < _UV_STALL_WINDOW_S:
            continue
        if not owned:
            # Nothing in flight is observably this run's: never kill blind.
            window_start, window_growth = now, {}
            continue
        received = sum(window_growth.get(name, 0) for name in owned)
        if received >= floor * elapsed:
            window_start, window_growth = now, {}
            continue
        # Output may have resumed while this poll measured the cache (#4714
        # review): re-judge under the watch's lock right before killing. The
        # lock is not held across the kill, so the drain thread never waits on it.
        if not stall_watch.quiet_since(window_start):
            window_start, window_growth = time.monotonic(), {}
            continue
        _kill_tree(proc)
        packages = stall_watch.stalled_packages()
        job["_last_run_stall"] = {"packages": packages, "seconds": int(elapsed), "bytes": received}
        _log(job, f"download stalled: no progress on {', '.join(packages)} for "
                  f"{elapsed:.0f}s — killed")
        drain.join(5.0)
        return _RC_STALLED
    drain.join(5.0)  # give the drain a moment to flush the tail
    return rc if rc is not None else -1


def _kill_tree(proc: "subprocess.Popen") -> None:
    """Kill an operation through its stable nested group/Job owner."""
    if isinstance(proc, (OwnedPopen, WindowsJobPopen)):
        # The retained supervisor/process-group or nested Job is the stable
        # per-operation owner.  Do not fall back to a direct PID kill.
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return
        return
    # A test double or a legacy caller without the nested owner can only be
    # stopped through its stable direct-process handle.
    try:
        proc.kill()
    except OSError:
        pass  # process already exited


__all__ = [
    "SPECS",
    "SidecarSpec",
    "cancel_install",
    "disk_space_error",
    "get_spec",
    "get_status",
    "managed_checkout",
    "managed_root",
    "persistent_env_vars",
    "start_install",
    "uninstall",
]
