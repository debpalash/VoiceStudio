"""audio.cpp TTS backend — Breeze-TTS-2 via a managed native server.

audio.cpp (0xShug0/audio.cpp) is a pure-C++ ggml runtime: prebuilt
``audiocpp_server`` binaries for Windows/macOS/Linux, no Python venv, no
``transformers`` pin — so this engine needs neither the venv-isolation
(``engines.dots_tts``) nor the per-generate CLI-spawn (``engines
.omnivoice_gguf``) patterns. The parent instead:

1. resolves the binary + GGUF model (``bootstrap.py``),
2. spawns ONE long-lived ``audiocpp_server`` on 127.0.0.1 (lazy model load,
   so model memory is only held after the first generate), and
3. speaks its OpenAI-style ``POST /v1/audio/speech`` per generate.

v1 serves the ``breeze_tts`` family only (Breeze-TTS-2, en+zh, voice clone
+ voice design + voice direction). The server is task-agnostic on the
speech route — reference-audio presence selects clone/direction vs design —
so a single ``task: tts`` model entry covers all three modes.

License honesty: Breeze-TTS-2 weights (``BreezeBlue/Breeze-TTS-2`` and the
audio.cpp GGUF repack) are RESEARCH AND NON-COMMERCIAL ONLY
(``BreezeBlue Research and Non-Commercial License``); only the audio.cpp
code is Apache-2.0. There is no in-tree acceptance dialog for this engine
yet (settings ``/license`` allow-list), so the restriction is surfaced in
the display name, the install hint, and ``docs/engines/audio-cpp.md`` —
not silently.
"""
from __future__ import annotations

import atexit
import base64
import http.client
import io
import json
import logging
import os
import secrets

# Used only for stream constants; spawn_owned performs the process launch.
import subprocess  # nosec B404
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.contained_subprocess import spawn_owned
from engines.audiocpp.routing import _device_min_vram_gb, compute_profile
from services.expression import DRAMA3_INLINE_TAGS
from services.inference_cancellation import (
    current_cancellation,
    raise_if_cancelled,
    supervise_child,
)
from services.tts_backend import TTSBackend, TTSInputError

if TYPE_CHECKING:
    import torch

logger = logging.getLogger("omnivoice.audiocpp")

#: Engine id in the TTS registry.
ENGINE_ID = "audiocpp"

#: How long to wait for ``/health`` after spawning the server (first spawn
#: extracts nothing heavy — the model loads lazily on first generate).
_HEALTH_TIMEOUT_S = 120.0

#: Finish the inner HTTP request before the canonical generation guard can
#: abandon its worker thread. This leaves enough time to terminate the owned
#: native process and release its model memory synchronously.
_TERMINATE_GRACE_S = 5.0
_TERMINATE_KILL_S = 5.0
_GENERATE_TIMEOUT_MARGIN_S = (
    _TERMINATE_GRACE_S + _TERMINATE_KILL_S + 5.0
)


class _GenerationTimedOut(RuntimeError):
    """The server was working but too slow; another device would not be faster."""


def _another_device_may_help(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, _GenerationTimedOut)):
        return False
    cause = exc.__cause__
    # 4xx: the server understood the request and refused it.
    return not (isinstance(cause, urllib.error.HTTPError) and cause.code < 500)


# ── pure request/config builders (unit-tested, no I/O) ──────────────────────


def _cpu_thread_count() -> int:
    """Use up to 16 physical cores, with a stdlib fallback."""
    try:
        import psutil

        cores = psutil.cpu_count(logical=False)
    except (ImportError, OSError):
        cores = None
    return min(16, max(1, cores or os.cpu_count() or 1))


def build_server_config(
    *, model_id: str, family: str, model_path: str, port: int,
    backend: str = "cpu", device: int = 0,
    execution_target: str | None = None,
) -> dict:
    """``server.json`` dict for the managed ``audiocpp_server``.

    ``lazy_load`` defers the ~4.73 GiB GGUF load to the first generate;
    ``max_loaded_models: 1`` bounds residency to the one model we serve.
    """
    return {
        "host": "127.0.0.1",
        "port": port,
        "backend": backend,
        "device": device,
        # The pinned CPU runtime scales strongly through 16 workers while
        # producing byte-identical audio.
        "threads": _cpu_thread_count()
        if (execution_target or backend) == "cpu" else 1,
        "lazy_load": True,
        "max_loaded_models": 1,
        "models": [
            {
                "id": model_id,
                "family": family,
                "path": model_path,
                "task": "tts",
                "mode": "offline",
            }
        ],
    }


def build_speech_payload(
    *, model_id: str, text: str, ref_audio: str | None = None,
    ref_text: str | None = None, instructions: str | None = None,
    guidance_scale: float | None = None, seed: int | None = None,
) -> dict:
    """``POST /v1/audio/speech`` JSON body.

    Field spellings verified against ``app/server/runtime.cpp``
    (``build_speech_request``): ``instructions`` (plural, OpenAI spelling)
    feeds the ``instruction`` request option; ``reference_text`` and
    ``guidance_scale``/``seed`` pass through top-level; ``voice_ref`` takes
    a ``{"type": "path", ...}`` object so the reference stays on disk
    (the 5 MiB base64 cap never bites). ``response_format: json`` returns
    the WAV base64-in-JSON — one round trip, no binary framing.
    """
    payload: dict[str, Any] = {
        "model": model_id,
        "input": text,
        "response_format": "json",
    }
    if instructions:
        payload["instructions"] = instructions
    if ref_audio:
        payload["voice_ref"] = {"type": "path", "path": str(ref_audio)}
        if ref_text:
            payload["reference_text"] = ref_text
    if guidance_scale is not None:
        payload["guidance_scale"] = float(guidance_scale)
    if seed is not None:
        payload["seed"] = int(seed)
    return payload


def decode_speech_json(obj: dict) -> tuple[int, object]:
    """``(sample_rate, mono float32 numpy)`` from a ``response_format=json``
    speech body. Raises ``ValueError`` on a server error payload."""
    if not isinstance(obj, dict):
        raise TypeError(f"audio.cpp speech reply is not JSON: {obj!r:.120}")
    if "audio" not in obj:
        raise ValueError(f"audio.cpp speech failed: {obj.get('error', obj)!r:.300}")
    import numpy as np
    import soundfile as sf

    wav_bytes = base64.b64decode(obj["audio"])
    wav, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
    wav = np.asarray(wav, dtype=np.float32)
    if wav.ndim > 1:
        wav = wav.mean(axis=-1)
    return int(sr), wav


# ── backend ─────────────────────────────────────────────────────────────────


class AudioCPPBackend(TTSBackend):
    """Breeze-TTS-2 through a parent-managed ``audiocpp_server``."""

    id = ENGINE_ID
    honours_speed = False  # generate() never reads speed
    display_name = (
        "audio.cpp · Breeze-TTS-2 (native GGUF, en+zh, clone+design; "
        "weights research/non-commercial)"
    )
    supports_voice_design = True
    # The seed travels in the request body; the C++ server's sampler never
    # sees the parent's torch RNG, so /generate must forward it (#3413).
    supports_generation_seed = True
    applies_own_mastering = True  # model-decoded 24 kHz studio output
    # The server payload carries guidance_scale but no step count — explicit
    # num_step 400s instead of silently doing nothing (#3654).
    supports_num_step = False
    gpu_compat = ("cpu",)
    runs_out_of_process = True
    # The matrix label and self-test route use the subprocess marker.
    _is_subprocess_isolated = True
    _DEFAULT_SAMPLE_RATE = 24000  # Breeze-TTS-2 native rate
    #: audio.cpp model package this engine serves (bootstrap.ModelPackage).
    #: Resolved lazily so importing this module never imports bootstrap.
    _package_name = "BREEZE"

    @classmethod
    def _package(cls):
        from engines.audiocpp import bootstrap

        return getattr(bootstrap, cls._package_name)

    @classmethod
    def _server_binary(cls):
        from engines.audiocpp import bootstrap

        return bootstrap.resolve_server_binary()

    @classmethod
    def _runtime(cls, caps=None):
        from engines.audiocpp import bootstrap

        package = cls._package()
        return package, bootstrap.resolve_compute_selection(caps, family=package.family), {}

    def __init__(self) -> None:
        self._loaded_package = None
        self._proc: Any | None = None
        self._port: int | None = None
        self._server_model_id: str | None = None
        self._sr = self._DEFAULT_SAMPLE_RATE
        self._lock = threading.RLock()
        self._server_json: Path | None = None
        self._selection = None
        self._device = None
        self._provider = None

    # ── availability ────────────────────────────────────────────────────

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        from engines.audiocpp import bootstrap

        try:
            cls._server_binary()
            bootstrap.resolve_model_file(cls._package())
        except RuntimeError as exc:
            return False, str(exc)
        return True, "ready"

    @classmethod
    def runtime_compute_profile(cls, caps) -> dict:
        return compute_profile(cls, caps)

    # ── TTSBackend protocol ─────────────────────────────────────────────

    @property
    def sample_rate(self) -> int:
        return self._sr

    @property
    def supported_languages(self) -> list[str]:
        return ["en", "zh"]

    def model_identity(self) -> str | None:
        from engines.audiocpp import bootstrap

        package = self._package()
        return f"{package.family}/{bootstrap.package_filename(package)}"

    # ── server lifecycle ────────────────────────────────────────────────

    def _base_url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    def _ensure_loaded(self) -> None:
        """Spawn the server (once) and wait for ``/health``. Idempotent."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                if self._loaded_package == self._package() and not self._better_device():
                    return
                # A higher-priority package may have been installed while
                # the previous one was still serving requests, or the GPU
                # answered after a slow start had left the server on the CPU.
                self._terminate_server()
            self._proc = None  # stale handle — respawn below
            from engines.audiocpp import bootstrap

            binary = self._server_binary()
            package, selection, options = self._runtime()
            model_file = bootstrap.resolve_model_file(package)
            self._port = bootstrap.server_port(package)
            # The random model id is a per-launch challenge. Before sending
            # speech text or a reference path, _verify_server_identity asks
            # /v1/models to prove this is the child configured by this process,
            # not an unrelated listener that pre-bound the loopback port.
            self._server_model_id = f"{package.model_id}-{secrets.token_hex(16)}"
            config = build_server_config(
                model_id=self._server_model_id,
                family=package.family,
                model_path=str(model_file),
                port=self._port,
                backend=selection.device.backend,
                device=selection.device.index,
                execution_target=selection.device.target,
            )
            if options:
                config["models"][0]["session_options"] = options
                config["threads"] = min(6, _cpu_thread_count())
            if selection.fallback_reason:
                logger.info("audio.cpp: %s", selection.fallback_reason)
            self._loaded_package = package
            self._selection = selection
            self._device = selection.device.target
            self._provider = selection.device.backend
            from core.config import DATA_DIR

            workdir = Path(str(DATA_DIR)) / package.workdir
            workdir.mkdir(parents=True, exist_ok=True)
            self._server_json = workdir / "server.json"
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            config_fd = os.open(self._server_json, flags, 0o600)
            try:
                if os.name != "nt":
                    os.fchmod(config_fd, 0o600)
                with os.fdopen(config_fd, "w", encoding="utf-8") as config_fh:
                    config_fd = -1
                    json.dump(config, config_fh, indent=2)
            finally:
                if config_fd >= 0:
                    os.close(config_fd)
            log_path = workdir / "server.log"
            logger.info(
                "audio.cpp: starting %s (backend=%s, device=%d, port=%d, model=%s)",
                binary.name, selection.device.backend, selection.device.index,
                self._port, model_file.name,
            )
            with open(log_path, "ab") as log_fh:
                self._proc = spawn_owned(
                    [str(binary), "--config", str(self._server_json)],
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                )
            atexit.register(self._terminate_server)
            self._wait_for_health()

    def _better_device(self) -> bool:
        """Whether a server started on the CPU only because the devices could
        not be listed in time can now move to another one."""
        if self._selection is None or not self._selection.provisional:
            return False
        found = self._runtime()[1]
        if found.provisional:
            return False
        if found.device.backend == self._selection.device.backend:
            self._selection = found  # the CPU after all: nothing to restart
            return False
        return True

    def _wait_for_health(self) -> None:
        if self._proc is None or self._port is None:
            raise RuntimeError("managed audio.cpp server was not started")
        deadline = time.monotonic() + _HEALTH_TIMEOUT_S
        last_err = "unknown"
        url = self._base_url() + "/health"
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(
                    "audiocpp_server exited during startup "
                    f"(code {self._proc.returncode}). See the server log next "
                    "to server.json under the app data audiocpp/ directory — "
                    "the managed port may already be in use."
                )
            try:
                # ``url`` is always the hard-coded loopback host plus a
                # validated integer port; arbitrary schemes are impossible.
                with urllib.request.urlopen(url, timeout=5) as resp:  # nosec B310
                    if resp.status == 200:
                        self._verify_server_identity()
                        if self._proc.poll() is None:
                            logger.info(
                                "audio.cpp: managed server is healthy on loopback"
                            )
                            return
                    last_err = f"HTTP {resp.status}"
            except Exception as exc:  # noqa: BLE001 — still starting; retry
                last_err = f"{type(exc).__name__}: {exc}"
            time.sleep(1.0)
        self._terminate_server()
        raise RuntimeError(
            f"audiocpp_server did not become healthy within "
            f"{_HEALTH_TIMEOUT_S:.0f}s (last: {last_err})."
        )

    def _get_json(self, path: str, timeout: float = 5.0) -> dict:
        """GET one loopback JSON endpoint without sending request content."""
        if self._port is None:
            raise RuntimeError("managed audio.cpp server port is missing")
        req = urllib.request.Request(self._base_url() + path, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            obj = json.loads(resp.read().decode("utf-8"))
        if not isinstance(obj, dict):
            raise TypeError("audio.cpp returned an invalid JSON response")
        return obj

    def _verify_server_identity(self) -> None:
        """Prove the loopback listener owns this launch's random model id."""
        if self._proc is None or self._proc.poll() is not None:
            raise RuntimeError("managed audio.cpp server is not running")
        expected = self._server_model_id
        if not expected:
            raise RuntimeError("managed audio.cpp server identity is missing")
        obj = self._get_json("/v1/models")
        data = obj.get("data", [])
        if not isinstance(data, list):
            raise TypeError("managed audio.cpp server identity is invalid")
        model_ids = {
            item.get("id") for item in data
            if isinstance(item, dict)
        }
        if expected not in model_ids or self._proc.poll() is not None:
            raise RuntimeError(
                "loopback listener did not prove managed audio.cpp ownership"
            )

    def _post_json(self, path: str, payload: dict, timeout: float) -> dict:
        """Verify child ownership, then POST JSON to the managed server."""
        if self._port is None:
            raise RuntimeError("managed audio.cpp server port is missing")
        self._verify_server_identity()
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self._base_url() + path,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            # ``req`` targets only ``_base_url()`` (127.0.0.1 + validated
            # integer port), never a caller-provided URL.
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(
                f"audio.cpp {path} failed (HTTP {exc.code}): {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError("audio.cpp request timed out") from exc
            raise

    def _terminate_server(self) -> None:
        proc, self._proc = self._proc, None
        self._loaded_package = None
        self._server_model_id = None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=_TERMINATE_GRACE_S)
        except Exception:  # noqa: BLE001 — kill as last resort, never raise
            try:
                proc.kill()
                proc.wait(timeout=_TERMINATE_KILL_S)
            except Exception as exc:  # noqa: BLE001 — process is already failing
                logger.debug("audio.cpp: final server kill failed: %s", exc)

    # ── generate ────────────────────────────────────────────────────────

    def _request_options(self, kw: dict, ref_audio) -> tuple[str | None, float]:
        """``(instructions, guidance_scale)`` for one Breeze-TTS-2 request."""
        # Voice design: our `description=` (no ref) and voice direction
        # (`instruct=` + ref) both ride the server's `instructions` field —
        # verified spelling against app/server/runtime.cpp.
        instruct = kw.get("instruct") or kw.get("description") or None

        language = kw.get("language")
        # Same resolution as the language check, so "Chinese (Simplified)"
        # or "zh-CN" is recognised as Chinese rather than logged as ignored.
        if isinstance(language, str) and self._normalize_language_code(language) not in {
            None, "en", "zh",
        }:
            logger.info(
                "audio.cpp (Breeze-TTS-2) is en+zh only; ignoring "
                "language=%r.", language,
            )
        return instruct, kw.get("guidance_scale", 1.0)

    def _on_a_working_device(self, speak):
        """Run ``speak``; move on when an automatic device cannot do it at all.

        The server loads the model at the first request, so a graphics driver
        that cannot run it fails there and not at startup. Without this, speech
        would fail every time on a computer whose CPU can do it.
        """
        from engines.audiocpp import bootstrap
        from services.model_manager import report_generate_progress

        set_aside, first_error = [], None
        while True:
            try:
                spoken = speak()
            except (OSError, TypeError, ValueError, RuntimeError, http.client.HTTPException) as exc:
                first_error = first_error or exc
                scope = current_cancellation()
                cancelled = scope is not None and scope.cancelled.is_set()
                family = self._package().family
                device = self._selection.device if self._selection else None
                if (
                    device is None
                    or not _another_device_may_help(exc)
                    or cancelled
                    or not bootstrap.set_device_aside(family, device)
                ):
                    # Nothing else worked either, so the device was not at fault.
                    for family, device in set_aside:
                        bootstrap.restore_device(family, device)
                    if set_aside:
                        self._terminate_server()  # the next request chooses again
                    raise exc if cancelled else first_error
                set_aside.append((family, device))
                logger.warning(
                    "audio.cpp: %s (%s) could not run the model (%s; see server.log), "
                    "trying the next device",
                    device.name or device.backend, device.backend, type(exc).__name__,
                )
                self._terminate_server()
                report_generate_progress()
                continue
            if self._selection is not None:
                bootstrap.mark_device_proven(self._package().family, self._selection.device)
            return spoken

    def generate(self, text: str, **kw) -> torch.Tensor:
        self._check_language(kw.get("language"))
        import torch
        from services.model_manager import (
            GENERATE_PROGRESS_GRACE_S,
            generate_timeout_s,
            report_generate_progress,
            supervised_request_timeout_s,
        )

        if not text or not text.strip():
            raise TTSInputError(
                "audio.cpp: the input contains no speakable text — "
                "send at least one word."
            )
        ref_audio = kw.get("ref_audio")
        ref_text = kw.get("ref_text")
        if ref_text and not ref_audio:
            logger.info(
                "audio.cpp: ref_text supplied without ref_audio; ignoring."
            )
            ref_text = None

        instruct, guidance_scale = self._request_options(kw, ref_audio)
        if kw.get("speed", 1.0) != 1.0:
            logger.info("audio.cpp: speed is not supported; ignoring.")

        def speak() -> tuple[int, object]:
            request_started = time.monotonic()
            self._ensure_loaded()
            selected = self._selection.device if self._selection else None
            package = self._loaded_package or self._package()
            min_vram_gb = _device_min_vram_gb(selected, floor_gb=package.min_vram_gb)
            request_budget = generate_timeout_s(
                text,
                execution_device=selected.target if selected else "cpu",
                min_vram_gb=min_vram_gb,
                hardware_family=selected.hardware_family if selected else None,
                vram_gb=self._selection.verified_vram_gb
                if self._selection else 0.0,
            )
            if not self._server_model_id:
                raise RuntimeError("managed audio.cpp server identity is missing")
            payload = build_speech_payload(
                model_id=self._server_model_id,
                text=text,
                ref_audio=str(ref_audio) if ref_audio else None,
                ref_text=ref_text,
                instructions=instruct,
                guidance_scale=guidance_scale,
                seed=kw.get("seed"),
            )
            # Device discovery and server startup can consume part of the soft
            # budget. This fresh synthesis lease gives the lazy model load and
            # request a bounded window. The inner request always expires early
            # enough to reap the owned server before the outer guard abandons us.
            report_generate_progress()
            soft_remaining = request_budget - (time.monotonic() - request_started)
            timeout = (
                max(soft_remaining, GENERATE_PROGRESS_GRACE_S)
                - _GENERATE_TIMEOUT_MARGIN_S
            )
            if timeout <= 0:
                self._terminate_server()
                raise TimeoutError(
                    "audio.cpp startup exhausted the generation time budget"
                )
            raise_if_cancelled()
            try:
                # A busy server counts as progress; a cancelled job kills it.
                with supervise_child(self._proc):
                    obj = self._post_json(
                        "/v1/audio/speech", payload,
                        timeout=supervised_request_timeout_s(timeout),
                    )
                raise_if_cancelled()  # a killed server can leave a cut-off reply
            except TimeoutError:
                self._terminate_server()
                raise_if_cancelled()
                raise _GenerationTimedOut(
                    "audio.cpp generation timed out; its managed server was reset"
                ) from None
            except (OSError, ValueError, RuntimeError, http.client.HTTPException):
                scope = current_cancellation()
                if scope is not None and scope.cancelled.is_set():
                    self._terminate_server()
                    raise_if_cancelled()  # killed on purpose, not a server failure
                raise
            # Decoded here: only real audio shows that the device works.
            return decode_speech_json(obj)

        with self._lock:
            sr, wav_np = self._on_a_working_device(speak)
        self._sr = sr
        wav = torch.from_numpy(wav_np).float()
        if wav.ndim == 0:
            raise RuntimeError("audio.cpp produced empty audio")
        return wav.unsqueeze(0)

    # ── lifecycle ───────────────────────────────────────────────────────

    def unload(self) -> None:
        """Free the model server-side, then stop it. Idempotent."""
        with self._lock:
            if self._port is not None and self._proc is not None \
                    and self._proc.poll() is None:
                try:
                    self._post_json("/v1/tasks/unload_all_models", {}, timeout=30)
                except Exception as exc:  # noqa: BLE001 — best effort
                    logger.warning("audio.cpp: server unload failed: %s", exc)
            self._port = None
            self._terminate_server()
        super().unload()


#: Engine id of the dots.tts package (#2665).
DOTS_ENGINE_ID = "audiocpp-dots"


class AudioCPPDotsBackend(AudioCPPBackend):
    """dots.tts SOAR through the same managed ``audiocpp_server`` runtime.

    The pinned audio.cpp release runs the ``dots_tts`` family natively on
    Windows, macOS and Linux, so this is dots.tts without the Python stack the
    ``dots-tts`` engine needs (which has no Windows install path). Zero-shot
    voice cloning only: ``instructions`` belong to the separate Edit package,
    so no voice design is offered and none is sent.
    """

    id = DOTS_ENGINE_ID
    display_name = "audio.cpp · dots.tts (native GGUF, multilingual voice cloning; Apache-2.0)"
    supports_voice_design = False
    _package_name = "DOTS"
    #: dots.tts SOAR's vocoder emits 48 kHz (checkpoint ``vocoder.sample_rate``,
    #: as in ``engines.dots_tts``). ``sample_rate`` is read before the first
    #: generate sets ``_sr``, so the default must already be the real rate.
    _DEFAULT_SAMPLE_RATE = 48000
    #: Upstream default for dots.tts SOAR (``model_specs`` guidance_scale).
    _DEFAULT_GUIDANCE_SCALE = 1.2
    # _request_options always returns the upstream default — caller-supplied
    # knobs never reach the server, so explicit values 400 (#3654).
    supports_num_step = False
    supports_guidance_scale = False

    @property
    def supported_languages(self) -> list[str]:
        # Multilingual: the model reads the language from the text.
        return ["multi"]

    def _request_options(self, kw: dict, ref_audio) -> tuple[str | None, float]:
        if kw.get("instruct") or kw.get("description"):
            logger.info("audio.cpp dots.tts: voice design is not supported; ignoring.")
        # The shared guidance control is calibrated for OmniVoice (default
        # 2.0); dots.tts is tuned for its own upstream default instead.
        return None, self._DEFAULT_GUIDANCE_SCALE




#: Engine id of the Fish Audio Drama 3 package (#3129).
DRAMA3_ENGINE_ID = "audiocpp-drama3"


class AudioCPPDrama3Backend(AudioCPPBackend):
    """Fish Audio Drama 3 requires audio.cpp v0.9.3 or newer.

    Delivery is controlled with inline/scoped tags in the text.
    Built with Fish Audio (Fish Audio Community License v1.0).
    """

    id = DRAMA3_ENGINE_ID
    display_name = (
        "audio.cpp · Drama 3 (native GGUF, 35B MoE multilingual; "
        "Fish Audio Community License)"
    )
    supports_voice_design = False
    _DEFAULT_SAMPLE_RATE = 44100
    supports_num_step = False
    supports_guidance_scale = False

    inline_tags = DRAMA3_INLINE_TAGS

    def model_identity(self) -> str:
        package = self._loaded_package or self._package()
        return f"{package.family}/{package.default_package}"

    @classmethod
    def _package(cls):
        from engines.audiocpp.drama3 import current_package

        return current_package()

    @classmethod
    def _runtime(cls, caps=None):
        from engines.audiocpp.drama3 import runtime

        return runtime(caps)

    @classmethod
    def _server_binary(cls):
        from engines.audiocpp import bootstrap

        binary = super()._server_binary()
        legacy = bootstrap.legacy_runtime_version(binary)
        if legacy in bootstrap.PRE_DRAMA3_VERSIONS:
            raise RuntimeError(
                f"{bootstrap.DRAMA3.label} requires audio.cpp {bootstrap.VERSION} "
                f"(found legacy {legacy}) — install {bootstrap.VERSION} in Settings."
            )
        return binary

    @property
    def supported_languages(self) -> list[str]:
        return ["multi"]

    def _request_options(self, kw: dict, ref_audio) -> tuple[str | None, float]:
        if kw.get("instruct") or kw.get("description"):
            logger.info(
                "audio.cpp Drama 3: use inline/scoped tags in text for direction; "
                "ignoring separate instructions/description."
            )
        return None, 1.0


__all__ = [
    "DOTS_ENGINE_ID",
    "DRAMA3_ENGINE_ID",
    "ENGINE_ID",
    "AudioCPPBackend",
    "AudioCPPDotsBackend",
    "AudioCPPDrama3Backend",
    "build_server_config",
    "build_speech_payload",
    "decode_speech_json",
]
