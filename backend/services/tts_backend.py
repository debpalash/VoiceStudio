"""
TTS adapter interface — Phase 3.1 (ROADMAP.md).

A uniform protocol for every TTS engine. Today we ship:

    • OmniVoiceBackend — wraps the current k2-fsa/OmniVoice model. Zero
      behaviour change for existing callers.
    • VoxCPM2Backend   — thin stub that raises with a clear install hint
      until `pip install "voxcpm>=2.0.3"` is present and enabled.

Callers should use `get_active_tts_backend()` to pick the configured engine
instead of importing a specific class. The selection is controlled by the
`OMNIVOICE_TTS_BACKEND` env var (default: `"omnivoice"`).

The protocol deliberately stays narrow: `generate(...)` returns a 1-channel
tensor sampled at `sample_rate`. Streaming is left for a later pass — the
dub generator consumes whole segments today.
"""
from __future__ import annotations

import asyncio
import atexit
import functools
import inspect
import logging
import os
import re
import contextlib
import threading
import uuid
import time
import weakref
from abc import ABC, abstractmethod
from collections import OrderedDict
from contextlib import contextmanager
from typing import Literal, Optional

import torch

from services.instruct_safety import tag_safe_instruct
from services.expression import COSYVOICE_INLINE_TAGS, COSYVOICE_LANGUAGE_CODES, OMNIVOICE_INLINE_TAGS, expression_caps
from services.pronunciation import OMNIVOICE_PHONEME_FORMATS

logger = logging.getLogger("omnivoice.tts")


# ── HF token leak mitigation (Plan 02-04, T-02-12) ─────────────────────────
#
# Token shape is ``hf_`` + 30+ alphanumeric chars per Hugging Face's own
# format. Any error / status string surfaced through the engines API gets
# scrubbed via :func:`_mask_hf_tokens` before serialization so that a
# backend whose ``is_available()`` interpolates ``HF_TOKEN`` into its
# failure message can't accidentally leak it to the frontend. Phase 1's
# ``HFTokenRedactor`` covers logging only — FastAPI response bodies do
# NOT run through the logging filter chain.
_HF_TOKEN_MASK_RE = re.compile(r"hf_[A-Za-z0-9]{30,}")
_HF_TOKEN_MASK = "hf_***REDACTED***"


def _mask_hf_tokens(value):
    """Return ``value`` with any HF-shaped token substring redacted.

    Non-string values pass through unchanged. Used inside
    :func:`list_backends` for the ``reason`` and ``last_error`` fields.
    """
    if not isinstance(value, str):
        return value
    return _HF_TOKEN_MASK_RE.sub(_HF_TOKEN_MASK, value)


def _available_hint(msg) -> Optional[str]:
    """Advisory text carried by an *available* engine's ``is_available()``
    message, or None when the message is a plain readiness echo.

    Convention (established by VoxCPM2's version-floor hint): an engine
    that is available but wants the user to know something returns
    ``(True, "ready — <advice>")``. This extracts ``<advice>`` so
    :func:`list_backends` can surface it — previously the whole message
    was dropped for available rows (``reason`` is None when ok), so
    upgrade hints never reached the UI. Plain "ready" / "ready (…)"
    messages yield None. Output is token-masked like ``reason``.
    """
    if not isinstance(msg, str):
        return None
    head, sep, advice = msg.partition(" — ")
    advice = advice.strip()
    if not sep or not advice or not head.strip().lower().startswith("ready"):
        return None
    return _mask_hf_tokens(advice)


# ── HF Hub closed-client recovery (#880) ────────────────────────────────────
#
# huggingface_hub ≥1.x shares ONE global httpx client across every download.
# If anything closes it mid-lifecycle, every later hub call — e.g. an engine's
# first-use model download inside the generate path — dies with httpx's
# "Cannot send a request, as the client has been closed". The client is
# recoverable: ``close_session()`` drops it and the next hub call builds a
# fresh one, so the correct handling is a single targeted retry, not a
# user-facing failure.


def _is_closed_client_error(e) -> bool:
    """True iff ``e`` (or anything in its __cause__/__context__ chain) is
    httpx's closed-client lifecycle error. Cycle-safe."""
    seen, stack = set(), [e]
    while stack:
        exc = stack.pop()
        if exc is None or id(exc) in seen:
            continue
        seen.add(id(exc))
        low = str(exc).lower()
        if "client has been closed" in low or "cannot send a request" in low:
            return True
        stack.append(exc.__cause__)
        stack.append(exc.__context__)
    return False


def _retry_once_with_fresh_hf_client(loader, what: str):
    """Run ``loader()`` — a model constructor that may download from the HF
    Hub on first use — retrying transient download failures.

    Two failure shapes are retried, with deliberately different budgets:

    * the httpx **closed-client** lifecycle error (#880) — retried exactly
      ONCE, after resetting the hub's shared session. It's a client-state bug,
      not a network condition: if a fresh session hits it again, repeating
      won't help, and #880 chose to surface it rather than loop.
    * any **transient download** failure ``core.failure
      .is_hf_connectivity_error`` recognises — refused/reset connections, DNS,
      timeouts, and (#1224) a truncated body ("peer closed connection without
      sending complete message body"). A multi-GB model that dies at 90% is
      the single most retry-worthy failure in the path, so this gets the full
      bounded budget. The HF cache is resumable (correctly-sized blobs are
      skipped by hash), so each retry continues rather than restarting.

    Anything unrecognised propagates untouched, where the generation error
    classifier labels it.
    """
    from core.failure import is_hf_connectivity_error

    attempts = max(1, _int_env("OMNIVOICE_MODEL_LOAD_RETRIES", 3))
    backoff = max(0.0, _float_env("OMNIVOICE_MODEL_LOAD_BACKOFF_S", 2.0))
    client_reset_used = False
    attempt = 0
    while True:
        try:
            return loader()
        except Exception as e:
            if _is_closed_client_error(e):
                if client_reset_used:
                    raise  # #880: single-shot — a second one is not transient
                client_reset_used = True
                logger.warning(
                    "%s: HF Hub httpx client was closed mid-download (%s); "
                    "retrying once with a fresh client.", what, e,
                )
                try:
                    from huggingface_hub.utils import close_session
                    close_session()
                except Exception:  # pragma: no cover — hub too old / renamed
                    logger.warning(
                        "%s: couldn't reset the HF Hub client; retrying anyway.",
                        what,
                    )
                # Deliberately does NOT consume a download attempt: the two
                # budgets are independent, and letting the session reset eat
                # one left a resumable multi-GB download a retry short of its
                # configured budget (#1224 review).
                continue  # immediate — nothing to back off from
            attempt += 1
            if not is_hf_connectivity_error(str(e)) or attempt >= attempts:
                raise
            logger.warning(
                "%s: model download failed (%s); retrying (attempt %d/%d). "
                "Already-downloaded files are reused.",
                what, e, attempt, attempts,
            )
            if backoff:
                import time as _time
                _time.sleep(backoff * attempt)


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _float_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    # inf/nan parse fine and then poison the caller: `sleep(inf)` raises
    # OverflowError, turning a retryable download failure into an unrelated
    # crash that hides the original error (#1224 review).
    if value != value or value in (float("inf"), float("-inf")):
        return default
    return value


# ── Protocol ────────────────────────────────────────────────────────────────


class TTSInputError(ValueError):
    """The caller input cannot be synthesized by the selected engine
    (empty text, nothing speakable after cleanup, or missing reference audio). Subclasses ValueError so the
    native /generate route's existing ValueError→400 mapping applies;
    /v1/audio/speech maps it to 400 explicitly (#1173 class — these used to
    surface as opaque 500s like "need at least one array to concatenate")."""

    diagnostic_expected = True


class TTSReferenceFault(TTSInputError):
    """Reading the reference failed in a way the user's input does not explain."""

    diagnostic_expected = False


def reference_error(message: str, cause: BaseException) -> TTSInputError:
    """A missing or invalid reference is expected; any other I/O error is a fault."""
    absent = (FileNotFoundError, IsADirectoryError, NotADirectoryError)
    fault = isinstance(cause, OSError) and not isinstance(cause, absent)
    return (TTSReferenceFault if fault else TTSInputError)(message)


def _speech_rate(value) -> float:
    import math

    if value is None:
        return 1.0
    try:
        rate = float(value)
    except (TypeError, ValueError):
        raise TTSInputError(f"speed must be a number, got {value!r}.") from None
    if not math.isfinite(rate) or rate <= 0:
        raise TTSInputError(f"speed must be a positive number, got {value!r}.")
    return rate


def _apply_speed(audio: "torch.Tensor", sample_rate: int, rate: float) -> "torch.Tensor":
    """Stretch a (1, n) take by ``rate`` (>1 faster) with ffmpeg ``atempo``."""
    if rate == 1.0:
        return audio

    import subprocess

    import numpy as np
    import torch

    from services.ffmpeg_utils import _atempo_chain, find_ffmpeg, local_inputs_only

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("Speech speed control needs ffmpeg, which could not be found.")
    pcm = audio.detach().cpu().to(torch.float32).numpy().reshape(-1).astype(np.float32, copy=False)
    from services.inference_cancellation import current_cancellation

    cmd = local_inputs_only(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "f32le", "-ar", str(sample_rate),
         "-ac", "1", "-i", "pipe:0", "-af", _atempo_chain(rate), "-f", "f32le", "-ar", str(sample_rate),
         "-ac", "1", "pipe:1"],
        tool="ffmpeg",
    )
    scope = current_cancellation()
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        # Windows can block on a pipe write inside communicate. Keep cancellation
        # independent of the I/O thread and let the Popen context reap the child.
        finished = threading.Event()

        def watch_cancel():
            while not finished.wait(0.05):
                if scope.cancelled.is_set():
                    proc.kill()
                    return

        watcher = threading.Thread(target=watch_cancel) if scope is not None else None
        try:
            if watcher:
                watcher.start()
            stdout, stderr = proc.communicate(input=pcm.tobytes(), timeout=120)
        except BaseException:
            proc.kill()
            raise
        finally:
            finished.set()
            if watcher and watcher.ident is not None:
                watcher.join()
    if scope is not None and scope.cancelled.is_set():
        raise RuntimeError("Caramel-2 inference cancelled")
    if proc.returncode != 0 or not stdout:
        raise RuntimeError("Speech speed adjustment failed: " + stderr.decode(errors="replace")[:200])
    return torch.from_numpy(np.frombuffer(stdout, dtype=np.float32).copy()).reshape(1, -1)


def declared_language_code(code: Optional[str], declared) -> Optional[str]:
    """The declared code an engine speaks a normalized request ``code`` as.

    An exact match wins, so an engine that lists a variety keeps it; a
    variety of a declared macrolanguage ("arz" on an engine declaring "ar")
    is spoken as the macrolanguage (#3816). ``None`` means unsupported. The
    synthesis check and the picker inventory both use this, so the languages
    an engine advertises are exactly the ones it accepts.
    """
    if code is None:
        return None
    if code in declared:
        return code
    from core.language_variants import macrolanguage_of

    macro = macrolanguage_of(code)
    return macro if macro is not None and macro in declared else None


def _lease_render(method):
    """Keep engines resident for every render caller, including dub and batch.

    Also the one place a regional variant name ("Portuguese (Portugal)",
    #3143) becomes the base language engines know: the bundled vocabulary and
    every adapter have a single Portuguese, so passing the variant through
    would fail their lookups. The dialect itself is applied before synthesis
    (text normalization) and reported to the UI by ``language_dialects``.
    """
    @functools.wraps(method)
    def render(instance, *args, **kwargs):
        if "language" in kwargs:
            from core.language_variants import base_language
            kwargs["language"] = base_language(kwargs["language"])
        with engine_in_use(instance):
            return method(instance, *args, **kwargs)
    return render


class TTSBackend(ABC):
    """Every TTS engine exposes the same surface, regardless of vendor."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # Enforce lifetime at the engine boundary so every caller is covered.
        # ``selftest_generate`` (OmniVoice GGUF's bounded diagnostic) is a
        # render too: an unload or idle sweep must not run under it.
        for name in (
            "generate", "generate_batch", "_ensure_loaded", "convert_voice", "selftest_generate",
        ):
            method = cls.__dict__.get(name)
            if method is not None:
                setattr(cls, name, _lease_render(method))

    #: Unique id for config + UI (e.g. "omnivoice", "voxcpm2").
    id: str = "base"

    #: Human-readable name for the UI.
    display_name: str = "Base TTS"

    #: Output sample rate. May differ per engine (OmniVoice = 24k, VoxCPM2 = 48k).
    @property
    @abstractmethod
    def sample_rate(self) -> int: ...

    #: Languages the engine supports (ISO codes or "multi").
    @property
    @abstractmethod
    def supported_languages(self) -> list[str]: ...

    #: Whether this engine can actually run in the current environment.
    #: Callers use this to fail fast with a clear message instead of loading
    #: a backend that will blow up on first call.
    @classmethod
    @abstractmethod
    def is_available(cls) -> tuple[bool, str]:
        """Return (ok, message). message explains why not, if not."""

    #: Whether this engine supports voice design from a text description
    #: (e.g. "young female, warm tone, British accent") without reference audio.
    #: ``False`` engines need a reference clip for the timbre, so Voice Design
    #: is refused up front (UI and ``/generate``) instead of failing inside the
    #: engine. ``None`` = not declared: design stays allowed and the engine
    #: decides. Read through :func:`voice_design_support`.
    supports_voice_design: Optional[bool] = None

    #: Whether this engine understands the graded-emotion generate kwargs
    #: (``emo_vector`` / ``emo_text`` + ``use_emo_text`` / ``emo_alpha``).
    #: Surfaced via ``list_backends()`` so UI surfaces (the Audiobook expressive
    #: panel, #1208) can show emotion controls ONLY for engines that apply them
    #: — no dead controls. Default False; IndexTTS2 overrides to True. Engines
    #: that don't set it still ignore the kwargs (every generate() takes **kw),
    #: so this is a discoverability hint, not an enforcement gate.
    supports_emotion: bool = False

    #: How this engine reads the ``instruct`` text of a request. ``"tags"`` is
    #: a closed list of voice-design attributes (the OmniVoice family) and
    #: anything else must be filtered out; ``"freeform"`` means the text is
    #: used as written or ignored. Reported by ``list_backends()`` so clients
    #: know whether to sanitise before sending.
    instruct_vocabulary: Literal["tags", "freeform"] = "freeform"

    #: Inline reaction tags (``[laughter]``, ``[breath]``) this engine's own
    #: tokenizer renders where they are typed (#3422). The text reaches every
    #: engine verbatim, so an engine that doesn't list a tag speaks it as
    #: words; Insert menus offer only these. Declare only verified tags.
    inline_tags: tuple[str, ...] = ()

    #: Phoneme notations (e.g. ``("cmu",)``) that pronunciation lowering can
    #: emit as inline markup for this engine. Empty tuple = respellings only.
    phoneme_formats: tuple[str, ...] = ()

    #: Whether ``instruct`` steers the *delivery* of a cloned voice ("sound
    #: scared") rather than only designing a new one (#3422). True for
    #: CosyVoice's instruct2 and VoxCPM2's controllable cloning.
    instruct_directs_delivery: bool = False

    #: Whether the engine accepts a non-default ``speed``, which the
    #: ``[slow]``/``[fast]``/``[emphasis]`` markup passes per span. False for
    #: an engine that refuses those spans (Qwen3-TTS on CUDA). Reported in
    #: ``/v1/audio/capabilities`` so a client can warn before sending (#4693).
    honours_speed: bool = True

    def ensure_ready(self) -> None:
        """Load model weights now (blocking), so callers can separate the
        LOAD budget from the GENERATE budget (#1033/#1037 class).

        Every adapter lazily loads inside ``generate()`` via a private
        ``_ensure_loaded()`` — which meant a cold first call spent its whole
        ``OMNIVOICE_GENERATE_TIMEOUT_S`` window (default 300s) downloading /
        loading weights and got killed with a misleading "too heavy for the
        available compute" error (measured in the wild on a fresh install:
        multi-GB checkpoint download, 0% GPU util, #1014). Routes call this
        first under the model-load budget (``OMNIVOICE_MODEL_LOAD_TIMEOUT``,
        default 1200s), then start the generate clock on an already-warm
        engine. Default implementation dispatches to the adapter's own
        ``_ensure_loaded`` when present; engines without lazy state no-op.
        Must be called on the GPU pool (it's blocking), same as generate.
        """
        loader = getattr(self, "_ensure_loaded", None)
        if callable(loader):
            loader()

    # ── Language enforcement (#2104) ──────────────────────────────────────
    #
    # An engine that declares a finite language set used to receive any
    # caller-supplied language and synthesize anyway — a 30-second Polish
    # sample on an English-only engine came back as 55 s of English phonemes
    # over Polish text, with no error. The picker offers every language the
    # app supports, so the failure mode was "user picks Polish on KittentTTS,
    # gets a wrong-accent wav, has no way to know the engine can't do it".
    #
    # ``supported_languages`` is the engine's own contract. The base class
    # enforces it in one place, so engines only have to declare their set
    # honestly — no per-adapter check, no risk of drift. Engines that
    # genuinely cover every language declare ``["multi"]`` and the helper
    # is a no-op for them; engines with a strict set get the same model
    # mlx-audio / PocketTTS already use ("doesn't support language X;
    # supported: ..."), enforced centrally.

    #: Class-level allowlist of display names that name the language to the
    #: user. Keeps the user-facing error free of a brittle per-engine table
    #: and matches what the Settings picker surfaces. Set on each subclass
    #: (e.g. ``{"en": "English"}``); an empty dict means the engine falls back
    #: to the raw ISO / display token as the language picker renders it.
    language_display_names: dict[str, str] = {}
    # A finite, adapter-wide vector for discovery without creating the adapter.
    # None deliberately leaves dynamic/model-specific coverage unspecified.
    catalogue_language_codes: tuple[str, ...] | None = None

    @classmethod
    def configured_identity(cls) -> Optional[str]:
        """What a fresh instance would load now, for engines whose model is a
        construction-time preference. ``None`` means construction is not
        preference-dependent and a cached instance never goes stale."""
        return None

    def built_identity(self) -> Optional[str]:
        """The preference-dependent identity this instance was constructed with."""
        return None

    def _normalize_language_code(self, language: object) -> Optional[str]:
        """Resolve picker names and region tags without treating unknown names as Auto."""
        if language is None:
            return None
        if not isinstance(language, str):
            raise ValueError("Language must be a string or None")
        value = language.strip().lower()
        if not value or value == "auto":
            return None
        from omnivoice.utils.lang_map import APP_LANGUAGE_IDS, APP_LANGUAGE_NAMES, LANG_NAME_TO_ID

        from core.language_variants import VARIANT_CODES

        # Reuse the same complete, bundled mapping as the language picker,
        # plus the app's own picker names and tags that the vocabulary spells
        # differently ("Chinese (Simplified)" / "cmn-Hans" -> "zh", #3685).
        # Only their ISO 639-1 ids apply here: OmniVoice's three-letter
        # varieties ("arb", "npi") are not what other engines declare.
        aliases = {
            **{name: code for name, code in {**APP_LANGUAGE_NAMES, **APP_LANGUAGE_IDS}.items()
               if len(code) == 2},
            "mandarin": "zh", "arabic": "ar", "tagalog": "tl", **VARIANT_CODES,
        }
        if value in aliases:
            return aliases[value]
        if value in LANG_NAME_TO_ID:
            return LANG_NAME_TO_ID[value]
        head = value.replace("_", "-").split("-", 1)[0]
        if head.isascii() and head.isalpha() and len(head) in (2, 3):
            return head
        # A supplied but unrecognized language remains explicit, so a finite
        # engine rejects it instead of silently using its default language.
        return value

    def _check_language(self, language: object) -> Optional[str]:
        """Reject caller-supplied languages outside this engine's declared
        ``supported_languages`` set (#2104).

        Skipped when:
          - ``language`` is None, empty, or "auto" — the user has no
            preference and the engine picks its own default.
          - ``supported_languages`` is ``["multi"]`` — the engine
            documents itself as open-ended and routes any extra check
            through its own per-engine logic (mlx-audio's per-model table,
            PocketTTS' own strict set, OmniVoice's 600-language zero-shot).

        Raises ``ValueError`` with the engine display name, the requested
        language, and the supported set so the rewrite in
        ``_language_rejection_or`` (api/routers/generation.py:1055) turns
        it into the standard "Engine X can't speak 'Y' …" message.

        3-letter ISO 639 codes (``cmn``, ``zho``, …) are intentionally
        NOT mapped to their 2-letter equivalent here: the convention
        varies per engine (``cmn`` is Mandarin to one, undefined to
        another) and a wrong fold silently mis-routes. Engines that
        advertise a 3-letter set must override ``_check_language`` (or
        accept the 3-letter token as-is and validate themselves); the
        base class only enforces exact 2-letter matches against the
        declared set, which covers the common case. The one fold is a
        named variety of a declared macrolanguage ("Standard Arabic" /
        ``arb`` on an engine declaring ``ar``, #3816), which returns the
        declared code so the engine never sees a variety it does not list.
        """
        supported = self.supported_languages
        # open-ended: the engine handles its own checks.
        if not supported or supported == ["multi"]:
            return
        code = self._normalize_language_code(language)
        if code is None:
            return  # no preference → caller leaves it to the engine
        # Region tags resolve to their base language; three-letter codes
        # remain exact rather than guessing from their first two letters.
        declared = declared_language_code(code, supported)
        if declared is not None:
            return declared
        # Build the user-facing list. ``multi`` is not in here because
        # ``supported`` already short-circuited above; entries are rendered
        # in declared order so the message matches ``list_backends()``.
        # Look up ``display_name`` on the instance, not the class — the
        # base class declares it as a class attribute (str), but subclasses
        # override with a ``@property`` that returns the instance value.
        # ``getattr(type(self), "display_name", ...)`` returns the property
        # descriptor object itself, not the string.
        engine_name = (
            getattr(self, "display_name", None)
            or getattr(type(self), "id", type(self).__name__)
        )
        if not isinstance(engine_name, str):
            # Property with no instance state — fall back to the class attr.
            engine_name = getattr(type(self), "id", type(self).__name__)
        quoted = ", ".join(f"'{c}'" for c in supported)
        raise ValueError(
            f"The {engine_name} engine doesn't support language={language!r}. "
            f"Supported: {quoted}. Pick one of those, leave language as 'Auto', "
            f"or switch engine in Model Catalogue."
        )

    def _supported_languages_display(self) -> list[str]:
        """``supported_languages`` rendered for the UI: ISO codes annotated
        with their display name when the engine declared one, else bare.

        Used by ``list_backends()`` and any picker that wants to show
        humans-readable labels instead of raw ISO tokens.
        """
        out: list[str] = []
        for code in self.supported_languages:
            label = self.language_display_names.get(code)
            out.append(f"{code} ({label})" if label else code)
        return out

    #: Regional dialects whose accent this engine renders by itself (BCP-47,
    #: e.g. ``("pt-BR",)``), #3143. Empty — the default and every bundled
    #: engine today — means the engine has one model per language, so a
    #: regional pick changes spelling and number words but the accent follows
    #: the reference voice. Read through :func:`rendered_dialects`.
    rendered_dialects: tuple[str, ...] = ()

    #: True bypasses ``apply_mastering()``: its high-pass filter and compressor
    #: target the default engine's 24 kHz cloned audio. Finished high-rate
    #: engines such as VoxCPM2 opt out to avoid damaging their studio output;
    #: loudness normalisation is still applied independently.
    applies_own_mastering: bool = False

    #: Whether this engine can clone an arbitrary voice from reference audio
    #: (`ref_audio=`), as opposed to only offering a fixed set of preset
    #: voices. Default True — most engines clone. Dub/batch gate on this
    #: (issue #312 class) before committing to a job that needs it, instead
    #: of silently falling back to OmniVoice or mis-cloning per segment.
    supports_cloning: bool = True

    #: Whether :meth:`convert_voice` works: speech-to-speech conversion that
    #: keeps the source recording's timing, rhythm and intonation and changes
    #: only the timbre (#3421). Convert's "Keep my delivery" mode routes to an
    #: engine that declares it instead of transcribing and re-speaking.
    supports_voice_conversion: bool = False

    def convert_voice(self, source_audio: str, *, ref_audio: str, seed: Optional[int] = None) -> torch.Tensor:
        """Re-voice the speech in ``source_audio`` with ``ref_audio``'s timbre.

        Both are local WAV paths. Returns a ``(1, n_samples)`` tensor at
        :attr:`sample_rate` that follows the source's timing. Engines that
        declare :attr:`supports_voice_conversion` override this.
        """
        raise NotImplementedError(f"{self.id} does not support voice conversion")

    #: Longest stretch of a reference clip this engine actually conditions on,
    #: in seconds, and how it chooses that stretch from a longer clip:
    #: ``"best_window"`` (picks the passage with the most speech), ``"head"``
    #: (keeps the start), ``"full"`` (uses everything). ``None`` = not verified
    #: in-repo; the UI then makes no engine-specific claim (#2281). Surfaced via
    #: ``list_backends()`` so Voice Clone can say what a long clip turns into.
    max_ref_seconds: Optional[float] = None
    ref_strategy: Optional[str] = None

    #: Curated model-picker keys that accept reference audio for adapters whose
    #: cloning capability depends on the selected model.
    cloning_model_keys: tuple[str, ...] = ()

    @classmethod
    def cloning_model_labels(cls) -> tuple[str, ...]:
        """Expose the declared keys using their default picker text."""
        return tuple(cls.cloning_model_keys)

    #: Whether this engine honors the diffusion quality knobs
    #: (``num_step``, ``guidance_scale``). Engines whose runtime has no such
    #: options set these False, and /v1/audio/speech rejects explicit values
    #: with a 400 instead of silently returning default-quality audio
    #: (#3654). Default True — False is set only where reading the generate
    #: chain proves the knob is dropped.
    supports_num_step: bool = True
    supports_guidance_scale: bool = True

    #: Inclusive (min, max) bound for ``num_step`` when
    #: :attr:`supports_num_step` holds. ``None`` = unbounded. Engines that
    #: silently clamp (supertonic3 → [5, 12], VoxCPM2 → [1, 64]) declare it
    #: so /v1/audio/speech rejects out-of-range explicit values instead of
    #: returning audio built from a different step count (#3654).
    num_step_range: tuple[int, int] | None = None

    #: GPU/accelerator targets the engine can run on. Surfaced via the
    #: Engine Compatibility Matrix (Plan 02-04 / ENGINE-06) so users can
    #: tell at a glance which engines will use their hardware. Defaults to
    #: CPU-only — subclasses override with the union of devices their
    #: implementation supports (cuda / mps / rocm / cpu). This is metadata,
    #: not enforced — actual device selection lives in the engine's loader.
    gpu_compat: tuple[str, ...] = ("cpu",)
    # Opt in only when the actual loader consumes the parent GPU self-test.
    # Native libraries, upstream auto-device loaders and remote servers do not.
    gpu_self_test_policy = "independent"

    #: Approximate VRAM (GB) the engine needs to render comfortably on a
    #: dedicated GPU. Metadata, like ``gpu_compat`` — never enforced, because a
    #: hard refuse would block hosts that would actually cope (drivers page to
    #: system RAM, and a short input can fit where a long one won't).
    #:
    #: What it IS for: telling the user BEFORE they wait (#1226/#1222). Two
    #: users on 4 GB cards (GTX 1650 Ti, Quadro P2000) ran the `omnivoice`
    #: engine, waited out the full compute budget, and were told the job "was
    #: too heavy for the available compute" — after the fact, with no hint
    #: that their card was under-provisioned for the engine they'd picked.
    #: Routing showed a clean green "accelerated" the whole time, because
    #: family membership was the only thing anything checked.
    #:
    #: 0 means "no meaningful floor" (CPU-class engines) and never warns.
    min_vram_gb: float = 0.0

    @classmethod
    def runtime_compute_profile(cls, caps) -> dict:
        """Resolved compute metadata for this engine on the current host.

        Most engines have one implementation whose static declarations are
        sufficient. Native adapters may override this single hook when the
        installed executable determines both the available runtimes and the
        device actually selected.
        """
        from services.engine_routing import parent_self_test_policy, resolve_routing, uses_parent_torch

        gpu_compat = tuple(getattr(cls, "gpu_compat", ("cpu",)))
        min_vram_gb = float(getattr(cls, "min_vram_gb", 0.0) or 0.0)
        return {
            "gpu_compat": gpu_compat,
            "min_vram_gb": min_vram_gb,
            **resolve_routing(
                gpu_compat, caps, min_vram_gb,
                parent_torch=uses_parent_torch(cls),
                parent_process=not getattr(cls, "_is_subprocess_isolated", False),
                self_test_policy=parent_self_test_policy(cls),
            ),
            "runtime_backend": None,
            "runtime_device_index": None,
            "runtime_device_name": None,
            "runtime_hardware_family": None,
            "runtime_vram_gb": None,
            "runtime_device_verified": None,
        }

    #: True when generation allocates in ANOTHER process — a dedicated-venv
    #: sidecar (SubprocessBackend) or a spawned binary (omnivoice-gguf).
    #: Parent-process accelerator counters cannot see those allocations, so
    #: profilers/diagnostics must not attribute the parent's VRAM numbers to
    #: the engine. Duck-typed (attribute, not issubclass) for the same
    #: module-purge reason as `_is_subprocess_isolated`.
    runs_out_of_process: bool = False

    def model_identity(self) -> Optional[str]:
        """Which concrete model this backend would run, for adapter engines
        that host several very different models behind one backend id
        (mlx-audio, sherpa-onnx, cosyvoice). None means the engine id
        already names the model. Profilers and diagnostics use this to
        label results — without it, Kokoro-under-mlx and Dia-under-mlx
        rows are indistinguishable."""
        return None

    @abstractmethod
    def generate(
        self,
        text: str,
        *,
        ref_audio: Optional[str] = None,
        ref_text: Optional[str] = None,
        instruct: Optional[str] = None,
        language: Optional[str] = None,
        duration: Optional[float] = None,
        description: Optional[str] = None,
        num_step: int = 16,
        guidance_scale: float = 2.0,
        speed: float = 1.0,
        **extras,
    ) -> torch.Tensor:
        """Synthesize `text`. Returns a tensor of shape (1, n_samples).

        When `description` is provided and `ref_audio` is None, engines that
        support voice design will create a synthetic voice matching the
        description (e.g. "young female, warm, slight British accent").
        Engines that don't support this will ignore the parameter.
        """

    @_lease_render
    def generate_batch(
        self,
        texts: list[str],
        *,
        ref_audio=None,
        ref_text=None,
        instruct=None,
        language=None,
        duration=None,
        speed=1.0,
        **extras,
    ) -> list[torch.Tensor]:
        """Synthesize several utterances, preserving the single-item contract.

        Engines with a native batch forward pass override this method.  The
        default keeps every existing adapter correct while giving callers one
        stable seam and per-item keyword handling.
        """
        if not texts:
            return []

        def _item(value, index):
            return value[index] if isinstance(value, list) else value

        # Validate the whole request before producing any partial output.
        for index in range(len(texts)):
            self._check_language(_item(language, index))

        return [
            self.generate(
                text,
                ref_audio=_item(ref_audio, index),
                ref_text=_item(ref_text, index),
                instruct=_item(instruct, index),
                language=_item(language, index),
                duration=_item(duration, index),
                speed=_item(speed, index),
                **extras,
            )
            for index, text in enumerate(texts)
        ]

    # ── Lifecycle (Phase 2 will enforce per-engine overrides) ──────────────
    #
    # Today every backend lazily loads its weights on first `generate()` and
    # keeps them in VRAM for the lifetime of the process. Switching engines
    # in Settings therefore leaks the old engine's allocations until the
    # next process restart — measurable on multi-engine sessions on 8 GB
    # MPS Macs.
    #
    # `unload()` is the contract that lets the registry release an engine
    # before instantiating the next one. It is a default no-op on the ABC
    # so this commit does not break any of the 9 existing subclasses; Phase
    # 2 (engine isolation) overrides it per-engine and adds a CI gate that
    # fails when a subclass doesn't implement it.
    #
    # Contract for overriders:
    #   • Idempotent: calling unload() twice must not raise.
    #   • Synchronous: returns after VRAM is freed (or after best-effort
    #     `torch.cuda.empty_cache()` / `torch.mps.empty_cache()`).
    #   • Safe to call before the first generate(): a backend that never
    #     loaded has nothing to release.
    # Attribute(s) that hold this backend's heavy model, cleared by the default
    # unload(). Every in-process engine loads its weights lazily into one of
    # these in `_ensure_loaded()`; the next generate() re-runs that loader. An
    # engine that holds its model elsewhere (or nowhere — e.g. an external HTTP
    # server) overrides `unload()` or leaves these unset. OmniVoice overrides
    # entirely (it drives the shared model_manager singleton).
    _MODEL_ATTRS: tuple[str, ...] = ("_model", "_tts")

    def execution_evidence_loaded(self) -> bool:
        """Whether this instance has live model state worth reporting."""
        if self.runs_out_of_process:
            proc = getattr(self, "_proc", None)
            return proc is not None and proc.poll() is None
        return any(getattr(self, attr, None) is not None for attr in self._MODEL_ATTRS)

    def unload(self) -> None:
        """Release the heavy model this backend holds, and free device caches.

        Called by the registry on engine switch, by the single-active-engine
        eviction (services.engine_memory), and on app shutdown. Clears each of
        ``_MODEL_ATTRS`` that is set on this instance, then empties the device
        cache — so switching engines actually hands the memory back instead of
        leaving the old model resident until GC (the 16 GB-Mac OOM class). The
        next generate() lazily reloads. Idempotent and safe before first load:
        a backend that never loaded has every attr already None/absent.
        """
        freed = False
        for attr in self._MODEL_ATTRS:
            if getattr(self, attr, None) is not None:
                setattr(self, attr, None)
                freed = True
        if freed:
            try:
                from services.model_manager import free_vram

                free_vram()
            except Exception:  # noqa: BLE001 — unload must never raise (idempotent contract)
                pass
        return None


# ── OmniVoice adapter (the current default) ─────────────────────────────────


# ── Voice-clone prompt cache (#427) ──────────────────────────────────────────
# Every cloned generation re-encodes the reference audio from scratch — a fixed
# per-request latency that compounds on batch/long-form workloads reusing one
# voice. The OmniVoice model exposes create_voice_clone_prompt(ref) →
# VoiceClonePrompt + generate(voice_clone_prompt=) to do that encoding ONCE.
# We cache the prompt (bounded LRU, keyed by ref path + mtime + ref_text) so
# repeated generations with the same voice skip the encode. Bounded because a
# VoiceClonePrompt holds tensors (VRAM). Thread-safe (generation runs in a GPU
# thread pool). Best-effort: any miss/error falls back to the inline ref path,
# so output is never affected — this is a pure latency optimization.
_PROMPT_CACHE_MAX = 8
_prompt_cache: "OrderedDict[tuple, object]" = OrderedDict()
_prompt_cache_lock = threading.Lock()
# Recognizer chain a transcript-free prompt was built under, by its cache key.
# The key itself has no recognizer in it, so without this a recognizer the user
# installs or selects later would never get to transcribe a reference that an
# earlier chain could not. Guarded by _prompt_cache_lock.
_unresolved_prompt_recognizers: dict = {}

# Disk layer under the in-memory LRU (upstream k2-fsa VoiceClonePrompt.save/
# load format). The in-memory cache dies with the process, so the first
# generation of every session re-encodes each voice (~0.4 s + an ASR pass when
# ref_text is missing). Encoded prompts are tiny (a (8, T) int token tensor +
# transcript), so we persist them and reload across restarts. Keyed by the
# same tuple as the memory cache — the ref file's mtime is inside the key, so
# an edited reference never matches a stale file; stale files age out via the
# mtime prune. Best-effort like the memory cache: any failure means "no disk
# hit / no disk write", never a failed generation. OMNIVOICE_PROMPT_DISK_CACHE=0
# disables the layer entirely.
_PROMPT_DISK_CACHE_MAX = 32


def _prompt_disk_dir():
    """Return the prompt-cache directory (created on first use), or None when
    the layer is disabled or the directory can't be created."""
    if os.environ.get("OMNIVOICE_PROMPT_DISK_CACHE", "1") == "0":
        return None
    try:
        from core.config import DATA_DIR

        path = os.path.join(str(DATA_DIR), "prompt_cache")
        os.makedirs(path, exist_ok=True)
        return path
    except Exception as e:  # noqa: BLE001 — cache layer must never break synthesis
        logger.debug("prompt disk cache unavailable: %s", e)
        return None


def _prompt_disk_path(cache_dir: str, key: tuple) -> str:
    import hashlib

    digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:32]
    return os.path.join(cache_dir, f"{digest}.pt")


def _prompt_disk_load(key: tuple):
    """Load a persisted prompt for ``key``, or None. Never raises."""
    cache_dir = _prompt_disk_dir()
    if cache_dir is None:
        return None
    path = _prompt_disk_path(cache_dir, key)
    if not os.path.exists(path):
        return None
    try:
        from omnivoice.models.omnivoice import VoiceClonePrompt

        prompt = VoiceClonePrompt.load(path)
        # Freshen so the LRU prune (by mtime) keeps actively used voices.
        os.utime(path, None)
        return prompt
    except Exception as e:  # noqa: BLE001
        logger.warning("failed to load cached voice prompt %s: %s", path, e)
        try:
            os.remove(path)  # corrupt/incompatible file — don't retry it forever
        except OSError:
            pass
        return None


def _prompt_cache_evict(key: tuple) -> None:
    """Discard one prompt from both cache layers. Never raises.

    Transcript-free prompts use a different identity from fully conditioned
    prompts. Once ASR resolves the transcript, the former must not remain as a
    viable stale fallback for the same reference clip.
    """
    with _prompt_cache_lock:
        _prompt_cache.pop(key, None)
        _unresolved_prompt_recognizers.pop(key, None)
    cache_dir = _prompt_disk_dir()
    if cache_dir is None:
        return
    try:
        os.remove(_prompt_disk_path(cache_dir, key))
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.debug("could not evict stale voice prompt: %s", exc)


def _prompt_disk_save(key: tuple, prompt) -> None:
    """Persist ``prompt`` under ``key`` and prune old entries. Never raises."""
    cache_dir = _prompt_disk_dir()
    if cache_dir is None:
        return
    path = _prompt_disk_path(cache_dir, key)
    try:
        # Unique per write: two GPU-pool threads missing the same key must not
        # interleave writes into one tmp file (os.replace stays atomic).
        import uuid

        tmp = f"{path}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
        prompt.save(tmp)
        os.replace(tmp, path)
    except Exception as e:  # noqa: BLE001
        logger.warning("failed to persist voice prompt to %s: %s", path, e)
        return
    try:
        entries = [
            os.path.join(cache_dir, f)
            for f in os.listdir(cache_dir)
            if f.endswith(".pt")
        ]
        entries.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for old in entries[_PROMPT_DISK_CACHE_MAX:]:
            os.remove(old)
    except OSError as e:
        logger.debug("prompt disk cache prune skipped: %s", e)


def _clone_prompt_key(ref_audio: str, ref_text, preprocess_prompt: bool = True, *, passage=None):
    try:
        mtime = os.path.getmtime(ref_audio)
    except OSError:
        mtime = 0.0
    # The selected passage changes conditioning even if two windows have the
    # same transcript. Keep short-reference keys unchanged.
    key = (os.path.abspath(ref_audio), mtime, ref_text or "", bool(preprocess_prompt))
    return key if passage is None else (*key, passage)


def reference_duration_s(path) -> Optional[float]:
    """Duration of a reference clip on disk in seconds, or ``None`` if unknown.

    Same decoders the OmniVoice loader uses (libsndfile, then pydub/ffmpeg),
    so every format a reference can be saved in resolves. Memoized per file
    version: callers probe once per generate call, and the ffmpeg fallback
    decodes the whole clip.
    """
    if not isinstance(path, str) or not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return _reference_duration_cached(os.path.abspath(path), st.st_mtime_ns, st.st_size)


@functools.lru_cache(maxsize=64)
def _reference_duration_cached(path: str, _mtime_ns: int, _size: int) -> Optional[float]:
    try:
        import soundfile as sf

        return float(sf.info(path).duration)
    except Exception:  # noqa: BLE001 — fall through to ffmpeg
        pass
    try:
        from core.url_safety import is_manifest_file
        from pydub import AudioSegment

        # pydub's ffmpeg call cannot take input options, so a playlist named
        # like audio is refused here rather than given to ffmpeg to follow.
        if is_manifest_file(path):
            return None
        return float(AudioSegment.from_file(path).duration_seconds)
    except Exception:  # noqa: BLE001 — unknown length: callers keep old behavior
        return None


def required_reference_transcript(ref_audio, ref_text):
    """``ref_text``, or the reference clip's transcript when it has none.

    For engines that cannot clone without a transcript (MLX-Audio CSM,
    CosyVoice GGUF). /generate and /convert transcribe a transcript-less clip
    before calling the engine, but streaming, audiobook and dub pass a profile's
    stored transcript straight through, and that is missing for a voice saved
    without one or whose cut legacy take transcript is ignored (#3062).
    Transcribing here covers every route with the same recognizer
    (``transcribe_reference``, cached by audio content). Best-effort: ``None``
    when recognition fails, and the engine reports its own error.
    """
    if ref_text and str(ref_text).strip():
        return ref_text
    if not isinstance(ref_audio, str) or not ref_audio:
        return None
    from services.inference_cancellation import InferenceCancelled

    try:
        from services.asr_backend import transcribe_reference

        return transcribe_reference(ref_audio) or None
    except InferenceCancelled:
        raise  # a stopped job must not go on to the engine
    except Exception as exc:  # noqa: BLE001 - the engine names the missing transcript
        logger.warning("reference transcript for a cloning engine failed: %s", exc)
        return None


def omnivoice_ref_text(ref_audio, ref_text):
    """The transcript OmniVoice can actually align with ``ref_audio`` (#2281).

    OmniVoice rejects a transcript paired with a clip longer than
    ``CLONE_REF_TEXT_MAX_SECONDS``. Transcripts reaching the engine layer are
    overwhelmingly machine-made: the profile save and Voice Clone both
    transcribe the whole clip automatically, and a stored profile keeps that
    transcript forever. Passing one on made every saved voice longer than 20 s
    permanently unusable on the default engine. Dropping it lets the installed
    recognizer rank 15 s windows; the model's own Whisper snapshot is only the
    fallback when that recognizer finds no words. A transcript typed on a ``/generate`` request is
    rejected there with ``[clone_ref_too_long]`` before reaching this point.
    """
    from services.reference_transcript import strip_script_markup

    # Script markup in a transcript is read out at every chunk start (#3062).
    ref_text = strip_script_markup(ref_text)
    if not ref_text:
        # "" and whitespace are no transcript: the model checks
        # ``ref_text is not None``, so pass None and let it pick the passage.
        return None
    if not isinstance(ref_audio, str):
        return ref_text
    from omnivoice.utils.audio import CLONE_REF_TEXT_MAX_SECONDS

    duration = reference_duration_s(ref_audio)
    if duration is None or duration <= CLONE_REF_TEXT_MAX_SECONDS:
        return ref_text
    logger.info(
        "reference is %.1fs (>%.0fs): ignoring its whole-clip transcript so "
        "the best 15s passage can be selected",
        duration, CLONE_REF_TEXT_MAX_SECONDS,
    )
    return None


# Which 15 s window an installed recognizer picked for a long reference.
# Keyed by the file version and the recognizer identity: a different model
# must not reuse a passage it did not choose (#2281).
_PASSAGE_CHOICE_MAX = 64
# index < 0 means the clip was ranked and no installed recognizer produced words.
# The bool is False when the pause-trimmed window had no words and the raw
# window was chosen instead.
_NO_PASSAGE = -1
_passage_choices: "OrderedDict[tuple, tuple[int, str, bool]]" = OrderedDict()
# Env pins mirrored from the ASR backends. A model change must change this key
# even when the backend id stays the same (#2281).
_ASR_MODEL_PINS = {
    "parakeet-mlx": ("ASR_MODEL_PARAKEET_MLX", "mlx-community/parakeet-tdt-0.6b-v3"),
    "nemo-parakeet": ("ASR_MODEL_NEMO", "nvidia/parakeet-tdt-0.6b-v3"),
    "moonshine": ("ASR_MODEL_MOONSHINE", "moonshine/base"),
}


def _recognizer_label(ab, backend: str) -> str:
    """``backend:model`` for one configured recognizer, or "" when unnamed."""
    if backend == "faster-whisper":
        return "faster-whisper:" + ab._load_model_id(backend)
    if backend in ("whisperx", "mlx-whisper"):
        return backend + ":" + ab._load_model_id(backend)
    if backend == "faster-whisper-isolated":
        pinned = os.environ.get("ASR_MODEL_FW") or ab.faster_whisper_model_id()
        return "faster-whisper-isolated:" + pinned
    if backend == "sherpa-onnx-asr":
        return "sherpa-onnx-asr:" + ab.sherpa_engine_model_id()
    if backend == "openai-compat-asr":
        return "openai-compat-asr:" + ab.resolve_openai_compat_asr_model()
    if backend == "funasr":
        return "funasr:{model}:{vad}:{spk}".format(
            model=os.environ.get("ASR_MODEL_FUNASR", "iic/SenseVoiceSmall"),
            vad=os.environ.get("ASR_FUNASR_VAD", "fsmn-vad"),
            spk=os.environ.get("ASR_FUNASR_SPK", "cam++"),
        )
    pin = _ASR_MODEL_PINS.get(backend)
    if pin is None:
        return ""
    return backend + ":" + os.environ.get(pin[0], pin[1])


def _capture_recognizer_label(ab) -> str:
    """The dictation recognizer ``transcribe_reference`` may try second."""
    sid = ab.dictation_model_id()
    if sid:
        ok, _reason = ab.SherpaDictationBackend.is_available()
        if ok:
            from services import sherpa_dictation as sd

            spec = sd.get_spec(sid)
            if spec is not None and not sd.is_demoted(spec.id):
                return "sherpa-onnx-asr:" + spec.id
    if ab._capture_prefers_parakeet():
        model = os.environ.get(
            "ASR_MODEL_PARAKEET_MLX", "mlx-community/parakeet-tdt-0.6b-v3",
        )
        return "parakeet-mlx:" + model
    ok, _reason = ab.MLXWhisperBackend.is_available()
    if ok:
        return ":".join(ab._capture_whisper_pick("mlx-whisper"))
    ok, _reason = ab.FasterWhisperBackend.is_available()
    if ok:
        return ":".join(ab._capture_whisper_pick("faster-whisper"))
    model = os.environ.get(
        "OMNIVOICE_PYTORCH_ASR_MODEL", "openai/whisper-large-v3-turbo",
    )
    return "pytorch-whisper:" + model


def _fallback_recognizer_labels(ab, selected: list) -> Optional[list]:
    """Installed fallbacks ``transcribe_reference`` tries after the selection.

    ``None`` means the set could not be named. Callers then skip the passage
    cache instead of reusing a window some other recognizer chose.
    """
    selected_fw = set()
    selected_sherpa = set()
    for part in selected:
        kind, _, rest = part.partition(":")
        if kind == "faster-whisper" and rest:
            selected_fw.add(ab._fw_repo(rest) or rest)
        elif kind == "sherpa-onnx-asr" and rest:
            selected_sherpa.add(rest)
    labels = []
    try:
        from api.routers.setup.models import (
            KNOWN_MODELS, _model_supported, _snapshot_dirs, snapshot_is_complete,
        )

        available, _reason = ab.FasterWhisperBackend.is_available()
        if available:
            compatible = sorted(
                (
                    model for model in KNOWN_MODELS
                    if str(model.get("role", "")).lower() == "asr"
                    and not model.get("dictation_id")
                    and (
                        str(model.get("repo_id", "")).startswith("Systran/faster-")
                        or model.get("repo_id")
                        == "deepdml/faster-whisper-large-v3-turbo-ct2"
                    )
                    and _model_supported(model)
                    and model.get("repo_id") not in selected_fw
                ),
                key=lambda model: float(model.get("size_gb") or 0),
                reverse=True,
            )
            for model in compatible:
                snapshots = [
                    path for path in _snapshot_dirs(str(model["repo_id"]))
                    if snapshot_is_complete(model, path)
                ]
                if snapshots:
                    labels.append("faster-whisper:" + str(model["repo_id"]))
                    break
    except Exception:
        logger.debug("reference ASR fallback identity unavailable")
        return None
    try:
        from services import sherpa_dictation

        installed = sorted(
            (
                spec for spec in sherpa_dictation.list_specs()
                if spec.id not in selected_sherpa
                and sherpa_dictation.is_installed(spec)
            ),
            key=lambda spec: float(spec.size_gb or 0),
            reverse=True,
        )
        if installed:
            labels.append("sherpa-onnx-asr:" + installed[0].id)
    except Exception:
        logger.debug("reference dictation fallback identity unavailable")
        return None
    return labels


def _reference_asr_identity() -> str:
    """Recognizers ``transcribe_reference`` would try, or "" when unnamed.

    An empty result must not be used as a cache key: a later recognizer would
    reuse a passage it did not choose. ``none`` is a real empty chain, so a
    clip with no installed speech model is not ranked again until one appears.
    """
    try:
        from services import asr_backend as ab

        if not ab.asr_enabled():
            return "none"
        parts = []
        if ab.asr_model_missing_error() is None:
            backend = ab.active_backend_id()
            # transcribe_reference skips the PyTorch pipeline on purpose.
            if backend != "pytorch-whisper":
                label = _recognizer_label(ab, backend)
                if not label:
                    return ""
                parts.append(label)
        if ab.asr_model_missing_error(purpose="dictation") is None:
            capture = _capture_recognizer_label(ab)
            if not capture:
                return ""
            if capture not in parts:
                parts.append(capture)
        fallbacks = _fallback_recognizer_labels(ab, parts)
        if fallbacks is None:
            return ""
        parts.extend(fallbacks)
        return "|".join(parts) if parts else "none"
    except Exception:
        logger.debug("reference ASR identity unavailable")
        return ""


def _passage_choice_key(ref_audio: str) -> tuple:
    try:
        st = os.stat(ref_audio)
        version = (st.st_mtime_ns, st.st_size)
    except OSError:
        version = (0, 0)
    return (os.path.abspath(ref_audio), version, _reference_asr_identity())


def _recall_passage(ref_audio: str) -> Optional[tuple[int, str, bool]]:
    if not _reference_asr_identity():
        return None
    key = _passage_choice_key(ref_audio)
    with _prompt_cache_lock:
        hit = _passage_choices.get(key)
        if hit is None:
            return None
        _passage_choices.move_to_end(key)
        return hit


def _remember_passage(ref_audio: str, index: int, text: str, trimmed: bool = True) -> None:
    if not _reference_asr_identity():
        return
    key = _passage_choice_key(ref_audio)
    with _prompt_cache_lock:
        _passage_choices[key] = (index, text, trimmed)
        _passage_choices.move_to_end(key)
        while len(_passage_choices) > _PASSAGE_CHOICE_MAX:
            _passage_choices.popitem(last=False)


def _read_reference_mono(path: str):
    """Float32 mono samples and sample rate, or None.

    libsndfile first, then pydub/ffmpeg. Same pair as ``reference_duration_s``
    and OmniVoice's loader, so an M4A or AAC reference can still be windowed.
    """
    audio = None
    sr = 0
    try:
        import soundfile as sf

        audio, sr = sf.read(path, dtype="float32", always_2d=False)
        sr = int(sr)
    except Exception:
        audio = None
    if audio is None:
        try:
            import numpy as np
            from core.url_safety import is_manifest_file
            from pydub import AudioSegment

            if is_manifest_file(path):  # never hand a playlist to ffmpeg
                return None
            segment = AudioSegment.from_file(path)
            sr = int(segment.frame_rate)
            samples = np.array(segment.get_array_of_samples(), dtype=np.float32)
            if segment.sample_width:
                samples /= float(1 << (8 * segment.sample_width - 1))
            if segment.channels > 1:
                samples = samples.reshape(-1, segment.channels).mean(axis=1)
            audio = samples
        except Exception:
            logger.debug("long-reference decode failed")
            return None
    if getattr(audio, "ndim", 1) > 1:
        audio = audio.mean(axis=1)
    if sr <= 0 or len(audio) == 0:
        return None
    return audio, sr


def _window_samples(audio, sr: int, index: int, trimmed: bool = True):
    """Window ``index`` of a mono clip. When ``trimmed``, both edges move into a pause.

    Fixed 15 s windows are cut at arbitrary times. A window that ends in the
    first sound of the next word gets a transcript without that sound, and the
    clone then starts its output with it. Ranking and recall both use this
    cut, so the transcript always matches the audio that is encoded.
    """
    import torch
    from omnivoice.utils.audio import CLONE_REF_WINDOW_SECONDS, trim_passage_to_pauses

    window = int(CLONE_REF_WINDOW_SECONDS * sr)
    chunk = audio[index * window:(index + 1) * window]
    if len(chunk) == 0 or not trimmed:
        return chunk
    return trim_passage_to_pauses(torch.from_numpy(chunk[None].copy()), sr)[0].numpy()


def _omnivoice_installed_passage(ref_audio: str) -> Optional[tuple[str, str]]:
    """Pick a long clip's best 15 s window with the installed recognizer.

    OmniVoice cannot align a transcript to more than 20 s, so a longer clip
    is cloned from one 15 s window. The model's own Whisper snapshot is a
    last resort and is never downloaded; this uses the speech-to-text model
    already selected in Model Catalogue (#2281). Returns ``(wav_path,
    transcript)`` or None when no installed recognizer produced words. The
    caller deletes ``wav_path``. A decoded clip with no spoken words is
    remembered so the next chunk does not rank it again.
    """
    from omnivoice.utils.audio import CLONE_REF_MAX_WINDOWS, CLONE_REF_WINDOW_SECONDS

    loaded = _read_reference_mono(ref_audio)
    if loaded is None:
        return None
    audio, sr = loaded
    window = int(CLONE_REF_WINDOW_SECONDS * sr)
    if window <= 0 or len(audio) <= window:
        return None
    if len(audio) > window * CLONE_REF_MAX_WINDOWS:
        _remember_passage(ref_audio, _NO_PASSAGE, "")
        return None
    from services.inference_cancellation import InferenceCancelled

    try:
        import soundfile as sf
        from services.asr_backend import transcribe_reference
    except Exception:
        logger.debug("installed reference ASR import failed")
        return None

    import tempfile

    best_score = -1
    best_activity = -1.0
    best_path: Optional[str] = None
    best_text = ""
    best_index = 0
    best_trimmed = True

    def transcribe_chunk(chunk):
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            sf.write(path, chunk, sr)
            text = (transcribe_reference(path) or "").strip()
        except InferenceCancelled:
            # Not "no words": that would be remembered for this voice.
            for leftover in filter(None, (path, best_path)):
                try:
                    os.remove(leftover)
                except OSError:
                    pass  # a leftover temp clip is harmless; the cancel must go on
            raise
        except Exception:
            logger.warning("window transcription failed")
            text = ""
        return path, text

    n_windows = min(CLONE_REF_MAX_WINDOWS, (len(audio) + window - 1) // window)
    for index in range(n_windows):
        chunk = _window_samples(audio, sr, index)
        if len(chunk) == 0:
            continue
        trimmed = True
        path, text = transcribe_chunk(chunk)
        score = _speech_score(text)
        raw = _window_samples(audio, sr, index, trimmed=False)
        if score == 0 and len(raw) != len(chunk):
            # The trim can cut off sparse speech at an edge. The raw window
            # is still a valid passage, so try it before giving up.
            try:
                os.remove(path)
            except OSError:
                pass  # a leftover temp transcription clip is harmless; the retry continues
            chunk, trimmed = raw, False
            path, text = transcribe_chunk(chunk)
            score = _speech_score(text)
        activity = float((chunk.astype("float64") ** 2).sum()) if score else 0.0
        if score > 0 and (
            score > best_score or (score == best_score and activity > best_activity)
        ):
            if best_path is not None:
                try:
                    os.remove(best_path)
                except OSError:
                    pass
            best_score = score
            best_activity = activity
            best_path = path
            best_text = text
            best_index = index
            best_trimmed = trimmed
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    if best_path is None:
        _remember_passage(ref_audio, _NO_PASSAGE, "")
        return None
    _remember_passage(ref_audio, best_index, best_text, best_trimmed)
    return best_path, best_text


def _materialize_window(ref_audio: str, index: int, trimmed: bool = True) -> Optional[str]:
    """Write one previously chosen 15 s window. The caller deletes the file."""
    loaded = _read_reference_mono(ref_audio)
    if loaded is None or index < 0:
        return None
    audio, sr = loaded
    chunk = _window_samples(audio, sr, index, trimmed)
    if len(chunk) == 0:
        return None
    import soundfile as sf
    import tempfile

    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        sf.write(path, chunk, sr)
    except Exception:
        logger.debug("long-reference window write failed")
        try:
            os.remove(path)
        except OSError:
            pass
        return None
    return path


def _reuse_or_rank_passage(ref_audio: str) -> Optional[tuple[str, str]]:
    """Return the cached 15 s window, or rank one and remember the result.

    A remembered miss (no spoken words, or a clip past five windows) is not
    ranked again. The caller deletes the wav path.
    """
    if _reference_asr_identity():
        recalled = _recall_passage(ref_audio)
        if recalled is not None:
            if recalled[0] < 0:
                return None
            path = _materialize_window(ref_audio, recalled[0], recalled[2])
            if path is not None:
                return path, recalled[1]
    return _omnivoice_installed_passage(ref_audio)


def prepare_reference_passage(ref_audio) -> bool:
    """Rank a long reference's best 15 s window NOW, off the generate clock.

    Picking the window runs the installed recognizer over up to five 15 s
    windows. On a CPU that is minutes, and when it ran inside the engine call
    it was charged to the generate budget: the job was then abandoned with
    "TTS generate exceeded 300s" before a single sample was synthesized
    (#2764's log shows a CPU Whisper large-v3 transcribing the voice just
    before). The choice is remembered per recognizer and file version
    (``_recall_passage``), so the engine call that follows recalls it for free.

    Returns True when a passage was chosen or remembered. Never raises, and a
    clip that needs no window (<= the transcript limit) is a no-op.
    """
    if not isinstance(ref_audio, str):
        return False
    try:
        from omnivoice.utils.audio import CLONE_REF_TEXT_MAX_SECONDS

        duration = reference_duration_s(ref_audio)
        if duration is None or duration <= CLONE_REF_TEXT_MAX_SECONDS:
            return False
        selected = _reuse_or_rank_passage(ref_audio)
    except Exception:  # noqa: BLE001 — the engine ranks inline as before
        logger.debug("reference passage pre-ranking failed", exc_info=True)
        return False
    if selected is None:
        return False
    try:
        os.remove(selected[0])
    except OSError:
        logger.debug("failed to remove reference window")
    return True


def omnivoice_inline_reference(ref_audio, ref_text):
    """``(ref_audio, ref_text, owned_path)`` for a direct ``model.generate()``.

    Paths that bypass the prompt cache — the sidecar request and the inline
    retry after a failed precompute — must condition on the same installed-
    recognizer passage as the cache. Passing the whole long clip with no
    transcript instead reached OmniVoice's bundled Whisper and failed with
    "needs an installed speech-to-text model" although one was installed
    (#2579). ``owned_path`` is a temporary window the caller deletes.
    """
    if isinstance(ref_audio, str):
        from omnivoice.utils.audio import CLONE_REF_TEXT_MAX_SECONDS

        duration = reference_duration_s(ref_audio)
        if duration is not None and duration > CLONE_REF_TEXT_MAX_SECONDS:
            selected = _reuse_or_rank_passage(ref_audio)
            if selected is not None:
                return selected[0], selected[1], selected[0]
    return ref_audio, omnivoice_ref_text(ref_audio, ref_text), None


def _speech_score(text: str) -> int:
    """Spoken-character count, matching OmniVoice's window ranking."""
    return len(re.sub(r"[^\w]+", "", text or "", flags=re.UNICODE))


def _unresolved_prompt_is_current(key: tuple) -> bool:
    """True when the cached transcript-free prompt under ``key`` was built under
    the recognizer chain that is selected now.

    Installing or selecting another recognizer changes the chain, so the prompt
    is no longer trusted and the new recognizer gets its turn. An unnamed chain
    (identity "") is never trusted, for the same reason the passage cache
    refuses it.
    """
    identity = _reference_asr_identity()
    if not identity:
        return False
    with _prompt_cache_lock:
        return _unresolved_prompt_recognizers.get(key) == identity


def has_unresolved_clone_prompt(ref_audio: str, preprocess_prompt: bool = True) -> bool:
    """True when a still-valid transcript-free prompt for ``ref_audio`` is cached.

    That only happens after an earlier request found no installed-recognizer
    words and let the model transcribe it, so a serialized sidecar can skip
    loading the recognizer again for the same reference, until the selected
    recognizers change.
    """
    try:
        key = _clone_prompt_key(ref_audio, None, preprocess_prompt)
    except Exception:  # noqa: BLE001 — an unreadable reference is simply "not cached"
        return False
    with _prompt_cache_lock:
        if key not in _prompt_cache:
            return False
    return _unresolved_prompt_is_current(key)


def _get_clone_prompt(
    model, ref_audio: str, ref_text, preprocess_prompt: bool = True, *,
    store: bool = True,
    reference_asr: Optional[str] = None,
):
    """Return a cached/precomputed ``VoiceClonePrompt`` for
    (ref_audio, ref_text, preprocess_prompt), or ``None`` to fall back to the
    inline ref path.

    Raises only on a device OOM that survives a cache-drop retry (#1790): the
    inline path is the same allocation on the same device, so falling back to
    it after an OOM cannot succeed and has been observed taking the whole
    process down instead. Every other failure still falls back silently.

    ``store=False`` still *reads* the cache (a hit is free) but never inserts:
    it exists for single-use references — a dub's per-segment ref clips are each
    a distinct file used exactly once, and inserting a stream of them into an
    LRU of 8 evicts the per-speaker and locked-profile prompts that ARE reused.
    Every short segment falling back to its speaker ref then re-encodes it
    (~0.4 s each, measured). Scan-resistance, not a second cache policy.

    ``reference_asr`` reports a reference transcription the caller already ran
    in this pass: ``"empty"`` (it completed and found no words) or ``"failed"``
    (it raised). Either way it is not repeated here; only ``"empty"`` lets the
    resulting prompt be trusted for the current recognizers on later requests.
    """
    # Resolve transcript-free references through an already-installed ASR
    # before deriving the cache key. This protects every native OmniVoice
    # caller (generate, streaming, batch, dub, audiobook and OpenAI-compatible
    # speech), including routes that do not have a profile row on which to
    # persist the transcript. Incomplete reference conditioning can destabilize
    # the reference/target boundary and introduce words in the generated prefix.
    unresolved_key = None
    # True only when recognition ran to completion and found no words. A raised
    # error is not that: the same recognizers may well succeed on the next try.
    recognition_found_nothing = False
    from omnivoice.utils.audio import CLONE_REF_TEXT_MAX_SECONDS

    duration = reference_duration_s(ref_audio)
    passage_file = None
    passage_context = None
    recalled_index = None
    recalled_trimmed = True
    cacheable = True
    try:
        if duration is not None and duration > CLONE_REF_TEXT_MAX_SECONDS:
            # A recalled passage has enough information to check both caches
            # before decoding the full recording and writing another WAV.
            ref_text = omnivoice_ref_text(ref_audio, ref_text)
            identity = _reference_asr_identity()
            recalled = _recall_passage(ref_audio) if identity else None
            if recalled is not None and recalled[0] >= 0:
                recalled_index, ref_text, recalled_trimmed = recalled
            elif recalled is None:
                selected = _reuse_or_rank_passage(ref_audio)
                if selected is not None:
                    passage_file, ref_text = selected
                    recalled = _recall_passage(ref_audio) if identity else None
                    if recalled is not None:
                        recalled_index, _, recalled_trimmed = recalled
            if not identity:
                # The selected recognizer is unknown; a reusable prompt could
                # belong to another window with exactly the same transcript.
                cacheable = False
            passage_context = (identity, recalled_index)
            if not recalled_trimmed:
                # Raw and trimmed cuts of one window are different audio.
                passage_context += ("raw",)
        elif ref_audio and not ref_text:
            try:
                unresolved_key = _clone_prompt_key(
                    ref_audio, None, preprocess_prompt
                )
            except Exception:
                pass
            if (
                unresolved_key is not None
                and cacheable
                and _unresolved_prompt_is_current(unresolved_key)
            ):
                # An earlier request found no installed-recognizer words and
                # cached the model-transcribed prompt under this key: reuse it
                # instead of loading the same recognizers again to fail again.
                with _prompt_cache_lock:
                    hit = _prompt_cache.get(unresolved_key)
                    if hit is not None:
                        _prompt_cache.move_to_end(unresolved_key)
                        return hit
            if reference_asr is not None:
                # Already tried in this pass: running the same recognizers on
                # the same audio again cannot help and costs a full ASR load.
                recognition_found_nothing = reference_asr == "empty"
            else:
                from services.inference_cancellation import InferenceCancelled

                try:
                    from services.asr_backend import transcribe_reference

                    ref_text = transcribe_reference(ref_audio)
                    recognition_found_nothing = not ref_text
                except InferenceCancelled:
                    raise
                except Exception as e:  # noqa: BLE001 — model fallback remains available
                    logger.warning("reference transcript resolution failed: %s", e)
            if ref_text and unresolved_key is not None:
                _prompt_cache_evict(unresolved_key)

        try:
            key = _clone_prompt_key(
                ref_audio, ref_text, preprocess_prompt, passage=passage_context
            )
        except Exception:
            return None
        if cacheable:
            # Retried under the current recognizers and still no transcript:
            # the cached prompt stands, and is now trusted for this chain.
            retried_with = (
                _reference_asr_identity()
                if key == unresolved_key and recognition_found_nothing else ""
            )
            with _prompt_cache_lock:
                hit = _prompt_cache.get(key)
                if hit is not None:
                    _prompt_cache.move_to_end(key)
                    if retried_with:
                        _unresolved_prompt_recognizers[key] = retried_with
                    return hit
        # A recalled passage is materialized only when neither cache hits.
        prompt = _prompt_disk_load(key) if cacheable else None
        # Ranking just now already wrote it; a second copy would orphan the first.
        if prompt is None and passage_file is None and recalled_index is not None:
            passage_file = _materialize_window(ref_audio, recalled_index, recalled_trimmed)
        encode_audio = ref_audio
        if passage_file is not None:
            encode_audio = passage_file
        if prompt is None:
            # Passage selection and trimming are done: unload the installed
            # recognizers now, because the model's own fallback may load another
            # Whisper and two speech models must not be resident together on a
            # memory-tight host. No-op outside a serialized sidecar pass.
            try:
                from services.asr_backend import release_reference_asr_now

                release_reference_asr_now()
            except Exception:  # noqa: BLE001 — best-effort memory hygiene
                logger.debug("early reference-ASR release failed", exc_info=True)
            try:
                # Encode outside the lock (slow). Mirrors exactly what generate()
                # would do inline for this ref (omnivoice.py:964-978), so output is
                # identical.
                prompt = model.create_voice_clone_prompt(
                    encode_audio, ref_text=ref_text, preprocess_prompt=preprocess_prompt
                )
            except Exception as e:  # noqa: BLE001 — fall back, never break synthesis
                # #1790/#1777: a GPU OOM is the one failure this fallback cannot
                # absorb. `generate()`'s inline ref path runs the SAME encode on the
                # SAME device — the docstring above says so, because producing
                # identical output is the point — so returning None after an OOM
                # guarantees a second OOM moments later, on a device with even less
                # headroom than the first attempt found. Both reporters' backends
                # then died with a Windows access violation (exit code
                # -1073741819) seconds after this exact log line, mid-generation on
                # a GPU that had just refused an 86 MiB allocation.
                #
                # An OOM here is also the most recoverable kind: the allocator is
                # typically holding reserved-but-unallocated blocks (#1790's own
                # log reports 90 MiB reserved against an 86 MiB request). Drop them
                # and try once more. If it still will not fit, raise — the failure
                # layer turns a device OOM into the actionable GPU_OOM message
                # ("close other GPU-heavy apps or unload models…"), which is a far
                # better answer than walking into a native fault.
                from core.failure import is_gpu_oom, is_host_oom

                if not is_gpu_oom(e) and is_host_oom(e):
                    # #3340: the same rule for system RAM. The inline path
                    # repeats this encode on the same CPU, and a CPU-only
                    # Windows host that ran out there died with an access
                    # violation inside the DAC encoder rather than raising.
                    # There are no allocator caches to drop on the host, so
                    # surface the HOST_MEMORY_EXHAUSTED remedy now.
                    raise
                if is_gpu_oom(e):
                    logger.warning(
                        "voice-clone prompt precompute hit a device OOM (%s) — "
                        "releasing allocator caches and retrying once", e,
                    )
                    try:
                        from services.model_manager import release_after_oom
                        release_after_oom(e)
                    except Exception:  # noqa: BLE001 — reclaim is best-effort
                        logger.debug("VRAM reclaim before OOM retry failed", exc_info=True)
                    prompt = model.create_voice_clone_prompt(
                        encode_audio, ref_text=ref_text, preprocess_prompt=preprocess_prompt
                    )
                else:
                    logger.warning(
                        "voice-clone prompt precompute failed; using inline ref: %s", e
                    )
                    return None
            if store and cacheable:
                _prompt_disk_save(key, prompt)
        if not store or not cacheable:
            return prompt
        # Remember which recognizers could not transcribe this reference, so a
        # later request only skips them while the selection is unchanged.
        built_with = (
            _reference_asr_identity()
            if key == unresolved_key and recognition_found_nothing else ""
        )
        with _prompt_cache_lock:
            _prompt_cache[key] = prompt
            _prompt_cache.move_to_end(key)
            if built_with:
                _unresolved_prompt_recognizers[key] = built_with
            while len(_prompt_cache) > _PROMPT_CACHE_MAX:
                evicted, _ = _prompt_cache.popitem(last=False)
                _unresolved_prompt_recognizers.pop(evicted, None)
        return prompt
    finally:
        if passage_file is not None:
            try:
                os.remove(passage_file)
            except OSError:
                logger.debug(
                    "failed to remove reference window %s",
                    os.path.basename(passage_file),
                )


def backend_accepts_seed(backend) -> bool:
    """Whether this adapter accepts a per-request ``seed`` kwarg."""
    return bool(
        getattr(backend, "supports_native_omnivoice_controls", False)
        or getattr(backend, "supports_generation_seed", False)
    )


def seed_engine_call(seed, backend=None) -> dict:
    """Seed one engine call of a take; returns the kwargs to forward.

    A take's seed identifies its voice (a Voice Design speaker, #3254 /
    #3413), so every call that renders part of one take — each chunk of a
    long text, each ``[pause]`` span, each Batch segment — restarts from that
    same seed. Advancing it per call rotated through speakers mid-take
    (#3730). The in-process RNG is re-seeded, and an out-of-process engine
    that accepts a seed gets it with every call, not just the first.
    """
    if seed is None:
        return {}
    torch.manual_seed(seed)
    return {"seed": seed} if backend is not None and backend_accepts_seed(backend) else {}


def generate_with_cached_ref(model, *, ref_audio, ref_text, **gen_kw):
    """``model.generate()`` with the reference clip encoded once, not once per call.

    The native (non-adapter) callers of the OmniVoice model — ``/generate`` and its
    streaming twin, and the audiobook/long-form renderer — used to pass
    ``ref_audio=<path>`` straight through, so the codec encoder re-ran the reference
    on **every generate call**: once per chunk, per pause-span, and per audiobook
    segment, not merely once per request. The prompt cache below (#427/#473) existed
    the whole time but only ``OmniVoiceBackend`` (the adapter path) ever called it,
    and the default engine doesn't take that path.

    This is the one place that knows the rule, so it can't be re-broken piecemeal:
    ``voice_clone_prompt`` and ``ref_audio``/``ref_text`` are **mutually exclusive** —
    pass both and the model warns and ignores the latter (omnivoice.py:957).

    The cache is **best-effort, never load-bearing**: if the prompt can't be built,
    or the model rejects the one we built, we fall back to the inline reference and
    synthesize exactly as before. A latency optimization must never be able to turn
    a generation that would have succeeded into an error.
    """
    # cache_ref=False marks a single-use reference (a dub's per-segment clips):
    # look the cache up, but never insert — see _get_clone_prompt(store=). MUST
    # be popped: the model's generate() has an explicit signature and would
    # TypeError on an unknown kwarg.
    from services.model_manager import tts_inference

    # Every native OmniVoice caller (audiobook, /generate, stream) converges
    # here, so free-text directions degrade instead of raising (#4054).
    if gen_kw.get("instruct"):
        gen_kw["instruct"] = tag_safe_instruct(gen_kw["instruct"])

    # tts_inference: no device move of the shared model while this runs, and
    # it is restored first if an offload left it in RAM (#2618).
    with engine_in_use(OmniVoiceBackend(model=model)), tts_inference():
        cache_ref = bool(gen_kw.pop("cache_ref", True))
        # Serialized sidecars only: unload the reference recognizer as soon as
        # the prompt (or inline passage) exists, before the synthesis model
        # runs. Popped for the same reason as cache_ref.
        release_asr = bool(gen_kw.pop("release_reference_asr", False))
        # Outcome of a reference transcription the caller already ran ("empty"
        # or "failed"), so it is not repeated. Popped for the same reason.
        reference_asr = gen_kw.pop("reference_asr", None)
        if release_asr:
            from services.asr_backend import release_reference_asr_after

            def release_scope():
                return release_reference_asr_after()
        else:
            release_scope = contextlib.nullcontext
        # Stays in gen_kw too: the model needs it on the inline branch, and it is inert
        # on the prompt branch (that prompt is already encoded).
        preprocess_prompt = bool(gen_kw.get("preprocess_prompt", True))
        with release_scope():
            prompt = (
                _get_clone_prompt(
                    model, ref_audio, ref_text, preprocess_prompt,
                    store=cache_ref, reference_asr=reference_asr,
                )
                if ref_audio else None
            )
        if prompt is not None:
            from services.inference_cancellation import InferenceCancelled
            try:
                return model.generate(voice_clone_prompt=prompt, **gen_kw)
            except InferenceCancelled:
                raise  # stopped on request; the voice prompt is fine
            except Exception as e:  # noqa: BLE001 — fall back to the inline ref
                logger.warning("voice_clone_prompt generate failed; retrying inline ref: %s", e)
        with release_scope():
            inline_audio, inline_text, passage = omnivoice_inline_reference(ref_audio, ref_text)
        try:
            return model.generate(ref_audio=inline_audio, ref_text=inline_text, **gen_kw)
        finally:
            if passage is not None:
                try:
                    os.remove(passage)
                except OSError:
                    logger.debug("failed to remove reference window")


def clear_clone_prompt_cache(*, keep_passage_choices: bool = False) -> None:
    """Drop all cached voice-clone prompts (frees their tensors). Called on model
    unload so a flush/engine-switch doesn't strand VRAM.

    ``keep_passage_choices`` keeps the remembered reference windows: they hold
    only an index and transcript, no tensors, so a pre-generate cleanup keeps
    them rather than rerunning reference ASR on the next request. Failed
    rankings (``_NO_PASSAGE``) are still dropped, so a recognizer that has
    recovered gets another try."""
    with _prompt_cache_lock:
        _prompt_cache.clear()
        if not keep_passage_choices:
            _passage_choices.clear()
        else:
            for key, choice in list(_passage_choices.items()):
                if choice[0] == _NO_PASSAGE:
                    del _passage_choices[key]
        _unresolved_prompt_recognizers.clear()


def drop_omnivoice_instance_refs() -> None:
    """Clear the shared model from every cached ``OmniVoiceBackend`` (#4355).

    ``_ensure_loaded`` stores the singleton on the adapter, and the adapter is
    cached in ``_active_instance`` / ``_ENGINE_INSTANCES``. ``POST
    /model/unload/tts`` only drops ``model_manager.model``, so those adapters
    kept the whole model (weights on the GPU) alive and ``empty_cache()`` freed
    almost nothing. Best-effort; never raises.

    Safe while a render is in flight: ``generate``/``generate_batch`` hold
    their own reference from ``_ensure_loaded()``, so clearing the adapter
    never hands ``None`` to a running model call, and the weights are freed
    when that render returns.
    """
    try:
        with _ENGINE_CACHE_LOCK:
            held = [_active_instance, *_ENGINE_INSTANCES.values()]
        for inst in held:
            if isinstance(inst, OmniVoiceBackend):
                inst._model = None
    except Exception:  # noqa: BLE001 — cache hygiene must never break an unload
        logger.debug("dropping cached OmniVoice adapter refs failed", exc_info=True)


# NB: model_manager.release_tts_side_caches() calls clear_clone_prompt_cache()
# above whenever it drops the TTS model — the prompts belong to that model
# instance and an "unload" that leaves them behind isn't an unload (#1119). It
# reaches this module through sys.modules rather than importing it, so there is
# no import cycle and no import-time side effect here.


class OmniVoiceBackend(TTSBackend):
    """Wraps `omnivoice.models.omnivoice.OmniVoice`. Zero behaviour change.

    Loads lazily on the first `generate` call, mirrors the existing
    `services.model_manager.get_model()` flow: torch.compile on CUDA,
    fp16, ASR co-loaded.
    """

    id = "omnivoice"
    display_name = "VoiceStudio (k2-fsa/OmniVoice, 600+ languages)"
    instruct_vocabulary = "tags"
    inline_tags = OMNIVOICE_INLINE_TAGS
    phoneme_formats = OMNIVOICE_PHONEME_FORMATS
    supports_voice_design = True
    # The model draws from a per-request generator, so a seed reproduces a take.
    supports_generation_seed = True
    # "xpu": the in-process loader and the sidecar both run on Intel Arc via
    # get_best_device(); without it routing reported a CPU fallback (and gave
    # CPU budgets) for a model that was actually on the GPU.
    gpu_compat = ("cuda", "rocm", "xpu", "mps", "cpu")
    gpu_self_test_policy = "forceable"  # model_manager.get_best_device()
    # Derived from the pool's own per-job budget (_GPU_VRAM_PER_JOB_GB = 5.0 in
    # model_manager, itself measured from the ~1.6 GB forward + autoregressive
    # decode and the co-loaded WhisperX on the clone path), plus room for the
    # resident weights. Below this the driver pages to system RAM and a render
    # that should take seconds runs for minutes — which is precisely what the
    # 4 GB reporters in #1226/#1222 hit. Deliberately the only engine with a
    # floor: the rest have no measured figure, and inventing one would put a
    # confident number in the UI that nothing backs.
    min_vram_gb = 6.0
    # omnivoice.utils.audio.CLONE_REF_TEXT_MAX_SECONDS: longer clips are cut to
    # the 15 s passage with the most speech (create_voice_clone_prompt).
    max_ref_seconds = 20.0
    ref_strategy = "best_window"

    def __init__(self, model=None):
        # The live OmniVoice instance. Reuses the singleton owned by
        # model_manager so memory isn't doubled.
        self._model = model

    @property
    def execution_device(self) -> str | None:
        """Actual device of the shared model, for live engine diagnostics."""
        if self._model is None:
            return None
        try:
            return str(next(self._model.parameters()).device)
        except Exception:  # noqa: BLE001 - third-party model wrappers vary
            device = getattr(self._model, "device", None)
            return str(device) if device is not None else None

    @property
    def dtype(self) -> str | None:
        """Actual parameter precision of the shared model when resident."""
        if self._model is None:
            return None
        try:
            return str(next(self._model.parameters()).dtype)
        except Exception:  # noqa: BLE001 - diagnostics must remain best effort
            return None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            from core.speechbrain_compat import install as harden_speechbrain

            harden_speechbrain()
            import omnivoice.models.omnivoice  # noqa: F401
            return True, "ready"
        except Exception as e:
            return False, f"omnivoice package missing: {e}"

    _DEFAULT_SAMPLE_RATE = 24000

    @property
    def sample_rate(self) -> int:
        if self._model is None:
            return self._DEFAULT_SAMPLE_RATE  # canonical OmniVoice rate
        return getattr(self._model, "sampling_rate", 24000)

    @property
    def supported_languages(self) -> list[str]:
        # OmniVoice advertises 600+ zero-shot — `"multi"` is the honest tag.
        return ["multi"]

    def _ensure_loaded(self):
        if self._model is not None:
            # The cached instance skips get_model(), and with it the placement
            # heal: put the shared model back on its device if the opt-in
            # post-generation offload (#2618) or an unbalanced ASR offload
            # (#1191) left it in RAM. One parameter probe when it is in place.
            from services.model_manager import ensure_tts_on_device

            ensure_tts_on_device()
            return self._model
        # Reuse model_manager's cached instance so we don't double-load.
        from services.model_manager import get_model
        import asyncio
        # Caller is sync; spin up a fresh loop if needed. get_running_loop()
        # raises only when *no* loop is running — that's the safe path where
        # we can bootstrap with asyncio.run().
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self._model = model = asyncio.run(get_model())
            return model
        raise RuntimeError(
            "OmniVoiceBackend.generate() called inside an async context without a pre-loaded model. "
            "Pass `model=await get_model()` to the constructor."
        )

    def generate(self, text, **kw) -> torch.Tensor:
        # Our own reference: an unload during this render may clear
        # ``self._model`` (#4355) and must not hand None to the model call.
        model = self._ensure_loaded()
        if model is None:  # a stubbed loader (tests) leaves the preset model
            model = self._model
        return self._generate_on_model(model, text, **kw)

    def _generate_on_model(self, model, text, **kw) -> torch.Tensor:
        language = kw.get("language")
        ref_audio = kw.get("ref_audio")
        ref_text = kw.get("ref_text")
        gen_kw = dict(
            text=text,
            language=language if language and language != "Auto" else None,
            instruct=tag_safe_instruct(kw.get("instruct")),
            duration=kw.get("duration"),
            num_step=kw.get("num_step", 16),
            guidance_scale=kw.get("guidance_scale", 2.0),
            speed=kw.get("speed", 1.0),
            denoise=kw.get("denoise", True),
            postprocess_output=kw.get("postprocess_output", True),
        )
        # /v1/audio/speech exposes preprocess_prompt (openai_compat.py) and it
        # used to be dropped on the floor here — the API accepted it and gen_kw
        # never carried it, so it silently did nothing.
        gen_kw["preprocess_prompt"] = bool(kw.get("preprocess_prompt", True))
        if kw.get("seed") is not None:
            gen_kw["seed"] = kw["seed"]
        # Single-use reference hint (dub per-segment clips) — see
        # generate_with_cached_ref, which pops it before the model sees it.
        gen_kw["cache_ref"] = bool(kw.get("cache_ref", True))
        # The cached-reference path lives in generate_with_cached_ref, shared with
        # the native callers. Deliberately NOT a second copy: this logic living in
        # one place here and a subtly different one there is exactly how the cache
        # came to be wired into the adapter and nowhere else.
        audios = generate_with_cached_ref(
            model, ref_audio=ref_audio, ref_text=ref_text, **gen_kw
        )
        return audios[0]

    def generate_batch(self, texts: list[str], **kw) -> list[torch.Tensor]:
        """Use OmniVoice's native variable-length batch generation.

        Batch callers pass per-item language, duration, speed and reference
        lists.  Reusable clone prompts are prepared once and handed to the
        model together; an incomplete prompt batch falls back to the proven
        single-item path instead of changing synthesis semantics.
        """
        model = self._ensure_loaded()
        if model is None:
            model = self._model
        if not texts:
            return []
        from services.model_manager import tts_inference

        # Holds the shared model in place for prompt encoding + the batch
        # generate (an offload can't move it mid-batch; #2618).
        with tts_inference():
            return self._generate_batch_on_model(texts, model=model, **kw)

    def _generate_batch_on_model(self, texts: list[str], *, model=None, **kw) -> list[torch.Tensor]:
        if model is None:
            model = self._ensure_loaded() or self._model
        def _items(value):
            if isinstance(value, list):
                return value
            return [value] * len(texts)

        def _item_kwargs(index):
            return {
                key: value[index] if isinstance(value, list) else value
                for key, value in kw.items()
            }

        ref_audios = _items(kw.get("ref_audio"))
        ref_texts = _items(kw.get("ref_text"))
        cache_ref = bool(kw.get("cache_ref", True))
        preprocess_prompt = bool(kw.get("preprocess_prompt", True))
        prompts = []
        if any(ref_audios):
            for ref_audio, ref_text in zip(ref_audios, ref_texts):
                if not ref_audio:
                    prompts = []
                    break
                prompt = _get_clone_prompt(
                    model,
                    ref_audio,
                    ref_text,
                    preprocess_prompt,
                    store=cache_ref,
                )
                if prompt is None:
                    prompts = []
                    break
                prompts.append(prompt)

        if any(ref_audios) and len(prompts) != len(texts):
            # The retained model: an unload mid-batch must not make the
            # single-item fallback cold-load a second copy (#4355).
            return [self._generate_on_model(model, text, **_item_kwargs(i))
                    for i, text in enumerate(texts)]

        gen_kw = dict(
            language=kw.get("language"),
            instruct=tag_safe_instruct(kw.get("instruct")),
            duration=kw.get("duration"),
            speed=kw.get("speed", 1.0),
            denoise=kw.get("denoise", True),
            postprocess_output=kw.get("postprocess_output", True),
            num_step=kw.get("num_step", 16),
            guidance_scale=kw.get("guidance_scale", 2.0),
            preprocess_prompt=preprocess_prompt,
        )
        if prompts:
            gen_kw["voice_clone_prompt"] = prompts
        else:
            gen_kw["ref_audio"] = None
            gen_kw["ref_text"] = None
        return model.generate(text=texts, **gen_kw)

    def unload(self) -> None:
        """Release the OmniVoice model (MM2-02). OmniVoice shares the singleton
        owned by ``model_manager``, so dropping our local ref isn't enough — we
        clear the shared one and free GPU memory too. Idempotent and safe before
        the first generate(). Best-effort: assignment is GIL-atomic, so we don't
        take the async ``_model_lock`` from this sync path; the registry wraps
        this call in try/except so a race can never block an engine switch.

        Delegates to ``model_manager.unload_shared_model`` rather than clearing
        the singleton here: this path used to free the device caches *before*
        dropping the shared reference, which frees nothing, and it is the path
        used by the idle engine sweep (#1495)."""
        self._model = None
        clear_clone_prompt_cache()  # #427: drop cached prompts so VRAM is freed
        try:
            import services.model_manager as mm
            mm.unload_shared_model()
        except Exception as exc:
            # The reference is already gone by the time anything in here can
            # raise — only the device-cache flush is left, and that failing is
            # a driver problem, not a stuck model. Saying "retry" would send
            # the user to repeat an unload that already happened.
            logger.warning("Shared voice model released, but the device cache flush failed")
            raise RuntimeError(
                "The voice model was released, but the GPU memory cache could not be flushed."
            ) from exc


# ── VoxCPM2 adapter (optional, scaffolded) ──────────────────────────────────

#: Minimum recommended `voxcpm` package version. 2.0.3 fixed an audio-quality
#: bug on Apple Silicon (low-precision dtypes on the MPS device produced
#: degraded output). A floor, NOT a pin: newer versions are fine, and an
#: already-installed older version keeps working — we only surface an upgrade
#: hint (is_available reason + load-time warning), never force a reinstall.
_VOXCPM_MIN_VERSION = "2.0.3"

#: Reference-clip cap for VoxCPM2 cloning (seconds). The `voxcpm` package no
#: longer trims reference audio internally, so an unbounded user clip would
#: condition the model on minutes of audio (slow, and past a point it stops
#: helping voice similarity). 30 s is a conservative upper bound.
_VOXCPM_REF_MAX_S = 30.0

#: Silence pad kept around the voiced region when trimming a reference clip —
#: a hard cut exactly at the first/last voiced sample clips consonant onsets.
_VOXCPM_REF_EDGE_PAD_S = 0.05


def _version_tuple(v: str) -> Optional[tuple[int, ...]]:
    """Parse the leading numeric components of a version string ("2.0.3" →
    (2, 0, 3), "2.1rc1" → (2, 1)). Returns None when nothing numeric parses —
    callers treat that as 'unknown, assume fine' rather than failing."""
    parts: list[int] = []
    for piece in v.split("."):
        digits = ""
        for ch in piece:
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def _voxcpm_installed_version() -> Optional[str]:
    """Installed `voxcpm` dist version, or None when undeterminable
    (not installed, or importable without package metadata)."""
    try:
        from importlib.metadata import version
        return version("voxcpm")
    except Exception:
        return None


def _voxcpm_upgrade_hint() -> Optional[str]:
    """Actionable upgrade hint when the installed `voxcpm` is older than
    :data:`_VOXCPM_MIN_VERSION`, else None. Never raises; an unparseable or
    unknown version yields None (don't nag users we can't be sure about)."""
    installed = _voxcpm_installed_version()
    if installed is None:
        return None
    have = _version_tuple(installed)
    want = _version_tuple(_VOXCPM_MIN_VERSION)
    if have is None or want is None or have >= want:
        return None
    return (
        f"installed voxcpm {installed} is older than {_VOXCPM_MIN_VERSION}, "
        "which fixed an audio-quality bug on Apple Silicon (low-precision "
        "dtypes on MPS). The engine still works, but upgrading is "
        'recommended: pip install --upgrade "voxcpm>=2.0.3"'
    )


# Prepared-reference cache: (abspath, mtime_ns, size) → prepared path (which
# may be the original path itself when no trim/cap applied). Keeps repeat
# generations from re-reading + re-writing the same clip, and keeps the temp
# dir from filling with one copy per generate() call.
_VOXCPM_REF_PREP_CACHE: dict[tuple, str] = {}
#: Prepared paths whose voiced span was cut at :data:`_VOXCPM_REF_MAX_S`.
_VOXCPM_CAPPED_REFS: set[str] = set()
#: Prepared copies kept on disk; older ones are deleted beyond this many.
_PREPARED_REF_LIMIT = 32


def _remember_prepared_ref(cache_key: tuple, prepared: str) -> None:
    """Cache a prepared copy, deleting the oldest copies past the limit.

    Each distinct reference that needs trimming leaves a temporary WAV; without
    a bound they pile up for the life of the process. The rest go when the app
    closes, or on a later start (services.temp_voice_copies).
    """
    _VOXCPM_REF_PREP_CACHE[cache_key] = prepared
    owned = [(key, value) for key, value in _VOXCPM_REF_PREP_CACHE.items() if value != key[0]]
    for key, value in owned[: max(0, len(owned) - _PREPARED_REF_LIMIT)]:
        _VOXCPM_REF_PREP_CACHE.pop(key, None)
        _VOXCPM_CAPPED_REFS.discard(value)
        try:
            os.remove(value)
        except OSError:
            pass  # still open on Windows: a later start removes it


def delete_prepared_refs() -> None:
    """Delete the copies of people's voices this process made.

    Runs at exit and when the desktop app says it is about to quit, because on
    Windows it then kills this process and exit handlers never run.
    """
    for key, value in list(_VOXCPM_REF_PREP_CACHE.items()):
        if value != key[0]:  # never the caller's own clip
            with contextlib.suppress(OSError):
                os.remove(value)


atexit.register(delete_prepared_refs)


def prepare_voxcpm_reference(kw: dict) -> None:
    """Prepare ``kw["ref_audio"]`` in place for VoxCPM2 (both adapters).

    #2281: when the clip was cut to its first :data:`_VOXCPM_REF_MAX_S`, a
    whole-clip transcript no longer matches the audio, and VoxCPM2 would
    continue from a prompt whose text runs past its end. Drop the transcript
    so the capped clip clones as a plain reference instead.
    """
    if not kw.get("ref_audio"):
        return
    kw["ref_audio"] = _prepare_voxcpm_ref(kw["ref_audio"])
    if kw.get("ref_text") and kw["ref_audio"] in _VOXCPM_CAPPED_REFS:
        logger.info(
            "VoxCPM2: reference capped at %.0fs; ignoring its whole-clip transcript",
            _VOXCPM_REF_MAX_S,
        )
        kw["ref_text"] = None


#: CosyVoice's speech tokenizer asserts on clips of 30 s or more (#4559).
_COSYVOICE_REF_MAX_S = 25.0


def prepare_cosyvoice_reference(kw: dict) -> None:
    """Cap ``kw["ref_audio"]`` in place for CosyVoice (both adapters).

    Upstream's tokenizer refuses prompt audio longer than 30 s (#4559). A cut
    clip no longer matches a whole-clip transcript, so the transcript is
    dropped and the engine takes its transcript-free cross-lingual path, which
    still clones the voice. Fail-open: any problem leaves the request as is.
    """
    if not kw.get("ref_audio"):
        return
    kw["ref_audio"] = _prepare_voxcpm_ref(
        kw["ref_audio"], max_s=_COSYVOICE_REF_MAX_S, label="CosyVoice",
        prefix="cosyvoice_ref_",
    )
    if kw["ref_audio"] in _VOXCPM_CAPPED_REFS:
        logger.info(
            "CosyVoice: reference capped at %.0fs (the tokenizer limit is 30s)%s",
            _COSYVOICE_REF_MAX_S,
            "; ignoring its whole-clip transcript" if kw.get("ref_text") else "",
        )
        kw["ref_text"] = None


#: The GPT-SoVITS server refuses clips under 3 s and over 10 s. A longer clip
#: is cut a little shorter, to leave room for resampling before it measures.
_GPTSOVITS_REF_MIN_S = 3.0
_GPTSOVITS_REF_MAX_S = 10.0
_GPTSOVITS_REF_CUT_S = 9.5
#: Its error answers are a line or two of JSON; no more than this is read.
_GPTSOVITS_REFUSAL_MAX = 64 * 1024


def prepare_gptsovits_reference(ref_audio: str, ref_text: Optional[str]) -> tuple[str, str]:
    """A clip the GPT-SoVITS server accepts, and what is said in it.

    Most saved voices are longer than its 10 s limit. The cut clip gets a
    transcript of its own from the installed recognizer: with the text of the
    whole clip the server answers with near-silence. Without a recognizer the
    text stays empty, which its v1/v2 models accept.
    """
    duration = reference_duration_s(ref_audio)
    if duration is None:
        return ref_audio, ref_text or ""  # a path only the server can read
    if duration < _GPTSOVITS_REF_MIN_S:
        raise TTSInputError(
            f"GPT-SoVITS needs a voice clip of 3 to 10 seconds, and this one has {duration:.1f}. "
            "Use a longer recording of the voice.")
    if duration <= _GPTSOVITS_REF_MAX_S:
        return ref_audio, ref_text or ""
    prepared = _prepare_voxcpm_ref(
        ref_audio, max_s=_GPTSOVITS_REF_CUT_S, label="GPT-SoVITS", prefix="gptsovits_ref_")
    spoken = reference_duration_s(prepared)
    if spoken is not None and spoken < _GPTSOVITS_REF_MIN_S:
        raise TTSInputError(
            f"GPT-SoVITS needs a voice clip with 3 to 10 seconds of speech, and this one has {spoken:.1f}; "
            "the rest is silence. Use a longer recording of the voice.")
    if spoken is not None and spoken > _GPTSOVITS_REF_MAX_S:
        # Returned as it was: silent all through, or it could not be cut.
        raise TTSInputError(
            f"GPT-SoVITS needs a voice clip of 3 to 10 seconds, and this one has {spoken:.1f} "
            "without speech that could be cut out. Use a clear recording of the voice.")
    if prepared not in _VOXCPM_CAPPED_REFS:
        return prepared, ref_text or ""  # only silence was cut
    return prepared, required_reference_transcript(prepared, None) or ""


def _prepare_voxcpm_ref(
    path: str,
    *,
    max_s: float = _VOXCPM_REF_MAX_S,
    label: str = "VoxCPM2",
    prefix: str = "voxcpm_ref_",
) -> str:
    """Prepare a cloning reference clip for VoxCPM2 (or, via ``max_s``, CosyVoice).

    The `voxcpm` package used to trim reference audio itself but no longer
    does — raw user clips reach the model unconditioned. This applies the
    minimal, conservative preparation the model expects:

      • trim leading/trailing near-silence (amplitude threshold at the same
        -50 dBFS floor `audio_dsp.normalize_audio` uses, with a small
        :data:`_VOXCPM_REF_EDGE_PAD_S` pad kept on each side), and
      • cap the reference at :data:`_VOXCPM_REF_MAX_S` seconds from the
        trimmed start.

    Returns a path to the prepared WAV. Deliberately non-destructive and
    fail-open: the ORIGINAL path is returned unchanged when the clip needs no
    meaningful trim/cap (short clean clips pass through untouched), when the
    whole clip sits below the silence floor (nothing to anchor a trim on), or
    when anything at all goes wrong — reference prep must never be the reason
    a generation fails.
    """
    try:
        import numpy as np
        import soundfile as sf

        abspath = os.path.abspath(path)
        st = os.stat(abspath)
        cache_key = (abspath, st.st_mtime_ns, st.st_size, max_s)
        cached = _VOXCPM_REF_PREP_CACHE.get(cache_key)
        if cached == abspath:
            return cached
        if cached is not None:
            with contextlib.suppress(OSError):  # gone: prepare it again below
                # Keep it recent, or another VoiceStudio starting now could
                # take it for a leftover (services.temp_voice_copies).
                os.utime(cached)
                return cached

        try:
            audio, sr = sf.read(abspath, dtype="float32", always_2d=True)  # (n, ch)
        except Exception:  # noqa: BLE001 — M4A/AAC etc.: decode like every other path
            from services.audio_io import load_audio

            wave, sr = load_audio(abspath)  # (ch, n)
            audio = wave.detach().cpu().numpy().T.astype("float32", copy=False)
        n = audio.shape[0]
        if n == 0 or sr <= 0:
            return path

        # Silence floor: -50 dBFS, matching audio_dsp.normalize_audio. A clip
        # that never rises above it is left alone (fail-open, see docstring).
        floor = 10 ** (-50.0 / 20.0)
        envelope = np.abs(audio).max(axis=1)
        voiced = np.flatnonzero(envelope > floor)
        if voiced.size == 0:
            _VOXCPM_REF_PREP_CACHE[cache_key] = abspath
            return path

        pad = int(_VOXCPM_REF_EDGE_PAD_S * sr)
        start = max(0, int(voiced[0]) - pad)
        end = min(n, int(voiced[-1]) + 1 + pad)
        cap = int(max_s * sr)
        capped = end > start + cap
        end = min(end, start + cap)

        # No-op path: nothing meaningful to cut (>0.1 s total) — hand the
        # original file to the model byte-identical. A clip over the cap is
        # always cut, however little, so its transcript is dropped with it.
        if not capped and (start + (n - end)) <= int(0.1 * sr):
            _VOXCPM_REF_PREP_CACHE[cache_key] = abspath
            return path

        import tempfile
        fd, prepared = tempfile.mkstemp(prefix=prefix, suffix=".wav")
        os.close(fd)
        sf.write(prepared, audio[start:end], sr)
        # Mark it capped before it is visible in the cache, so a concurrent
        # request never sees a capped copy without the marker.
        if capped:
            _VOXCPM_CAPPED_REFS.add(prepared)
        _remember_prepared_ref(cache_key, prepared)
        # File names only: full paths would put the user's home in the log.
        logger.info(
            "%s: prepared reference clip %s → %s (%.2fs → %.2fs; "
            "silence trimmed, cap %.0fs)",
            label, os.path.basename(path), os.path.basename(prepared),
            n / sr, (end - start) / sr, max_s,
        )
        return prepared
    except Exception as e:  # noqa: BLE001 — prep is best-effort by contract
        logger.warning(
            "%s: reference-clip preparation failed for %s — using the "
            "raw clip (%s)", label, os.path.basename(str(path)), type(e).__name__,
        )
        return path


class VoxCPM2Backend(TTSBackend):
    """OpenBMB VoxCPM2 wrapper — `pip install "voxcpm>=2.0.3"` required.

    Voice Design: VoxCPM2 uniquely supports creating voices from a text
    description (e.g. "young female, warm tone, British accent") without
    any reference audio. Pass `description=` without `ref_audio=` to use
    this mode.
    """

    id = "voxcpm2"
    honours_speed = False  # generate() never reads speed
    display_name = "VoxCPM2 (30 langs, studio 48 kHz, voice design)"
    supports_voice_design = True
    # Controllable cloning: instruct becomes the "(control)text" prefix.
    instruct_directs_delivery = True
    # _prepare_voxcpm_ref keeps the first _VOXCPM_REF_MAX_S after silence trim.
    max_ref_seconds = _VOXCPM_REF_MAX_S
    ref_strategy = "head"
    applies_own_mastering = True  # Native studio-grade 48 kHz needs no apply_mastering().
    # generation_kwargs() clamps inference_timesteps to [1, 64] — an explicit
    # value outside that range would silently render as the edge (#3654).
    num_step_range: tuple[int, int] = (1, 64)
    gpu_compat = ("cuda", "rocm", "mps", "cpu")

    def __init__(self):
        self._model = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            import voxcpm  # noqa: F401
        except ImportError:
            return False, (
                "voxcpm package not installed. Install with "
                '`pip install "voxcpm>=2.0.3"` '
                "(requires Python ≥3.10, PyTorch ≥2.5). CUDA ≥12 recommended "
                "for full speed; MPS (Apple Silicon) and CPU also supported."
            )
        # Version FLOOR, not pin: an older install still reports available
        # (no forced reinstall), but the reason carries the upgrade hint and
        # _ensure_loaded() logs it at load time.
        hint = _voxcpm_upgrade_hint()
        if hint:
            return True, f"ready — {hint}"
        return True, "ready"

    _DEFAULT_SAMPLE_RATE = 48000

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    # 30 langs per model card.
    catalogue_language_codes = (
        "ar", "my", "zh", "da", "nl", "en", "fi", "fr", "de", "el",
        "he", "hi", "id", "it", "ja", "km", "ko", "lo", "ms", "no",
        "pl", "pt", "ru", "es", "sw", "sv", "tl", "th", "tr", "vi",
    )

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def _ensure_loaded(self):
        if self._model is not None:
            return
        ok, msg = self.is_available()
        if not ok:
            raise RuntimeError(f"VoxCPM2 unavailable: {msg}")
        hint = _voxcpm_upgrade_hint()
        if hint:
            logger.warning("VoxCPM2: %s", hint)
        from voxcpm import VoxCPM  # type: ignore[import-not-found]
        checkpoint = os.environ.get("OMNIVOICE_VOXCPM_MODEL", "openbmb/VoxCPM2")
        logger.info("Loading VoxCPM2 from %s", checkpoint)
        # #1224: this first-use download is multi-GB. Unretried, a truncated
        # body at 90% aborted the load outright.
        # #3567: voxcpm's default optimize=True wraps the model in
        # torch.compile(mode="reduce-overhead"). Its CUDA graph trees are
        # thread-local, and generation runs on a different worker thread than
        # the load, so every CUDA generation asserted in cudagraph_trees. The
        # isolated sidecar (engines/voxcpm2_subprocess) already loads this way.
        self._model = _retry_once_with_fresh_hf_client(
            lambda: VoxCPM.from_pretrained(
                checkpoint, load_denoiser=False, optimize=False
            ),
            "VoxCPM2",
        )

    def generate(self, text, **kw) -> torch.Tensor:
        self._check_language(kw.get("language"))
        self._ensure_loaded()
        import numpy as np

        from engines.voxcpm2_subprocess.main import generation_kwargs

        prepare_voxcpm_reference(kw)
        wav = self._model.generate(**generation_kwargs(text, **kw))
        return self._finalize(wav)

    def _finalize(self, wav) -> torch.Tensor:
        """Normalize model output to a (1, n) float tensor and apply the
        trailing-silence guard.

        The guard is a SILENCE trim only: generations often end with a long
        near-silent tail, which this cuts (keeping a short ~0.3 s natural
        tail). It deliberately does NOT attempt to detect or judge trailing
        *content* — an output that ends in audible audio, wanted or not,
        passes through unchanged, as does any output without a silent tail.
        """
        import numpy as np
        from services.audio_dsp import trim_trailing_silence

        if isinstance(wav, np.ndarray):
            wav = torch.from_numpy(wav).float()
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        return trim_trailing_silence(wav, self.sample_rate)


# ── MOSS-TTS-Nano adapter (tiny, CPU-friendly, 20 langs) ────────────────────


# ── MOSS-TTS-Nano entry-point resolution (#1287) ────────────────────────────
# The upstream repo is installed straight from git (`pip install -e .`) with no
# pinned release, and the class it exports has changed. Rather than hard-import
# one name and fail at generate time, resolve among the names it has used and
# report honestly when none is present.
_MOSS_CLASS_NAMES = ("MossTTSNano", "MOSSTTSNano", "MossTTS", "MossTTSNanoForCausalLM")


def _moss_model_class(module):
    """The first known MOSS model class on ``module``, or None."""
    for name in _MOSS_CLASS_NAMES:
        cls = getattr(module, name, None)
        if cls is not None and hasattr(cls, "from_pretrained"):
            return cls
    return None


def _moss_candidate_exports(module):
    """Public names on ``module`` that look like a model class — so the error
    can say what IS there instead of only what is missing."""
    return [
        n
        for n in dir(module)
        if not n.startswith("_")
        and hasattr(getattr(module, n, None), "from_pretrained")
    ]


class MossTTSNanoBackend(TTSBackend):
    """OpenMOSS MOSS-TTS-Nano-100M — the low-resource / broad-language pick.

    100M-param autoregressive codec-LM. Runs realtime on a 4-core CPU (no GPU
    required), native 48 kHz stereo output, 20 languages, Apache-2.0. Fills
    two gaps in the existing lineup: the "runs on a fanless laptop" tier and
    the Arabic/Hebrew/Persian/Korean/Turkish coverage that OmniVoice's
    zero-shot does but VoxCPM2 + XTTS lean against.

    Ships as a scaffold — `is_available()` reports the missing install so the
    Settings picker gates the engine cleanly until the user opts in.
    """

    id = "moss-tts-nano"
    honours_speed = False
    display_name = "MOSS-TTS-Nano (20 langs, CPU realtime, 48 kHz)"
    supports_voice_design = False  # strictly reference-cloning
    # generate() forwards text + prompt_audio_path only (#3654).
    supports_num_step = False
    supports_guidance_scale = False
    gpu_compat = ("cuda", "rocm", "cpu")

    def __init__(self):
        self._model = None
        self._tokenizer = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # Package isn't on PyPI — users install from the MOSS repo
        # (`pip install -e` of github.com/OpenMOSS/MOSS-TTS-Nano) or we load
        # the HF weights with `trust_remote_code=True`.
        try:
            import transformers  # noqa: F401
        except ImportError:
            return False, "transformers not installed"
        try:
            # MOSS ships its own package alongside the HF weights.
            import moss_tts_nano  # noqa: F401
        except ImportError:
            return False, (
                "moss_tts_nano package not installed. Install from "
                "https://github.com/OpenMOSS/MOSS-TTS-Nano "
                "(`pip install -e .`), then set OMNIVOICE_TTS_BACKEND=moss-tts-nano."
            )
        # Importing the MODULE is not enough (#1287). The user had the package
        # installed, so this reported "ready", they switched engine, and the
        # first generate died with `cannot import name 'MossTTSNano'` — the
        # upstream repo is unpinned and moves. An availability check that does
        # not verify the API it will actually call is a check that lies.
        if _moss_model_class(moss_tts_nano) is None:
            exported = ", ".join(_moss_candidate_exports(moss_tts_nano)) or "no model class"
            return False, (
                "moss_tts_nano is installed but does not expose a usable model "
                f"class (found: {exported}). MOSS-TTS-Nano is unpinned upstream and "
                "its entry point has changed before — pull the latest "
                "github.com/OpenMOSS/MOSS-TTS-Nano and re-run `pip install -e .`, "
                "or open an issue with the version you have so the name can be added."
            )
        return True, "ready"

    _DEFAULT_SAMPLE_RATE = 48000

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE  # native stereo 48 kHz

    catalogue_language_codes = (
        "zh", "en", "de", "es", "fr", "ja", "it", "he", "ko", "ru",
        "fa", "ar", "pl", "pt", "cs", "da", "sv", "hu", "el", "tr",
    )

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def _ensure_loaded(self):
        if self._model is not None:
            return
        ok, msg = self.is_available()
        if not ok:
            raise RuntimeError(f"MOSS-TTS-Nano unavailable: {msg}")
        import moss_tts_nano  # type: ignore[import-not-found]

        model_cls = _moss_model_class(moss_tts_nano)
        if model_cls is None:  # pragma: no cover - is_available() gates this
            raise RuntimeError(
                "moss_tts_nano exposes no usable model class; see Model Catalogue"
            )
        from engines.moss_tts_nano_subprocess import checkpoint_for_engine

        checkpoint = checkpoint_for_engine()
        from core.scrub import scrub_text

        logger.info("Loading MOSS-TTS-Nano from %s", scrub_text(checkpoint))  # may be a folder
        self._model = _retry_once_with_fresh_hf_client(
            lambda: model_cls.from_pretrained(checkpoint, trust_remote_code=True),
            "MOSS-TTS-Nano",
        )

    def generate(self, text, **kw) -> torch.Tensor:
        self._check_language(kw.get("language"))
        self._ensure_loaded()
        import numpy as np
        ref_audio = kw.get("ref_audio")
        # MOSS is strictly reference-cloning: no instruct / speaker_id / speed.
        # We downgrade gracefully — extras are silently ignored so the common
        # call-site doesn't need to know which engine it's talking to.
        wav = self._model.generate(
            text=text,
            prompt_audio_path=ref_audio,
        )
        if isinstance(wav, np.ndarray):
            wav = torch.from_numpy(wav).float()
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        elif wav.ndim == 2 and wav.shape[0] > 1:
            # Model emits stereo; downmix to mono for the dub mixer (which
            # treats TTS output as mono per segment). Cheap mean-channel mix.
            wav = wav.mean(dim=0, keepdim=True)
        return wav


class Caramel2Backend(TTSBackend):
    """Cloudy's two English presets, with local MLX or PyTorch inference."""

    id = "caramel-2"
    display_name = "Caramel-2"
    gpu_self_test_policy = "forceable"  # model_manager.get_best_device()
    gpu_compat = ("cuda", "rocm", "mps", "cpu")
    supports_cloning = False
    supports_voice_design = False
    supports_num_step = True
    num_step_range = (2, 64)
    inline_tags = ("<p:200>", "<p:500>", "<p:900>")
    emotion_presets = ("normal", "thinking", "happy", "excited", "serious", "shout")
    supports_guidance_scale = False
    supports_generation_seed = True
    PRESET_VOICES = ["caramel-2-female", "caramel-2-male"]
    DEFAULT_VOICE = PRESET_VOICES[0]
    catalogue_language_codes = ("en",)
    _DEFAULT_SAMPLE_RATE = 48000

    def __init__(self):
        self._model = None
        self._generation_lock = threading.RLock()

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        from importlib.util import find_spec

        for package in ("safetensors", "tokenizers", "scipy"):
            if find_spec(package) is None:
                return False, f"Missing package: {package}"
        return True, "ready"

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def _ensure_loaded(self):
        # The GPU gateway may prewarm independently of generate/stream_audio.
        with engine_in_use(self, yield_to_native=True), self._generation_lock:
            self._load_locked()

    @staticmethod
    def _check_cancelled():
        from services.inference_cancellation import current_cancellation

        scope = current_cancellation()
        if scope is not None and scope.cancelled.is_set():
            raise RuntimeError("Caramel-2 inference cancelled")

    def _load_locked(self):
        self._check_cancelled()
        if self._model is not None:
            return
        from pathlib import Path

        required = ("config.json", "tokenizer.json", "model.safetensors",
                    "voices.safetensors", "vocoder.safetensors")
        root = Path(_installed_tts_snapshot("naklecha/caramel-2", required))
        if not all((root / name).is_file() for name in required):
            raise RuntimeError("Incomplete Caramel-2 download. Repair it in the Model Catalogue.")

        from services.caramel2 import CaramelEngine
        from services.model_manager import get_best_device

        device = str(get_best_device())
        if device == "mps":
            from core.device_caps import mlx_supported

            if mlx_supported()[0]:
                try:
                    from services.caramel2 import MetalWorker
                    from services.caramel2.mlx_engine import CaramelEngine as MLXEngine
                    from services.model_manager import bound_mlx_cache

                    bound_mlx_cache()
                    self._model = MetalWorker(MLXEngine, root)
                    return
                except (ImportError, OSError, RuntimeError) as exc:
                    self._check_cancelled()
                    logger.warning("Caramel-2 MLX unavailable (%s), using PyTorch MPS", type(exc).__name__)
        if device not in ("cuda", "mps"):
            device = "cpu"
        dtype = "bf16" if device == "cuda" and torch.cuda.is_bf16_supported() else "fp32"
        self._model = CaramelEngine(root, device=device, dtype_name=dtype)

    @classmethod
    def _inputs(cls, text, kw):
        import textwrap
        from services.caramel2 import PAUSE_RE

        if not any(c.isalnum() for c in PAUSE_RE.sub("", text)):
            raise TTSInputError("Caramel-2 requires at least one word.")
        voice = kw.get("voice") or cls.DEFAULT_VOICE
        if voice not in cls.PRESET_VOICES or kw.get("ref_audio") is not None or kw.get("ref_text"):
            raise TTSInputError("Caramel-2 requires a built-in preset voice.")
        seed = kw.get("seed")
        tone = kw.get("tone", "normal")
        if tone not in cls.emotion_presets:
            raise TTSInputError(f"Unknown Caramel-2 tone: {tone}")
        # Keep a pause attached to surrounding words atomic at chunk boundaries.
        spaced = " ".join(PAUSE_RE.sub(r" \1 ", text).split())
        chunks = textwrap.wrap(spaced, width=240, break_on_hyphens=False)
        return chunks, voice, 697 if seed is None else seed, tone

    def can_stream(self, **kw):
        return kw.get("speed", 1.0) == 1.0

    def stream_audio(self, text, **kw):
        self._check_language(kw.get("language"))
        chunks, voice, seed, tone = self._inputs(text, kw)
        steps = kw.get("num_step", 7)
        if steps not in range(2, 65):
            raise TTSInputError("Caramel-2 requires 2 to 64 steps.")
        with self._generation_lock:
            self._load_locked()
            # Keep the same model for the entire stream, even across a manual unload.
            model = self._model
            for chunk in chunks:
                self._check_cancelled()
                for audio in model.stream(chunk, voice, seed, tone, steps):
                    yield torch.from_numpy(audio).view(1, -1)

    def generate(self, text: str, **kw) -> torch.Tensor:
        from services.caramel2 import SCHEDULES

        self._check_language(kw.get("language"))
        chunks, voice, seed, tone = self._inputs(text, kw)
        rate = _speech_rate(kw.get("speed"))
        if not 0.25 <= rate <= 4.0:
            raise TTSInputError("Caramel-2 speed must be between 0.25 and 4.")
        steps = kw.get("num_step", 16)
        best_of = kw.get("best_of", 4)
        schedule = kw.get("schedule", "cosine125_180")
        if schedule not in SCHEDULES or best_of not in range(1, 5) or steps not in range(2, 65):
            raise TTSInputError("Invalid Caramel-2 sampling settings.")
        # Native PCM needs the pool again for its next chunk. Never park a
        # pool worker on the lock held across yields, even after warmup.
        with engine_in_use(self, yield_to_native=True), self._generation_lock:
            self._load_locked()
            audio = []
            for chunk in chunks:
                self._check_cancelled()
                samples = self._model.generate(
                    chunk, voice, seed, steps=steps, style=tone, schedule=schedule, best_of=best_of,
                )
                audio.append(torch.from_numpy(samples))
        return _apply_speed(torch.cat(audio).float().view(1, -1), self.sample_rate, rate)


# ── KittenTTS (lightweight English "Turbo" tier) ────────────────────────────


class KittenTTSBackend(TTSBackend):
    """KittenML/KittenTTS — 25-80 MB ONNX model, 8 preset voices, English only.

    Fills the ElevenLabs-Flash niche: when the caller just needs quick English
    narration (voiceover, demo reads, short phrases) with no reference sample.
    Runs CPU-realtime on any platform — no torch, no CUDA, no mlx. The
    trade-off vs OmniVoice is obvious:
      - No voice cloning (fixed preset voices)
      - English only
      - Much faster + much smaller install

    Preset voice is chosen via `extras["voice"]` (defaults to DEFAULT_VOICE,
    "expr-voice-2-f"). Any
    `ref_audio` / `instruct` / `language` arg is ignored with a log line so
    the common call-site doesn't need to know which engine it's talking to.
    """

    id = "kittentts"
    display_name = "KittenTTS (English, 8 preset voices, CPU realtime)"
    # KittenTTS ships as an ONNX CPU graph; no CUDA/MPS path today.
    gpu_compat = ("cpu",)
    supports_cloning = False  # fixed preset voices only; ref_audio is ignored
    # instruct is ignored too, so a Voice Design take would always be the same
    # preset voice whatever the details or seed (#3413).
    supports_voice_design = False
    # The ONNX graph takes voice/speed only — quality knobs have nowhere to
    # go, so explicit values 400 at /v1/audio/speech (#3654).
    supports_num_step = False
    supports_guidance_scale = False

    PRESET_VOICES = [
        "expr-voice-2-m", "expr-voice-2-f",
        "expr-voice-3-m", "expr-voice-3-f",
        "expr-voice-4-m", "expr-voice-4-f",
        "expr-voice-5-m", "expr-voice-5-f",
    ]
    DEFAULT_VOICE = "expr-voice-2-f"
    # The model's own names for these ids (``voice_aliases`` in its config.json).
    PRESET_VOICE_NAMES = {
        "expr-voice-2-f": "Bella", "expr-voice-2-m": "Jasper",
        "expr-voice-3-f": "Luna", "expr-voice-3-m": "Bruno",
        "expr-voice-4-f": "Rosie", "expr-voice-4-m": "Hugo",
        "expr-voice-5-f": "Kiki", "expr-voice-5-m": "Leo",
    }

    def __init__(self):
        self._model = None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            import kittentts  # noqa: F401
            return True, "ready"
        except ImportError as e:
            return False, f"kittentts not installed: {e}"

    _DEFAULT_SAMPLE_RATE = 24000

    @property
    def sample_rate(self) -> int:
        # KittenTTS emits 24 kHz mono per its ONNX model config.
        return self._DEFAULT_SAMPLE_RATE

    catalogue_language_codes = ("en",)

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def _ensure_loaded(self):
        if self._model is not None:
            return
        from kittentts import KittenTTS
        from core.spoken_text import silence_prints
        from utils.espeak_data import ensure_espeak_data_path
        silence_prints(getattr(KittenTTS, "generate", None))  # prints the whole text
        # #3367: espeak-ng exit(1)s the process when it cannot open its data
        # directory; resolve a path it accepts (or raise) before phonemizer
        # initializes it inside the constructor below.
        ensure_espeak_data_path()
        checkpoint = os.environ.get(
            "OMNIVOICE_KITTENTTS_MODEL", "KittenML/kitten-tts-mini-0.8"
        )
        logger.info("Loading KittenTTS from %s", checkpoint)
        # #880: the first-use load downloads ~80 MB from the HF Hub inside the
        # generate path; if the hub's shared httpx client was closed
        # mid-lifecycle, retry once with a fresh client instead of failing
        # the whole generation.
        self._model = _retry_once_with_fresh_hf_client(
            lambda: KittenTTS(checkpoint), what="KittenTTS"
        )

    # #1173: the shipped ONNX graph's BERT front-end has a hard 512-token
    # positional cap (measured against kitten-tts-mini-0.8; exceeding it
    # aborts inference inside onnxruntime with the opaque
    # "Expand node … invalid expand shape" InvalidArgument). Upstream's
    # chunker caps chunks at 400 *text characters*, but token count is the
    # length of the *phonemized* string — espeak expands digits (and other
    # verbalized tokens) massively, so 110 chars of digits already
    # phonemize to ~1150 tokens. We pre-measure every chunk with the
    # model's own tokenizer and split oversized ones at word boundaries.
    _MAX_ONNX_TOKENS = 512

    def generate(self, text: str, **kw) -> torch.Tensor:
        self._check_language(kw.get("language"))
        import numpy as np
        self._ensure_loaded()

        voice = kw.get("voice") or self.DEFAULT_VOICE
        if voice not in self.PRESET_VOICES:
            logger.info(
                "KittenTTS: unknown voice %r, falling back to %r. Valid: %s",
                voice, self.DEFAULT_VOICE, self.PRESET_VOICES,
            )
            voice = self.DEFAULT_VOICE

        speed = float(kw.get("speed", 1.0))
        wav_np = self._synthesize(text, voice, speed)
        if not isinstance(wav_np, np.ndarray):
            wav_np = np.asarray(wav_np)
        wav = torch.from_numpy(wav_np).float()
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        elif wav.ndim == 2 and wav.shape[0] > 1:
            wav = wav.mean(dim=0, keepdim=True)
        return wav

    # ── #1173 input-shape hardening ────────────────────────────────────────
    #
    # KittenTTS.generate() defaults clean_text=False, so the engine's own
    # number-verbalizing preprocessor never ran through this adapter — and
    # the openai-compat route typically has no `language`, so the app-level
    # normalize_for_tts() skips numbers→words there too. Raw digits then
    # reached espeak, whose verbalization exploded past the ONNX graph's
    # 512-token cap ("invalid expand shape" 500). Empty / unspeakable input
    # crashed differently (np.concatenate on zero chunks). Both classes are
    # handled here, in the adapter, so every route benefits.

    def _synthesize(self, text: str, voice: str, speed: float):
        """Chunk-and-generate with the engine's own cleanup + a token-budget
        preflight per chunk. Falls back to the plain upstream call if the
        kittentts internals this relies on ever change shape."""
        import numpy as np

        onnx = getattr(self._model, "model", None)
        if not (
            onnx is not None
            and callable(getattr(onnx, "generate_single_chunk", None))
            and callable(getattr(onnx, "_prepare_inputs", None))
        ):  # pragma: no cover — future upstream refactor
            return self._model.generate(text, voice=voice, speed=speed,
                                        clean_text=True)

        try:
            from kittentts.onnx_model import chunk_text
        except ImportError:  # pragma: no cover — future upstream refactor
            # Same contract as the attribute guard above: if upstream moves
            # chunk_text, degrade to the plain call instead of a 500.
            return self._model.generate(text, voice=voice, speed=speed,
                                        clean_text=True)

        cleaned = text
        preprocessor = getattr(onnx, "preprocessor", None)
        if callable(preprocessor):
            # The engine's own cleaner (numbers→words etc.) — same pass
            # upstream applies with clean_text=True.
            cleaned = preprocessor(text)

        chunks: list[str] = []
        for chunk in chunk_text(cleaned):
            chunks.extend(self._split_to_token_budget(onnx, chunk, voice, speed))
        if not chunks:
            raise TTSInputError(
                "KittenTTS: the input contains no speakable text (empty or "
                "punctuation-only after cleanup) — send at least one word."
            )
        outs = [onnx.generate_single_chunk(c, voice, speed) for c in chunks]
        return np.concatenate(outs, axis=-1)

    def _split_to_token_budget(self, onnx, chunk: str, voice: str,
                               speed: float) -> list[str]:
        """Split ``chunk`` (at word boundaries, then mid-word as a last
        resort) until each piece phonemizes to ≤ _MAX_ONNX_TOKENS tokens,
        measured with the model's own tokenizer. Never raises — an
        unmeasurable chunk is passed through unchanged."""
        chunk = chunk.strip()
        if not chunk:
            return []
        try:
            n_tokens = onnx._prepare_inputs(chunk, voice, speed)[
                "input_ids"].shape[1]
        except Exception:  # pragma: no cover — measurement is best-effort
            return [chunk]
        if n_tokens <= self._MAX_ONNX_TOKENS:
            return [chunk]
        words = chunk.split()
        if len(words) > 1:
            mid = len(words) // 2
            left, right = " ".join(words[:mid]), " ".join(words[mid:])
        else:
            # Single monster token (e.g. a 500-digit number pre-cleanup) —
            # bisect the raw string; degraded prosody beats an ONNX abort.
            mid = max(1, len(chunk) // 2)
            left, right = chunk[:mid], chunk[mid:]
            if not left or not right:  # 1-char chunk that still overflows
                return [chunk]  # pragma: no cover — impossible in practice
        return (self._split_to_token_budget(onnx, left, voice, speed)
                + self._split_to_token_budget(onnx, right, voice, speed))


# ── MLX-Audio (mac-ARM engine multiplexer) ──────────────────────────────────


# #977: Kokoro's own ALIASES table (mlx_audio.tts.models.kokoro.pipeline) only
# recognizes ISO-ish tokens ("en", "es", "fr-fr", "pt-br", …) — it has no idea
# what a full language name is. OmniVoice's `language` kwarg is normally a
# full display name from electron/src/shared/languages.json (e.g. "Dutch",
# "Spanish"), forwarded verbatim by the frontend and by
# `OmniVoiceBackend.generate()`. Translate the subset Kokoro actually
# supports to the ISO token its own ALIASES expects; a caller that already
# passes an ISO code (or one of Kokoro's own single-letter codes) is
# resolved unchanged by `resolve_kokoro_lang_code()` below.
_KOKORO_ISO_BY_FULL_NAME = {
    "english": "en",
    "british english": "en-gb",
    "spanish": "es",
    "french": "fr",
    "hindi": "hi",
    "italian": "it",
    "portuguese": "pt",
    "japanese": "ja",
    "chinese": "zh",
}


def _kokoro_supported_labels(aliases: dict, lang_codes: dict) -> list[str]:
    """Human labels for every language Kokoro accepts, read from its own tables.

    Derived from the installed package, never from
    ``_KOKORO_ISO_BY_FULL_NAME``: that map exists to translate full names
    *into* Kokoro's codes, and reusing it to describe what Kokoro supports
    understates the model when a newly supported code has no full-name alias.
    Read every installed code so new languages remain visible without changing
    the input-name map.
    """
    labels: dict[str, str] = {}
    # Prefer the full name a caller can actually pass.
    for name, iso in _KOKORO_ISO_BY_FULL_NAME.items():
        code = aliases.get(iso, iso)
        if code in lang_codes:
            labels.setdefault(code, name.title())
    # Then whatever the installed table supports that no full name reaches. Its
    # own description is a display name for some codes ("British English") and
    # an ISO tag for others ("pt-br"); either names the language better than
    # dropping it.
    for code, described in lang_codes.items():
        labels.setdefault(code, str(described))
    return sorted(labels.values())


def resolve_kokoro_lang_code(language: str) -> str:
    """Map a full language name / ISO code to Kokoro's single-letter
    `lang_code`, against the AUTHORITATIVE table read from the installed
    mlx-audio package (never a hardcoded guess — the vendored table is the
    only source of truth and can change across mlx-audio versions).

    Raises ``ValueError`` for anything Kokoro doesn't support, naming what
    it *does* support — instead of forwarding a bogus code into Kokoro's
    `assert lang_code in LANG_CODES`, which crashes with an unreadable
    ``(lang_code, LANG_CODES)`` tuple/dict repr (#977).
    """
    from mlx_audio.tts.models.kokoro.pipeline import ALIASES, LANG_CODES

    from core.language_variants import base_language, split_target

    # Regional variants (#3143): "Portuguese (Portugal)" resolves like its base
    # name, and a region tag Kokoro's own table lacks ("pt-pt") falls back to
    # the base code. Text normalization has already applied the dialect.
    key = str(base_language(language)).strip().lower()
    base, region = split_target(key)
    if region and key not in ALIASES and key not in LANG_CODES:
        key = str(base)
    iso = _KOKORO_ISO_BY_FULL_NAME.get(key, key)
    code = ALIASES.get(iso, iso)
    if code not in LANG_CODES:
        # Labels from newer installed tables must remain selectable even when
        # they have no entry in our compatibility map of full names.
        code = next((candidate for candidate, label in LANG_CODES.items()
                     if str(label).strip().lower() == key), code)
    if code not in LANG_CODES:
        supported = ", ".join(_kokoro_supported_labels(ALIASES, LANG_CODES))
        raise ValueError(
            f"mlx-audio's Kokoro model (mlx-community/Kokoro-82M-bf16) doesn't "
            f"support language={language!r}. Kokoro supports: {supported}. "
            f"Pick one of those, leave language as 'Auto', or switch to a "
            f"multilingual engine (e.g. OmniVoice) for other languages."
        )
    return code


def _harden_mlx_audio_eos_ids() -> None:
    """Accept a single end-of-speech id from transformers 5 tokenizers.

    mlx-audio's ``_eos_ids`` calls ``set(tokenizer.eos_token_ids)``; with
    transformers 5 that attribute is one int, so OuteTTS (and any model using a
    plain Hugging Face tokenizer) fails with "'int' object is not iterable".
    """
    try:
        from mlx_audio.lm import generate as lm_generate
    except ImportError:
        return
    original = getattr(lm_generate, "_eos_ids", None)
    if original is None or getattr(original, "_accepts_int", False):
        return

    def _eos_ids(tokenizer):
        value = getattr(tokenizer, "eos_token_ids", None)
        if isinstance(value, int):
            return {value}
        return original(tokenizer)

    _eos_ids._accepts_int = True
    lm_generate._eos_ids = _eos_ids


#: NLTK data MeloTTS English's g2p_en front end looks up on every call.
_MELOTTS_NLTK_RESOURCES = (
    ("taggers/averaged_perceptron_tagger_eng", "averaged_perceptron_tagger_eng"),
    ("taggers/averaged_perceptron_tagger.zip", "averaged_perceptron_tagger"),
    ("corpora/cmudict.zip", "cmudict"),
)


def _ensure_melotts_text_frontend() -> None:
    """Validate optional text resources locally, before importing g2p_en.

    g2p_en downloads its legacy NLTK tagger and dictionary at import time.
    Check those plus the modern English tagger first; generation must never
    acquire resources behind the user's back.
    """
    import importlib.util
    from pathlib import Path

    if importlib.util.find_spec("g2p_en") is None:
        raise RuntimeError(
            "MeloTTS English needs the optional 'g2p_en' text package. "
            "Pick another MLX-Audio model or install it explicitly into "
            "VoiceStudio's Python environment (uv pip install g2p_en)."
        )
    import nltk
    from core.config import DATA_DIR

    target = Path(DATA_DIR) / "nltk_data"
    if str(target) not in nltk.data.path:
        nltk.data.path.insert(0, str(target))
    for lookup, package in _MELOTTS_NLTK_RESOURCES:
        try:
            nltk.data.find(lookup)
        except LookupError as exc:
            raise RuntimeError(
                f"MeloTTS needs the local NLTK '{package}' data. "
                "Install its resources explicitly in VoiceStudio's Python "
                "environment: python -m nltk.downloader "
                "averaged_perceptron_tagger averaged_perceptron_tagger_eng cmudict. "
                "Generation does not download these resources."
            ) from exc


def _dia_tagged(text: str) -> str:
    """Prefix a single-speaker ``[S1]`` tag unless the text already names speakers."""
    stripped = text.strip()
    return stripped if re.match(r"\[S[12]\]", stripped) else f"[S1] {stripped}"


_HF_REPO_ID = re.compile(r"[A-Za-z0-9][\w.-]*/[\w.-]+\Z")


def _installed_tts_snapshot(repo_id: str, required: tuple[str, ...] = ()) -> str:
    """Local snapshot of an installed TTS model, never downloaded here.

    Handed a repo id, mlx-audio's ``load_model`` calls an online
    ``snapshot_download`` (a repo lookup, then one request per file on hub's
    own thread pool) from inside the GPU-pool worker — the call that parked the
    worker on a lock for the whole load budget, with every later request queued
    behind it (#2700 for OuteTTS's Whisper, #3776 for Kokoro). The Model
    Catalogue installs the weights, so the load resolves them from the cache
    and a missing model fails at once with the step that fixes it.
    """
    from huggingface_hub import snapshot_download
    from services.hf_cache_repair import hf_cache_home
    from services.hf_revisions import installed_revision

    cache_dir = hf_cache_home()
    try:
        revision = installed_revision(repo_id, cache_dir)
    except ValueError:
        revision = None  # A user-chosen repo: whatever the cache's refs/main holds.
    try:
        return snapshot_download(
            repo_id, revision=revision, cache_dir=cache_dir, local_files_only=True,
            **({"allow_patterns": list(required)} if required else {}),
        )
    except Exception as exc:
        raise RuntimeError(
            f"The TTS model \"{repo_id}\" is not installed (or its download "
            "is incomplete). Install it from the Model Catalogue, then generate again."
        ) from exc


_OUTETTS_CODEC_SAMPLE_RATE = 24000  # mlx-audio's DAC speech codec


def _outetts_reference_array(path: str):
    """Mono float32 ``mx.array`` at the OuteTTS codec rate, as its in-memory branch expects."""
    import mlx.core as mx
    import numpy as np
    from services.audio_io import load_audio
    from mlx_audio.utils import resample_audio

    audio, sample_rate = load_audio(path)
    mono = audio.mean(dim=0).detach().cpu().numpy()
    if sample_rate != _OUTETTS_CODEC_SAMPLE_RATE:
        mono = resample_audio(mono, sample_rate, _OUTETTS_CODEC_SAMPLE_RATE, axis=0)
    return mx.array(np.asarray(mono, dtype=np.float32))


#: The Whisper checkpoint mlx-audio's OuteTTS transcribes a reference with.
_OUTETTS_WHISPER_REPO = "mlx-community/whisper-large-v3-turbo-asr-fp16"


def _outetts_whisper_dir() -> str:
    """Local snapshot of OuteTTS's speaker-building Whisper, never downloaded here.

    mlx-audio resolves it with ``snapshot_download`` from inside the GPU-pool
    worker, where the download deadlocked for the full 300 s watchdog (#2700).
    Generation must not fetch models anyway, so a missing checkpoint fails
    fast and names the catalogue entry that installs it.
    """
    from huggingface_hub import snapshot_download
    from services.hf_revisions import revision_for

    try:
        return snapshot_download(
            _OUTETTS_WHISPER_REPO,
            revision=revision_for(_OUTETTS_WHISPER_REPO),
            local_files_only=True,
        )
    except Exception as exc:
        raise RuntimeError(
            "OuteTTS voice cloning needs its Whisper model to read the reference "
            f"clip. Install \"{_OUTETTS_WHISPER_REPO}\" from the Model Catalogue, "
            "then generate again."
        ) from exc


def _outetts_speaker_dir() -> str:
    from core.config import DATA_DIR

    return os.path.join(DATA_DIR, "outetts_speakers")


_outetts_speaker_lock = threading.Lock()


def _outetts_speaker_file(ref_audio: str) -> str:
    """Path to an OuteTTS speaker profile for ``ref_audio``, built at most once.

    The profile is keyed by the clip's path, size and mtime, so later
    generations skip reloading Whisper and re-encoding the clip, and mlx-audio
    no longer writes a fresh ``outetts_<uuid>.json`` on every call.
    """
    import hashlib

    try:
        st = os.stat(ref_audio)
    except OSError as e:
        raise reference_error("The reference audio file is missing or unreadable.", e) from e
    digest = hashlib.sha256(
        f"{os.path.abspath(ref_audio)}|{st.st_size}|{st.st_mtime_ns}".encode()
    ).hexdigest()[:32]
    path = os.path.join(_outetts_speaker_dir(), f"{digest}.json")
    if os.path.isfile(path):
        return path
    # One build per clip at a time (parallel GPU workers can ask for the same
    # clip), each writing its own temporary file so a replace never races.
    with _outetts_speaker_lock:
        if os.path.isfile(path):
            return path
        whisper_dir = _outetts_whisper_dir()
        from mlx_audio.tts.models.outetts.audio_processor import AudioProcessor

        processor = AudioProcessor()
        speaker = processor.create_speaker_from_whisper(
            _outetts_reference_array(ref_audio), whisper_model=whisper_dir,
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            processor.save_speaker(speaker, tmp)
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                os.remove(tmp)
    return path


class MLXAudioBackend(TTSBackend):
    """Blaizzy/mlx-audio — Apple-Silicon-only wrapper over 14+ TTS engines
    (Kokoro, CSM, Dia, Qwen3-TTS, Chatterbox, MeloTTS, OuteTTS, Spark,
    Higgs-Audio, Voxtral, LongCat-AudioDiT, KugelAudio, MingOmni, Soprano).

    Exposed as a single backend with a `model_id` selector so the Settings
    UI can surface an engine picker within one adapter. The user switches
    models by setting `OMNIVOICE_MLX_AUDIO_MODEL` or picking from the UI —
    no code change per engine. Default is Kokoro (82M, multilingual, small).

    Availability: requires mlx (Apple Silicon only). Skipped entirely on
    Linux/Windows/mac-Intel; the dep is platform-gated in pyproject.toml.
    """

    id = "mlx-audio"
    display_name = "MLX-Audio (mac-ARM, 14+ engines: Kokoro, CSM, Dia, Qwen3, …)"
    # mlx is Apple-Silicon-only; CPU is the practical fallback when the
    # mlx framework is installed but the user lacks an Apple GPU.
    gpu_compat = ("mps", "cpu")
    # generate() seeds mlx's RNG from the request's seed.
    supports_generation_seed = True
    # voxcpm2: mlx-audio's VoxCPM2.generate takes ref_audio on its own
    # (reference-cloning mode, no transcript), verified against mlx-audio 0.5.
    # outetts: generate() turns the reference into a speaker file (#2700);
    # dia: its generate() loads ref_audio from a path (the transcript is
    # speaker-tagged above). chatterbox is NOT listed: mlx-audio treats a
    # str ref_audio as an array, so a saved clip path cannot clone there.
    cloning_model_keys = ("csm", "qwen3-tts-base", "voxcpm2", "outetts", "dia")

    @classmethod
    def cloning_model_labels(cls) -> tuple[str, ...]:
        labels = _MLX_AUDIO_MODEL_LABELS
        return tuple(labels.get(model_key, model_key) for model_key in cls.cloning_model_keys)

    # A curated subset surfaced by default — the full mlx-audio roster is
    # larger but these cover the useful tiers: small multilingual (Kokoro),
    # voice-clone (CSM), voice-design (Qwen3), European (Kugel), lightweight
    # VITS (MeloTTS). Users can point at any HF repo via OMNIVOICE_MLX_AUDIO_MODEL.
    CURATED_MODELS = {
        "kokoro":      "mlx-community/Kokoro-82M-bf16",
        "csm":         "mlx-community/csm-1b-8bit",
        "qwen3-tts":   "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit",
        "qwen3-tts-base": "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit",
        "dia":         "mlx-community/Dia-1.6B",
        "chatterbox":  "mlx-community/Chatterbox-TTS-4bit",
        "melotts":     "mlx-community/MeloTTS-English-v3-MLX",
        "outetts":     "mlx-community/Llama-OuteTTS-1.0-1B-4bit",
        "voxcpm2":     "mlx-community/VoxCPM2-8bit",
    }
    DEFAULT_MODEL_KEY = "kokoro"

    # Models whose finished output is above the shared 24 kHz. As in the other
    # VoxCPM2 engines, it skips the mastering chain, which would only colour it.
    STUDIO_RATES = {"voxcpm2": 48000}

    # Languages each curated model is documented to speak, as ISO 639-1 codes.
    # Drives both the language picker and the synthesis guard, so neither can
    # offer a language the model cannot say. Custom repos stay open-ended.
    # Sources (model cards, checked 2026-09-29):
    #   kokoro      huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md
    #   csm         huggingface.co/sesame/csm-1b ("some capacity for non-English
    #               ... likely won't do well")
    #   qwen3-tts   huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign (10 languages)
    #   dia         huggingface.co/nari-labs/Dia-1.6B ("only supports English")
    #   chatterbox  huggingface.co/ResembleAI/chatterbox (base model; Multilingual
    #               is a separate checkpoint)
    #   melotts     huggingface.co/mlx-community/MeloTTS-English-v3-MLX
    #   outetts     huggingface.co/OuteAI/Llama-OuteTTS-1.0-1B (high + moderate
    #               training-data tiers)
    #   voxcpm2     huggingface.co/mlx-community/VoxCPM2-8bit (30 languages,
    #               the same set as VoxCPM2Backend)
    CURATED_MODEL_LANGUAGES: dict[str, tuple[str, ...]] = {
        "kokoro": ("en", "es", "fr", "hi", "it", "pt", "ja", "zh"),
        "csm": ("en",),
        "qwen3-tts": ("zh", "en", "ja", "ko", "de", "fr", "ru", "pt", "es", "it"),
        "qwen3-tts-base": ("zh", "en", "ja", "ko", "de", "fr", "ru", "pt", "es", "it"),
        "dia": ("en",),
        "chatterbox": ("en",),
        "melotts": ("en",),
        "outetts": (
            "en", "ar", "zh", "nl", "fr", "de", "it", "ja", "ko", "lt", "ru", "es",
            "pt", "be", "bn", "ka", "hu", "lv", "fa", "pl", "sw", "ta", "uk",
        ),
        "voxcpm2": (
            "ar", "my", "zh", "da", "nl", "en", "fi", "fr", "de", "el",
            "he", "hi", "id", "it", "ja", "km", "ko", "lo", "ms", "no",
            "pl", "pt", "ru", "es", "sw", "sv", "tl", "th", "tr", "vi",
        ),
    }

    # Kokoro preset voices (#3802). These are the 54 voice packs shipped by
    # hexgrad/Kokoro-82M (``voices/*.pt``), the default curated model above;
    # each id is "<lang><gender>_<name>" where the first letter is Kokoro's
    # own lang_code (a=American English, b=British, e=Spanish, f=French,
    # h=Hindi, i=Italian, j=Japanese, p=Portuguese, z=Chinese).
    # Declaring them is what makes /engines list them and /generate keep a
    # chosen preset_voice instead of dropping it ("engine has no presets:
    # ignore"). Without them Kokoro always fell back to af_heart, so
    # Portuguese text was spoken with an American-English voice. Other
    # curated models have no preset voices; a pick is only meaningful
    # while Kokoro is the active model, and the other pipelines ignore a
    # `voice` kwarg they do not use.
    PRESET_VOICES = [
        "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica",
        "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky",
        "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael",
        "am_onyx", "am_puck", "am_santa",
        "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
        "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
        "ef_dora", "em_alex", "em_santa",
        "ff_siwis",
        "hf_alpha", "hf_beta", "hm_omega", "hm_psi",
        "if_sara", "im_nicola",
        "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo",
        "pf_dora", "pm_alex", "pm_santa",
        "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi",
        "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
    ]
    DEFAULT_VOICE = "af_heart"

    # One Kokoro voice per language, used when the caller picks no preset
    # (#3802): Portuguese text defaults to pf_dora instead of af_heart.
    # Keyed by the single-letter lang_code resolve_kokoro_lang_code()
    # returns, so a voice id always starts with its language's letter.
    KOKORO_DEFAULT_VOICE_BY_LANG_CODE = {
        "a": "af_heart", "b": "bf_alice", "e": "ef_dora", "f": "ff_siwis",
        "h": "hf_alpha", "i": "if_sara", "j": "jf_alpha", "p": "pf_dora",
        "z": "zf_xiaobei",
    }

    def __init__(self):
        self._generation_lock = threading.Lock()
        self._model = None
        # Env var > persisted UI choice (#981 — Model Catalogue curated-
        # model picker) > default. Mirrors active_backend_id()'s resolution
        # order exactly so power-users can still pin a model without the UI
        # silently undoing it.
        self._model_id = self.configured_identity()
        # Fixed with the model id, so a running job never changes rate.
        self._sr = self.rate_for(self._model_id)
        self.applies_own_mastering = self._sr != self.rate_for("")

    @classmethod
    def rate_for(cls, model_id: str) -> int:
        """The rate this adapter returns for ``model_id``; most models are 24 kHz mono."""
        return cls.STUDIO_RATES.get(cls.curated_key_for(model_id) or "", 24000)

    @classmethod
    def configured_identity(cls) -> str:
        from core import prefs
        from services.local_model_paths import get as local_model_path
        key = prefs.resolve(
            "mlx_audio_model_id",
            env="OMNIVOICE_MLX_AUDIO_MODEL",
            default=cls.DEFAULT_MODEL_KEY,
        )
        # Accept either a curated key ("kokoro") or a full HF repo id
        # ("mlx-community/Kokoro-82M-bf16") — flexibility for power users.
        # An explicit environment override remains authoritative. Otherwise a
        # validated local folder wins over the curated HF repo selection.
        if not os.environ.get("OMNIVOICE_MLX_AUDIO_MODEL"):
            local = local_model_path("tts", "mlx-audio")
            if local:
                # Return the saved identity unvalidated: /engines builds the
                # backend to read capabilities, and a folder that vanished must
                # not turn that listing into an error that hides the controls
                # to clear it. _ensure_loaded validates before loading.
                return local
        return cls.CURATED_MODELS.get(key, key)

    def built_identity(self) -> Optional[str]:
        return self._model_id

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # #390: gate on the shared platform check FIRST, before importing the
        # package. A stray mlx-audio wheel on Linux/Windows/mac-Intel must never
        # report available (and must never advertise a usable `mps` route).
        from core.device_caps import mlx_supported
        ok, why = mlx_supported()
        if not ok:
            return False, why
        try:
            import mlx_audio  # noqa: F401
            return True, "ready"
        # OSError/RuntimeError too: in a PyInstaller bundle mlx's native
        # dylib/metallib can fail to load even when the package imports —
        # report unavailable instead of crashing the registry scan (Wave 4.4).
        except (ImportError, OSError, RuntimeError) as e:
            return False, (
                f"mlx-audio unavailable: {e}. "
                "This backend is Apple Silicon only — available on mac-ARM dev "
                "installs; not shipped on Linux/Windows/mac-Intel."
            )

    @property
    def sample_rate(self) -> int:
        return self._sr

    def model_identity(self) -> Optional[str]:
        return self._model_id

    def _curated_key(self) -> Optional[str]:
        return self.curated_key_for(self._model_id)

    @classmethod
    def curated_key_for(cls, model_id: str) -> Optional[str]:
        key = next(
            (key for key, repo in cls.CURATED_MODELS.items() if repo == model_id), None
        )
        if key or not model_id or not os.path.isabs(model_id):
            return key
        import json
        from pathlib import Path

        try:
            config = json.loads((Path(model_id) / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(config, dict) and config.get("model_type") == "kokoro":
            return "kokoro"
        if isinstance(config, dict) and config.get("model_type") == "voxcpm2":
            return "voxcpm2"
        if isinstance(config, dict) and config.get("model_type") == "qwen3_tts":
            if config.get("tts_model_type") == "base":
                return "qwen3-tts-base"
            if config.get("tts_model_type") == "voice_design":
                return "qwen3-tts"
        return None

    #: Kokoro mixes voices named together: "af_heart,af_bella".
    blends_voices = True

    def active_preset_voices(self) -> list[str]:
        """Preset voices of the selected model: only Kokoro ships voice packs.

        ``PRESET_VOICES`` is the Kokoro roster; every other model ignores a
        ``voice`` kwarg, so offering the roster there picks nothing (#4344).
        """
        return list(self.PRESET_VOICES) if self._curated_key() == "kokoro" else []

    def _check_language(self, language: object) -> Optional[str]:
        # Kokoro's installed tables are authoritative and accept labels such
        # as "British English" that the generic ISO check would reject.
        if self._curated_key() == "kokoro":
            if isinstance(language, str) and language.strip() and language.strip().lower() != "auto":
                resolve_kokoro_lang_code(language)
            return None
        return super()._check_language(language)

    @property
    def supported_languages(self) -> list[str]:
        # Per curated model; an arbitrary HF repo has no declared set.
        declared = self.CURATED_MODEL_LANGUAGES.get(self._curated_key() or "")
        return list(declared) if declared else ["multi"]

    @property
    def supports_cloning(self) -> bool:
        """Only curated or positively identified reference-capable models clone."""
        return self._curated_key() in self.cloning_model_keys

    def _ensure_loaded(self):
        if self._model is not None:
            return
        from services.local_model_paths import (
            get as local_model_path, loading_fingerprint, note_loaded, validate,
        )
        local_fingerprint = None
        if (not os.environ.get("OMNIVOICE_MLX_AUDIO_MODEL", "").strip()
                and self._model_id
                and self._model_id == local_model_path("tts", "mlx-audio")):
            validate("tts", "mlx-audio", self._model_id)
            local_fingerprint = loading_fingerprint(self._model_id)
        if self._curated_key() == "melotts":
            _ensure_melotts_text_frontend()
        elif self._curated_key() == "kokoro":
            # #3367: Kokoro's misaki G2P falls back to espeak-ng, which
            # exit(1)s on an unreadable data path.
            from utils.espeak_data import ensure_espeak_data_path
            ensure_espeak_data_path()
        from mlx_audio.tts.utils import load_model
        from services.model_manager import bound_mlx_cache

        bound_mlx_cache()
        _harden_mlx_audio_eos_ids()
        target = self._model_id
        load_kwargs = {}
        is_repo = bool(
            isinstance(target, str) and _HF_REPO_ID.match(target)
            and not os.path.exists(target)
        )
        if is_repo:
            # #3776: load from the installed snapshot, not the repo id.
            # model_name_parts keeps mlx-audio's model-type detection on the
            # repo name, exactly as when it was handed the id.
            from pathlib import Path
            from mlx_audio.utils import get_model_name_parts
            load_kwargs["model_name_parts"] = get_model_name_parts(target)
            target = Path(_installed_tts_snapshot(target))
        logger.info("Loading mlx-audio model %s", self._model_id)
        model = load_model(target, **load_kwargs)
        if is_repo and self._curated_key() == "kokoro" and getattr(model, "repo_id", "") is None:
            # Kokoro otherwise looks its voices up in prince-canuma/Kokoro-82M,
            # a repo the catalogue never installs, and downloads them inside
            # this worker; the installed model ships the same voices/ folder.
            model.repo_id = self._model_id
        self._model = model
        if local_fingerprint is not None:
            note_loaded("tts", "mlx-audio", self._model_id, local_fingerprint)

    def _is_voice_design(self) -> bool:
        """Whether the loaded model builds a voice from a text description.

        Asks the model's own config — `tts_model_type`, the exact field
        mlx-audio branches on — so this cannot drift from the library's own
        behaviour. Falls back to the model id, which carries `VoiceDesign` by
        naming convention, when a config doesn't expose the field.
        """
        kind = getattr(getattr(self._model, "config", None), "tts_model_type", None)
        if kind:
            return kind == "voice_design"
        return "voicedesign" in (self._model_id or "").lower()

    def can_stream(self, **kw):
        return self._curated_key() == "qwen3-tts-base" and kw.get("speed", 1.0) == 1.0

    def stream_audio(self, text, **kw):
        import numpy as np
        from contextlib import closing

        with closing(self._generate_results(text, streaming=True, **kw)) as results:
            for result in results:
                if result.sample_rate != self.sample_rate:
                    raise RuntimeError(f"Unexpected Qwen sample rate {result.sample_rate}")
                audio = np.asarray(result.audio, dtype=np.float32).copy()
                if audio.size:
                    yield torch.from_numpy(audio).reshape(1, -1)

    def _generate_results(self, text: str, *, streaming=False, **kw):
        # setdefault: instances built without __init__ (tests, subclasses) still get a lock.
        lock = self.__dict__.setdefault("_generation_lock", threading.Lock())
        if not lock.acquire(blocking=False):
            from services.model_manager import GpuPoolBusyError

            raise GpuPoolBusyError("MLX-Audio is already generating speech.", retry_after=1)
        try:
            yield from self._generate_results_unlocked(text, streaming=streaming, **kw)
        finally:
            lock.release()

    def _generate_results_unlocked(self, text: str, *, streaming=False, **kw):
        self._ensure_loaded()

        voice     = kw.get("voice")
        ref_audio = kw.get("ref_audio")
        ref_text  = kw.get("ref_text")
        language  = kw.get("language")
        instruct  = kw.get("instruct")
        speed     = float(kw.get("speed", 1.0))

        # mlx-audio's generate(...) returns an iterator of result objects,
        # each with a .audio attribute. Different engines accept different
        # kwargs (voice for Kokoro, ref_audio for CSM, instruct for Qwen3).
        kwargs = {"text": text, "speed": speed}
        if voice:     kwargs["voice"] = voice
        if ref_audio: kwargs["ref_audio"] = ref_audio
        if self._curated_key() == "melotts":
            _ensure_melotts_text_frontend()
        if self._curated_key() == "dia":
            # Dia is trained on speaker-tagged dialogue (huggingface.co/nari-labs/
            # Dia-1.6B). Untagged text runs to the full audio length instead of
            # stopping, which blew through the generation time limit.
            kwargs["text"] = text = _dia_tagged(text)
            if ref_text:
                ref_text = _dia_tagged(ref_text)
        if ref_audio and isinstance(ref_audio, str) and self._curated_key() == "outetts":
            # mlx-audio's OuteTTS only defines its Whisper input on the
            # in-memory branch, so a file path fails with UnboundLocalError
            # ('resampled_audio'). It would also download Whisper inside the
            # GPU worker and hang there (#2700). Build the speaker ourselves
            # from the local checkpoint and hand mlx-audio the saved profile.
            kwargs.pop("ref_audio")
            kwargs["voice"] = _outetts_speaker_file(ref_audio)
        # The comment above claimed instruct was passed "for Qwen3"; it never
        # was. The curated `qwen3-tts` model IS the VoiceDesign variant, which
        # mlx-audio refuses to run without one — so the engine was unusable no
        # matter what the user typed, and the reported failure was a bare
        # 400 quoting a library message (#1405).
        if self._curated_key() == "qwen3-tts-base":
            if not ref_audio:
                raise TTSInputError("Qwen3-TTS Base needs a saved voice with reference audio.")
            if getattr(getattr(self._model, "config", None), "tts_model_type", None) != "base":
                raise ValueError("Select a Qwen3-TTS Base checkpoint for voice cloning.")
        elif instruct:
            kwargs["instruct"] = instruct
        elif self._is_voice_design():
            raise ValueError(
                "This model builds a voice from a written description, so it "
                "needs one — for example \"a warm, low-pitched British "
                "narrator\". Pick a designed voice (those carry a "
                "description), or choose a cloning model and supply a "
                "reference clip instead."
            )
        # CSM (sesame.py) only builds its cloning context when BOTH ref_audio
        # AND ref_text are present — with ref_text missing, its context list
        # stays empty and indexing into it raises an opaque
        # "IndexError: list index out of range" deep inside mlx-audio,
        # instead of ever attempting the clone. Community-diagnosed (#1012).
        # VoxCPM2 clones from the clip alone; a transcript would only add an
        # ASR pass.
        needs_transcript = self._curated_key() != "voxcpm2"
        if ref_audio and needs_transcript:
            ref_text = required_reference_transcript(ref_audio, ref_text)
        if ref_audio and ref_text and needs_transcript: kwargs["ref_text"] = ref_text
        if language and language.strip() and language.strip().lower() != "auto":
            if self._model_id == self.CURATED_MODELS.get("kokoro"):
                # Kokoro's vendored pipeline hard-asserts `lang_code` against
                # its own single-letter table — a bogus code crashes with an
                # unreadable AssertionError instead of failing cleanly
                # (#977). Resolve against the authoritative installed table
                # instead of guessing via `language[:2]`.
                kwargs["lang_code"] = resolve_kokoro_lang_code(language)
                if not voice:
                    # No preset picked: speak with a voice of the requested
                    # language instead of Kokoro's American-English default
                    # (#3802). An explicit preset_voice always wins.
                    kwargs["voice"] = self.KOKORO_DEFAULT_VOICE_BY_LANG_CODE.get(
                        kwargs["lang_code"], self.DEFAULT_VOICE
                    )
            else:
                # `lang_code`-as-2-letter-truncation is Kokoro's own
                # convention, not mlx-audio's in general — other curated
                # models either ignore unrecognized kwargs (CSM/Dia/OuteTTS
                # accept **kwargs and drop it) or expect something else
                # entirely (Qwen3-TTS's own docstring: "lang_code: Language
                # code (auto, chinese, english, etc.)" — a full name, not a
                # 2-letter code). Kokoro's strict validation doesn't apply to
                # them. Curated models are checked against their documented
                # set instead of silently speaking a language they don't know.
                # The checked code is what the curated model declares
                # ("Standard Arabic" -> "ar", #3816); open sets keep the
                # request's own code.
                code = self._check_language(language) or self._normalize_language_code(language)
                if self._curated_key() in {"qwen3-tts", "qwen3-tts-base"}:
                    # mlx-audio Qwen's codec_language_id uses full names.
                    qwen_languages = {
                        "zh": "chinese", "en": "english", "ja": "japanese",
                        "ko": "korean", "de": "german", "fr": "french",
                        "ru": "russian", "pt": "portuguese", "es": "spanish",
                        "it": "italian",
                    }
                    mapped_language = qwen_languages.get(code)
                    if mapped_language is not None:
                        kwargs["lang_code"] = mapped_language
                elif code is not None:
                    kwargs["lang_code"] = code

        if (
            "lang_code" not in kwargs
            and voice
            and self._model_id == self.CURATED_MODELS.get("kokoro")
            and voice[:1] in self.KOKORO_DEFAULT_VOICE_BY_LANG_CODE
        ):
            # Language Auto with a preset like "pf_dora": Kokoro's first letter
            # is the voice's language, so derive lang_code from it instead of
            # phonemizing Portuguese text as American English.
            kwargs["lang_code"] = voice[0]

        # mlx samples from its own RNG, which torch.manual_seed never touches,
        # so a new seed would otherwise give the same take (#3413).
        seed = kw.get("seed")
        if seed is not None:
            import mlx.core as mx

            mx.random.seed(int(seed))

        # Filter only keywords the signature proves unsupported. A TypeError
        # from generation (including iterator consumption) is a model failure,
        # not a reason to rerun synthesis without the requested voice context.
        generate = self._model.generate
        try:
            params = inspect.signature(generate).parameters
        except (TypeError, ValueError):
            pass  # Unknown signature: invoke unchanged and let errors propagate.
        else:
            if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                kwargs = {
                    key: value for key, value in kwargs.items()
                    if key in params and params[key].kind in (
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    )
                }

        if streaming:
            kwargs.update(stream=True, streaming_interval=0.48)
        yield from generate(**kwargs)

    def generate(self, text: str, **kw) -> torch.Tensor:
        import numpy as np

        def collect(results):
            groups = []
            rate = None
            pending = []

            def flush():
                if not pending:
                    return
                audio = np.concatenate(pending, axis=-1)
                if rate != self.sample_rate:
                    import torchaudio
                    audio = torchaudio.functional.resample(
                        torch.from_numpy(audio), rate, self.sample_rate,
                    ).numpy()
                groups.append(audio)
                pending.clear()

            for result in results:
                audio = getattr(result, "audio", result)
                if hasattr(audio, "numpy"):
                    audio = audio.numpy()
                sr = getattr(result, "sample_rate", self.sample_rate)
                if sr != rate:
                    flush()
                    rate = sr
                pending.append(np.asarray(audio, dtype=np.float32))
            flush()
            return groups

        from contextlib import closing

        with closing(self._generate_results(text, **kw)) as results:
            pieces = collect(results)

        if not pieces:
            raise RuntimeError(f"mlx-audio ({self._model_id}) produced no audio")
        wav_np = np.concatenate(pieces, axis=-1)
        wav = torch.from_numpy(wav_np).float()
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        elif wav.ndim == 2 and wav.shape[0] > 1:
            wav = wav.mean(dim=0, keepdim=True)
        return wav


# ── CosyVoice adapter (Alibaba FunAudioLLM, Apache-2.0) ────────────────────


class CosyVoiceBackend(TTSBackend):
    """FunAudioLLM CosyVoice — multilingual zero-shot TTS (9 langs + 18 dialects).

    Supports v1 (300M), v2 (0.5B), and v3 (0.5B, latest). Installation is
    non-trivial (git clone --recursive + SoX) so we ship as an optional
    scaffold: ``is_available()`` reports the missing install cleanly.

    Set ``OMNIVOICE_COSYVOICE_MODEL`` to the pretrained model directory path
    (e.g. ``pretrained_models/Fun-CosyVoice3-0.5B``). The directory must
    contain the CosyVoice checkpoint files.

    Install:
        git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git
        cd CosyVoice && pip install -r requirements.txt
        # Ubuntu: sudo apt-get install sox libsox-dev
        # macOS:  brew install sox
    """

    id = "cosyvoice"
    honours_speed = False  # generate() never reads speed
    display_name = "CosyVoice 3 (9 langs, zero-shot, instruct, Apache-2.0)"
    # prepare_cosyvoice_reference keeps the first _COSYVOICE_REF_MAX_S.
    max_ref_seconds = _COSYVOICE_REF_MAX_S
    ref_strategy = "head"
    # instruct + reference → inference_instruct2 (emotion, dialect, pace).
    instruct_directs_delivery = True
    # The timbre always comes from a reference clip (or a built-in speaker):
    # an instruct only steers delivery, so a text-only design would speak
    # with the bundled female prompt whatever gender it asked for (#4723).
    supports_voice_design = False
    # generate() calls explicit inference_* entry points with no quality
    # knobs in their signatures (#3654).
    supports_num_step = False
    supports_guidance_scale = False
    inline_tags = COSYVOICE_INLINE_TAGS
    # CosyVoice's official inference path expects CUDA; CPU works but slow.
    # MPS support not verified upstream — flagged for Phase 6 confirmation.
    gpu_compat = ("cuda", "rocm", "cpu")

    # CosyVoice language tags used for cross-lingual synthesis.
    LANG_TAGS = {
        "zh": "<|zh|>", "en": "<|en|>", "ja": "<|ja|>",
        "ko": "<|ko|>", "yue": "<|yue|>", "de": "<|de|>",
        "es": "<|es|>", "fr": "<|fr|>", "it": "<|it|>",
        "ru": "<|ru|>",
    }

    _ENDOFPROMPT = "<|endofprompt|>"
    _SYSTEM_PROMPT = "You are a helpful assistant."

    def __init__(self):
        self._model = None

    @classmethod
    def _v3_prompt(cls, text: str) -> str:
        """v3 wants the system prompt ahead of the prompt transcript or text."""
        if cls._ENDOFPROMPT in text:
            return text
        return f"{cls._SYSTEM_PROMPT}{cls._ENDOFPROMPT}{text}"

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            from cosyvoice.cli.cosyvoice import AutoModel  # noqa: F401
            return True, "ready"
        except ImportError:
            return False, (
                "cosyvoice package not installed. Install from "
                "https://github.com/FunAudioLLM/CosyVoice "
                "(git clone --recursive + pip install -r requirements.txt + SoX). "
                "Then set OMNIVOICE_COSYVOICE_MODEL to your model directory."
            )

    @property
    def sample_rate(self) -> int:
        if self._model is not None:
            return self._model.sample_rate
        return 24000  # v3 default

    catalogue_language_codes = COSYVOICE_LANGUAGE_CODES

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    @staticmethod
    def _resolved_model_dir() -> str:
        return os.environ.get(
            "OMNIVOICE_COSYVOICE_MODEL",
            "pretrained_models/Fun-CosyVoice3-0.5B",
        )

    def model_identity(self) -> Optional[str]:
        # v1/v2/v3 all live behind the one "cosyvoice" id — the directory
        # basename is the only thing that tells the models apart.
        return os.path.basename(os.path.normpath(self._resolved_model_dir()))

    def _ensure_loaded(self):
        if self._model is not None:
            return
        ok, msg = self.is_available()
        if not ok:
            raise RuntimeError(f"CosyVoice unavailable: {msg}")
        from cosyvoice.cli.cosyvoice import AutoModel  # type: ignore[import-not-found]
        model_dir = self._resolved_model_dir()
        checkpoint = os.path.realpath(model_dir)
        fingerprint = None
        try:
            from core.model_fingerprint import tree_fingerprint
            fingerprint = tree_fingerprint(checkpoint)
        except Exception as err:  # noqa: BLE001 - optional recovery proof
            logger.debug("CosyVoice recovery fingerprint unavailable: %s", type(err).__name__)
        logger.info("Loading CosyVoice from %s", model_dir)
        self._model = AutoModel(model_dir=model_dir)
        try:
            self._model._voicestudio_checkpoint = checkpoint
            if fingerprint is not None and tree_fingerprint(checkpoint) != fingerprint:
                fingerprint = None
            self._model._voicestudio_weights_fingerprint = fingerprint
        except Exception:  # noqa: BLE001 - optional recovery metadata
            logger.debug("Could not attach CosyVoice recovery identity", exc_info=True)

    def generate(self, text: str, **kw) -> torch.Tensor:
        language = self._check_language(kw.get("language"))
        import numpy as np
        self._ensure_loaded()

        prepare_cosyvoice_reference(kw)
        ref_audio = kw.get("ref_audio")
        ref_text = kw.get("ref_text")
        instruct = kw.get("instruct")

        # Pick the right inference method based on what the caller provides:
        # 1. instruct + ref_audio → inference_instruct2 (emotion/dialect/speed)
        # 2. ref_audio + ref_text → inference_zero_shot (voice cloning)
        # 3. ref_audio only → inference_cross_lingual (with lang tag)
        # 4. nothing → inference_sft (built-in speakers, v1/SFT model only)
        # CosyVoice 3 wants its system prompt ahead of every prompt, the
        # same construction as the sidecar (engines/cosyvoice_subprocess).
        v3 = type(self._model).__name__ == "CosyVoice3"
        pieces = []
        if instruct and ref_audio:
            # Instruct mode: "用四川话说<|endofprompt|>"
            if not instruct.endswith(self._ENDOFPROMPT):
                instruct = f"{instruct}{self._ENDOFPROMPT}"
            if v3 and not instruct.startswith(self._SYSTEM_PROMPT):
                instruct = f"{self._SYSTEM_PROMPT} {instruct}"
            results = self._model.inference_instruct2(
                text, instruct, ref_audio, stream=False,
            )
        elif ref_audio and ref_text:
            prompt_text = self._v3_prompt(ref_text) if v3 else ref_text
            results = self._model.inference_zero_shot(
                text, prompt_text, ref_audio, stream=False,
            )
        elif ref_audio and v3:
            results = self._model.inference_cross_lingual(
                self._v3_prompt(text), ref_audio, stream=False,
            )
        elif ref_audio:
            # Cross-lingual: prefix text with language tag if available.
            lang_tag = ""
            if language:
                full_lang = language.lower()
                lang_key = full_lang[:2] if len(full_lang) > 2 else full_lang
                lang_tag = self.LANG_TAGS.get(full_lang) or self.LANG_TAGS.get(lang_key, "")
            results = self._model.inference_cross_lingual(
                f"{lang_tag}{text}", ref_audio, stream=False,
            )
        else:
            # No ref audio — try SFT with first available speaker.
            spks = self._model.list_available_spks()
            spk = spks[0] if spks else "中文女"
            results = self._model.inference_sft(text, spk, stream=False)

        for chunk in results:
            wav = chunk.get("tts_speech")
            if wav is None:
                continue
            if isinstance(wav, np.ndarray):
                wav = torch.from_numpy(wav).float()
            if not isinstance(wav, torch.Tensor):
                wav = torch.tensor(wav, dtype=torch.float32)
            pieces.append(wav)

        if not pieces:
            raise RuntimeError("CosyVoice produced no audio")
        wav = torch.cat(pieces, dim=-1)
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        return wav


# ── IndexTTS2 adapter ───────────────────────────────────────────────────────
#
# The concrete class lives in ``backend/engines/indextts/__init__.py`` so
# that ``services.tts_backend`` itself does NOT import
# ``services.subprocess_backend`` at module load time. That separation
# breaks the import cycle:
#
#     services.subprocess_backend  ──imports──>  services.tts_backend (TTSBackend)
#     services.tts_backend         ──exports──>  TTSBackend + registry
#     engines.indextts             ──imports──>  services.subprocess_backend
#                                  ──exports──>  IndexTTS2Backend
#
# The registry below resolves IndexTTS2Backend lazily via the
# ``_LAZY_REGISTRY`` indirection — see ``get_backend_class`` and
# ``list_backends``. This was driven by Plan 02-03 (Step 3); see
# ``engines/indextts/__init__.py`` for the actual class body.


# ``IndexTTS2Backend`` is re-exported from ``backend/engines/indextts``
# via the module-level ``__getattr__`` hook at the bottom of this file
# (PEP 562). Callers can still write::
#
#     from services.tts_backend import IndexTTS2Backend
#
# and they receive the same class object as ``engines.indextts.IndexTTS2Backend``.
# The deferred lookup is what breaks the
# ``services.subprocess_backend ↔ services.tts_backend`` cycle.


# ── GPT-SoVITS adapter (most popular voice cloning, 57k★) ──────────────────


class GPTSoVITSBackend(TTSBackend):
    """RVC-Boss GPT-SoVITS — the most popular open-source voice cloning system.

    57k GitHub stars, RTF 0.014 (10× faster than VoxCPM2). Supports zero-shot
    and few-shot voice cloning with excellent naturalness. Chinese, English,
    Japanese, Cantonese, Korean.

    GPT-SoVITS runs as a standalone API server (api_v2.py) because it doesn't
    ship a clean pip-installable package. This adapter connects to that server
    over HTTP. Start the server before using this backend:

        cd GPT-SoVITS
        python api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml

    Set ``OMNIVOICE_GPTSOVITS_URL`` to the server URL (default: http://127.0.0.1:9880).

    License: MIT — fully permissive, commercial use OK.
    """

    id = "gpt-sovits"
    display_name = "GPT-SoVITS (5 langs, zero-shot, RTF 0.014, MIT)"
    supports_voice_design = False  # api_v2 needs a reference clip for every request
    # Up to this a clip is sent whole; prepare_gptsovits_reference cuts longer ones.
    max_ref_seconds = _GPTSOVITS_REF_MAX_S
    ref_strategy = "head"
    # The api_v2 body carries text/lang/ref/speed only — no quality knobs (#3654).
    supports_num_step = False
    supports_guidance_scale = False
    # Server-side; whichever device GPT-SoVITS itself uses (CUDA preferred).
    gpu_compat = ("cuda", "cpu")

    def __init__(self):
        self._url = os.environ.get("OMNIVOICE_GPTSOVITS_URL", "http://127.0.0.1:9880")

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # GPT-SoVITS runs as an external API server — check if it's reachable.
        # api_v2 exposes POST /tts; api.py (v1) did not. Probing /tts with GET
        # lets the server's own FastAPI stack answer — a healthy api_v2
        # responds with 200/400/405 (the route exists, just for a different
        # verb or with different inputs), while api.py answers 404 because
        # the path is unmapped. The two are now distinguishable instead of
        # both reading as "server not reachable".
        from services.outbound_http import EndpointHTTPError, open_trusted_endpoint
        url = os.environ.get("OMNIVOICE_GPTSOVITS_URL", "http://127.0.0.1:9880")
        try:
            with open_trusted_endpoint(
                url, method="GET", path="tts", timeout=2, allowed_statuses={400, 405},
                # api_v2 lowercases these before validating missing inputs.
                query="text=&text_lang=en&prompt_lang=en",
            ):
                pass
            return True, "ready (api_v2 server reachable)"
        except EndpointHTTPError as exc:
            if exc.status == 404:
                return False, (
                    f"GPT-SoVITS server at {url} is reachable but does not "
                    "expose api_v2's /tts route. Start it with: "
                    "python api_v2.py -a 127.0.0.1 -p 9880 -c "
                    "GPT_SoVITS/configs/tts_infer.yaml"
                )
            # The server answered, so it is up; it just refused the probe.
            return False, (
                f"GPT-SoVITS server at {url} answered the availability check "
                f"with HTTP {exc.status}. Check the server logs and its access "
                "configuration (a proxy or auth layer in front of it can block "
                "this request)."
            )
        except Exception:
            # Connection refused / DNS failure / unsafe endpoint / etc.
            return False, (
                f"GPT-SoVITS server not reachable at {url}. "
                "Start it with: python api_v2.py -a 127.0.0.1 -p 9880 "
                "-c GPT_SoVITS/configs/tts_infer.yaml"
            )

    @property
    def sample_rate(self) -> int:
        return 32000  # GPT-SoVITS outputs 32 kHz

    catalogue_language_codes = ("zh", "en", "ja", "yue", "ko")

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def generate(self, text: str, **kw) -> torch.Tensor:
        language = self._check_language(kw.get("language"))
        import json
        from services.outbound_http import open_trusted_endpoint

        ref_audio = kw.get("ref_audio")
        ref_text = kw.get("ref_text", "")

        # Map language codes to GPT-SoVITS format
        lang_map = {
            "zh": "zh", "en": "en", "ja": "ja", "yue": "yue", "ko": "ko",
            "chinese": "zh", "english": "en", "japanese": "ja",
        }
        text_lang = lang_map.get(language.lower() if language else "en", "en")

        # api_v2 wants a reference clip on every call. A request-supplied clip
        # (profile or upload) wins; plain TTS falls back to the environment.
        from_request = bool(ref_audio)
        if from_request:
            clip, transcript = prepare_gptsovits_reference(ref_audio, ref_text)
            prompt_lang = "auto"  # a profile stores the output language, not the clip's
        else:
            clip = os.environ.get("OMNIVOICE_GPTSOVITS_REF_AUDIO") or None
            transcript = (os.environ.get("OMNIVOICE_GPTSOVITS_REF_TEXT") or "") if clip else ""
            env_lang = (os.environ.get("OMNIVOICE_GPTSOVITS_REF_LANG") or "").strip().lower()
            prompt_lang = lang_map.get(env_lang, "auto")
        if not clip:
            raise TTSInputError(
                "GPT-SoVITS api_v2 needs a reference clip for every request. "
                "Pick a voice profile that has one, or set "
                "OMNIVOICE_GPTSOVITS_REF_AUDIO (a path the GPT-SoVITS server "
                "can read) together with OMNIVOICE_GPTSOVITS_REF_TEXT (what "
                "the clip says) to give plain TTS a default voice."
            )
        body = {
            "text": text,
            "text_lang": text_lang,
            "ref_audio_path": clip,
            "prompt_text": transcript or "",
            "prompt_lang": prompt_lang,
            # VoiceStudio already chunks long text; ask the server not to
            # re-split it into short fragments.
            "text_split_method": "cut0",
            "media_type": "wav",
            "streaming_mode": False,
        }

        speed = kw.get("speed", 1.0)
        if speed != 1.0:
            body["speed_factor"] = float(speed)

        from services.inference_cancellation import raise_if_cancelled

        raise_if_cancelled()  # cutting and transcribing a long clip takes a while
        try:
            with open_trusted_endpoint(
                self._url,
                method="POST",
                path="tts",
                body=json.dumps(body).encode("utf-8"),
                content_type="application/json",
                timeout=120,
                allowed_statuses={400},  # its body says what was wrong
            ) as resp:
                refused = getattr(resp, "status", 200) == 400
                audio_bytes = resp.read(_GPTSOVITS_REFUSAL_MAX + 1) if refused else resp.read()
        except Exception as e:
            raise RuntimeError(
                f"GPT-SoVITS API call failed: {e}. "
                f"Ensure the server is running at {self._url}"
            )
        if refused:
            try:
                # A longer answer was cut off: no JSON, whatever its start looks like.
                answer = json.loads(audio_bytes) if len(audio_bytes) <= _GPTSOVITS_REFUSAL_MAX else {}
                reason = str(answer.get("Exception") or answer.get("message") or "")
            except (ValueError, AttributeError):
                reason = ""
            from core.scrub import scrub_text

            reason = scrub_text(reason)  # it can name files in the user's folders
            raise RuntimeError(
                "The GPT-SoVITS server refused the request: "
                + (" ".join(reason.split())[:300] or "it gave no readable reason; see its own window or log"))

        # Parse the WAV response
        import io
        import torchaudio
        from services.audio_io import load_audio
        wav, sr = load_audio(io.BytesIO(audio_bytes))
        if sr != self.sample_rate:
            wav = torchaudio.functional.resample(wav, sr, self.sample_rate)
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        elif wav.ndim == 2 and wav.shape[0] > 1:
            wav = wav.mean(dim=0, keepdim=True)
        return wav


# ── Sherpa-ONNX adapter (universal ONNX runtime, WASM-ready) ───────────────


def _sherpa_vits_extras(model_dir: str) -> dict[str, str]:
    """Optional phonemizer resources found next to a VITS/Piper model.

    Keys match sherpa-onnx's VITS config fields: ``data_dir`` for an
    ``espeak-ng-data`` folder and ``lexicon`` for a ``lexicon.txt`` file.
    """
    extras: dict[str, str] = {}
    if not model_dir:
        return extras
    espeak_data = os.path.join(model_dir, "espeak-ng-data")
    if os.path.isdir(espeak_data):
        extras["data_dir"] = espeak_data
    lexicon = os.path.join(model_dir, "lexicon.txt")
    if os.path.isfile(lexicon):
        extras["lexicon"] = lexicon
    return extras


class _ClassValue:
    """A class attribute computed on each read (``preset_voices_of`` reads the class)."""

    def __init__(self, compute):
        self._compute = compute

    def __get__(self, instance, owner):
        return self._compute()


def _sherpa_catalogue():
    from services import sherpa_voices

    return sherpa_voices.catalogue(os.environ.get("OMNIVOICE_SHERPA_MODEL", ""))


class SherpaOnnxBackend(TTSBackend):
    """k2-fsa/sherpa-onnx — unified C++ ONNX runtime for TTS (and ASR).

    Sherpa-ONNX wraps 20+ TTS engines (VITS, MeloTTS, Piper, Kokoro, Matcha,
    CosyVoice, etc.) under a single runtime with pre-built wheels for:
      • Linux / Windows / macOS (x86 + ARM)
      • Android / iOS
      • WebAssembly (browser)

    This is the bridge to browser-based VoiceStudio: the same engine runs natively
    on desktop and compiles to WASM for the web UI.

    Install: pip install sherpa-onnx
    Models: download from https://github.com/k2-fsa/sherpa-onnx/releases

    Set ``OMNIVOICE_SHERPA_MODEL`` to a model directory, or to a folder of
    model directories. Voices are listed by ``services/sherpa_voices.py``.
    VITS/Piper and Kokoro models load.
    """

    id = "sherpa-onnx"
    display_name = "Sherpa-ONNX (20+ engines, WASM-ready, universal runtime)"
    # Sherpa-ONNX uses the onnxruntime providers — CPU is the universal
    # baseline; CUDA provider is available on Linux/Windows installs.
    gpu_compat = ("cuda", "cpu")
    supports_cloning = False  # speaker ids only; no ref_audio support
    supports_voice_design = False  # speaker ids only; instruct is never read (#3413)
    # generate() calls sherpa's generate(text, sid, speed) — no knobs (#3654).
    supports_num_step = False
    supports_guidance_scale = False

    # The voices of whatever is installed right now; no model is loaded.
    PRESET_VOICES = _ClassValue(lambda: list(_sherpa_catalogue().voices()))
    DEFAULT_VOICE = _ClassValue(lambda: next(iter(_sherpa_catalogue().voices()), None))

    def __init__(self):
        self._tts = None
        self._loaded = None  # (model directory, espeak lang) of ``_tts``
        # One model at a time: a voice switch waits for the running render.
        self._lock = threading.Lock()
        self._model_dir = os.environ.get("OMNIVOICE_SHERPA_MODEL", "")

    def model_identity(self) -> Optional[str]:
        """The model (and speaker) a request that names no voice renders."""
        model_dir = (self._model_dir or "").strip()
        if not model_dir:
            return None
        from services import sherpa_voices

        found = sherpa_voices.catalogue(model_dir)
        if found.folder and found.models:
            return next(iter(found.voices()))
        return os.path.basename(os.path.normpath(model_dir))

    @classmethod
    def cache_identity(cls) -> Optional[str]:
        """What long-form caches add to the engine id. None for a single model
        directory, whose existing cache keys stay as they were."""
        found = _sherpa_catalogue()
        return next(iter(found.voices()), None) if found.folder else None

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError as e:
            return False, (
                f"sherpa-onnx not installed: {e}. "
                "Install with: pip install sherpa-onnx. "
                "Download models from https://github.com/k2-fsa/sherpa-onnx/releases"
            )
        # #919: sherpa-onnx ships no bundled default model — it can only
        # synthesize once OMNIVOICE_SHERPA_MODEL points at a downloaded model
        # directory. Gate on it here (like the other path-configured opt-in
        # engines: Confucius4/dots/MOSS) so the picker marks it unavailable-
        # with-a-reason instead of letting a user select it, generate, and hit
        # a config error that used to be mislabeled as out-of-memory.
        model_dir = os.environ.get("OMNIVOICE_SHERPA_MODEL", "").strip()
        if not model_dir:
            return False, (
                "OMNIVOICE_SHERPA_MODEL not set. Point it to a sherpa-onnx TTS "
                "model directory (containing model.onnx + tokens.txt), then "
                "restart VoiceStudio. Download models from "
                "https://github.com/k2-fsa/sherpa-onnx/releases"
            )
        from services import sherpa_voices

        if not sherpa_voices.catalogue(model_dir).models:
            return False, (
                f"OMNIVOICE_SHERPA_MODEL points to {model_dir!r}, but that directory "
                "does not contain model.onnx or exactly one voice-named .onnx file, "
                "nor folders of such models. "
                "Choose a sherpa-onnx TTS model directory containing that model and "
                "tokens.txt (Piper archives use a per-voice filename). Download models "
                "from https://github.com/k2-fsa/sherpa-onnx/releases"
            )
        return True, "ready"

    @property
    def sample_rate(self) -> int:
        from services import sherpa_voices

        found = sherpa_voices.catalogue(self._model_dir)
        if found.folder and found.models:
            # One rate for every voice, so switching voices never changes the
            # rate under a caller; lower-rate voices are upsampled to it.
            return max(model.sample_rate or 22050 for model in found.models)
        if self._tts is not None:
            return self._tts.sample_rate
        if found.models and found.models[0].sample_rate:
            return found.models[0].sample_rate
        return 22050  # VITS default

    @property
    def supported_languages(self) -> list[str]:
        return ["multi"]  # depends on loaded model

    def _resolve_voice(self, voice: object):
        """``(model, speaker id or None)``. An unknown voice raises: it must
        never be spoken by another one."""
        from services import sherpa_voices

        found = sherpa_voices.catalogue(self._model_dir)
        name = str(voice or "").strip()
        if not name or name == "default":
            return (found.models[0] if found.models else None), None
        voices = found.voices()
        if name not in voices:
            raise ValueError(
                f"Unknown Sherpa-ONNX voice {name!r}. Pick one of the installed voices."
            )
        return voices[name]

    def ensure_ready(self, **request) -> None:
        """Warm the model this request will render (``voice``, ``language``),
        so its load stays under the model-load budget."""
        self._ensure_loaded(request or None)

    def _ensure_loaded(self, request: Optional[dict] = None):
        """Load ``request``'s model; without one, the default unless a model is
        already resident."""
        with self._lock:
            if request is not None:
                model, _sid, lang = self._plan(request)
                self._load(model, lang)
            elif self._tts is None:
                self._load(self._resolve_voice(None)[0], "")

    def _plan(self, kw: dict):
        """``(model, speaker id, espeak lang)`` for one request's arguments."""
        model, sid = self._resolve_voice(kw.get("voice"))
        if sid is None:
            # No voice named: speaker_id (multi-speaker models), else 0.
            sid = int(kw.get("speaker_id", 0))
        lang = ""
        if model is not None and model.kind == "kokoro":
            from services import sherpa_voices

            lang = sherpa_voices.espeak_lang(
                dict(model.names).get(sid), self._normalize_language_code(kw.get("language"))
            )
        return model, sid, lang

    def _load(self, model, lang: str):
        """Make ``model`` the resident one. The caller holds ``_lock``."""
        if model is None:
            ok, msg = self.is_available()
            raise RuntimeError(
                f"Sherpa-ONNX unavailable: {msg}" if not ok else
                f"No model.onnx found in {self._model_dir}. "
                "Download a model from https://github.com/k2-fsa/sherpa-onnx/releases"
            )
        key = (model.path, lang)
        if self._tts is not None and self._loaded == key:
            return
        ok, msg = self.is_available()
        if not ok:
            raise RuntimeError(f"Sherpa-ONNX unavailable: {msg}")
        if model.kind == "unsupported":
            raise RuntimeError(
                f"Sherpa-ONNX unavailable: {model.key} is a Kitten model, which this "
                "engine cannot load. Use the KittenTTS engine, or a VITS, Piper or "
                "Kokoro model."
            )

        import sherpa_onnx

        tokens = os.path.join(model.path, "tokens.txt")
        if model.kind == "kokoro":
            from services import sherpa_voices

            espeak = os.path.join(model.path, "espeak-ng-data")
            if not os.path.isfile(tokens) or not os.path.isdir(espeak):
                raise RuntimeError(
                    f"Sherpa-ONNX unavailable: the Kokoro model {model.key} needs "
                    "tokens.txt and espeak-ng-data. Unpack the whole archive again."
                )
            dict_dir = os.path.join(model.path, "dict")
            model_config = sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=model.onnx,
                    voices=os.path.join(model.path, "voices.bin"),
                    tokens=tokens,
                    data_dir=espeak,
                    lexicon=sherpa_voices.kokoro_lexicons(model.path, lang),
                    dict_dir=dict_dir if os.path.isdir(dict_dir) else "",
                    lang=lang,
                )
            )
        else:
            model_config = sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=model.onnx,
                    tokens=tokens,
                    **_sherpa_vits_extras(model.path),
                )
            )
        # Release the previous model before the next one loads beside it.
        self._tts = self._loaded = None
        logger.info("Loading sherpa-onnx TTS from %s", model.path)
        self._tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_config))
        self._loaded = key

    def generate(self, text: str, **kw) -> torch.Tensor:
        import numpy as np

        speed = float(kw.get("speed", 1.0))
        model, sid, lang = self._plan(kw)
        with self._lock:
            self._load(model, lang)
            tts = self._tts
            audio = tts.generate(text, sid=sid, speed=speed)
        wav = np.array(audio.samples, dtype=np.float32)
        wav = torch.from_numpy(wav).unsqueeze(0)  # (1, n_samples)
        from services import sherpa_voices

        if sherpa_voices.catalogue(self._model_dir).folder and tts.sample_rate != self.sample_rate:
            import torchaudio

            wav = torchaudio.functional.resample(wav, tts.sample_rate, self.sample_rate)
        return wav


# ── Registry ────────────────────────────────────────────────────────────────


# ── Lazy registry entry for subprocess-isolated backends ──────────────────
#
# Backends that live in their own module (to avoid an import cycle with
# ``services.subprocess_backend``) register here as ``(module_path,
# attribute_name)``. ``_REGISTRY`` resolves the entry on first access via
# the descriptor below.

_LAZY_REGISTRY: dict[str, tuple[str, str]] = {
    "qwen3-tts": ("services.qwen_cuda", "QwenCUDABackend"),
    "indextts2": ("engines.indextts", "IndexTTS2Backend"),
    # Phase 4 Plan 04-01 (GGUF-03): hardware-adaptive GGUF runtime wrapper.
    # Lazy so the import of services.tts_backend doesn't pull
    # huggingface_hub + soundfile transitively when callers only need
    # the in-process OmniVoice. Resolves on first attribute / item access.
    "omnivoice-gguf": ("engines.omnivoice_gguf", "OmniVoiceGGUFBackend"),
    # Apple-Silicon MLX OmniVoice runner (native batched generate_batch).
    "omnivoice-mlx": ("engines.omnivoice_mlx", "OmniVoiceMLXBackend"),
    # Phase 3 Plan 03-01 (TTS-01): Supertonic-3 lives in its own engine
    # package for the same import-cycle reason as IndexTTS2 (its backend
    # module imports services.subprocess_backend which in turn imports
    # this module for TTSBackend). The class is resolved on first
    # attribute access via the LazyRegistry below.
    "supertonic3": ("engines.supertonic3", "Supertonic3Backend"),
    # Issue #498: MOSS-TTS-v1.5 (8B) and dots.tts (2B) — both opt-in,
    # subprocess-isolated with their own venv because each pins a
    # transformers version that conflicts with the parent's >=5.3
    # (MOSS == 5.0.0, dots.tts == 4.57.0). Same dedicated-venv pattern as
    # IndexTTS2. Lazy for the same import-cycle reason as the entries above.
    "moss-tts-v15": ("engines.moss_tts_v15", "MossTTSV15Backend"),
    "dots-tts": ("engines.dots_tts", "DotsTTSBackend"),
    # The resident OmniVoice model in a crash-isolated sidecar (#730/#1190):
    # same model and quality as the in-process "omnivoice" engine, but a wedged
    # generate can be hard-killed to reclaim VRAM/device. Opt-in (the in-process
    # engine stays the default). Unlike the entries above it runs under the
    # parent interpreter (crash isolation, not dependency isolation).
    "omnivoice-subprocess": ("engines.omnivoice_subprocess", "OmniVoiceSubprocessBackend"),
    # Issue #1306: Kyutai PocketTTS, CPU-only, low-latency TTS hired for the
    # "fastest CPU render / lowest latency" job. Opt-in, subprocess-isolated
    # under the parent interpreter (crash isolation, not dependency isolation,
    # same as omnivoice-subprocess: pocket-tts deps sit at the parent's pins).
    "pockettts": ("engines.pockettts", "PocketTTSBackend"),
    # Issue #590: Confucius4-TTS (netease-youdao) — LLM-based, 14-language
    # cross-lingual zero-shot cloning, Apache-2.0. Opt-in + subprocess-isolated
    # (own Python 3.10 venv) like the entries above. Validated end-to-end
    # 2026-07-02 (CPU, Apple Silicon; 22.05 kHz output). Gated behind
    # OMNIVOICE_CONFUCIUS4_TTS_DIR so it's inert until enabled.
    "confucius4-tts": ("engines.confucius4", "Confucius4Backend"),
    # Issue #3793: Ming-3.0-tts-0.5b (inclusionAI) — opt-in, NVIDIA-CUDA-only,
    # own Python 3.10 venv (upstream pins transformers==4.46.3 / torch==2.6.0,
    # which conflict with the parent's >=5.3). Gated behind its venv + a CUDA host.
    "ming-tts": ("engines.ming_tts", "MingTTSBackend"),
    # ZONOS3-Small (MLX nvfp4) — opt-in, 64 GB Apple Silicon only, own venv
    # (the runtime is a pinned, unreleased mlx-audio commit).
    "zonos3-small": ("engines.zonos3_small", "Zonos3SmallBackend"),
    # audio.cpp (0xShug0/audio.cpp) — pure-C++ ggml runtime, no Python venv.
    # v1 serves Breeze-TTS-2 (en+zh, clone+design) through a parent-managed
    # audiocpp_server over loopback HTTP. Gated behind a server binary
    # (OMNIVOICE_AUDIOCPP_BIN) so it's inert until enabled. Lazy for the
    # same import-cycle reason as the entries above (engines.audiocpp
    # imports services.tts_backend for TTSBackend).
    "audiocpp": ("engines.audiocpp", "AudioCPPBackend"),
    # dots.tts SOAR on the same managed audio.cpp runtime (#2665): native on
    # Windows too, unlike the venv `dots-tts` engine. Gated like `audiocpp`.
    "audiocpp-dots": ("engines.audiocpp", "AudioCPPDotsBackend"),
    "audiocpp-drama3": ("engines.audiocpp", "AudioCPPDrama3Backend"),
    # Community CosyVoice.cpp GGUF server, explicitly installed and isolated.
    "cosyvoice-gguf": ("engines.cosyvoice_gguf", "CosyVoiceGGUFBackend"),
}


class _LazyRegistry(dict):
    """A dict that resolves selected keys via a deferred import.

    Keys in ``_LAZY_REGISTRY`` are not present in ``self`` until first
    access; ``__getitem__`` / ``__contains__`` / iteration all import
    them on demand. Everything else behaves like a normal dict — the
    registry-sandbox fixture in
    ``tests/backend/services/test_tts_backend_registry.py`` still gets
    snapshot semantics because once a lazy key is resolved it's stored
    in self exactly like a non-lazy key.
    """

    def __contains__(self, key) -> bool:  # noqa: D401
        return dict.__contains__(self, key) or key in _LAZY_REGISTRY

    def __getitem__(self, key):
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        if key in _LAZY_REGISTRY:
            mod_path, attr = _LAZY_REGISTRY[key]
            import importlib

            cls = getattr(importlib.import_module(mod_path), attr)
            self[key] = cls
            return cls
        raise KeyError(key)

    def __iter__(self):
        # Yield resolved keys first, then any lazy keys that haven't been
        # resolved yet. Resolving inside __iter__ would trigger a side
        # effect on every list_backends() call — we keep iteration light
        # and let the caller's __getitem__ trigger the import.
        seen: set[str] = set()
        # Snapshot the live keys before yielding. A concurrent thread's lazy
        # __getitem__ inserts into self (self[key] = cls), and list_backends()
        # runs in a FastAPI threadpool — so holding a *live* dict iterator open
        # across the per-engine is_available() probes would raise
        # "dictionary changed size during iteration". list() consumes the
        # iterator atomically under the GIL, closing that window.
        for k in list(dict.__iter__(self)):
            seen.add(k)
            yield k
        for k in _LAZY_REGISTRY:
            if k not in seen:
                yield k

    def items(self):
        for k in self:
            yield k, self[k]

    def keys(self):
        return list(iter(self))

    def values(self):
        return [self[k] for k in self]


_REGISTRY: dict[str, type[TTSBackend]] = _LazyRegistry({
    "omnivoice":     OmniVoiceBackend,
    "cosyvoice":     CosyVoiceBackend,
    "caramel-2":     Caramel2Backend,
    "kittentts":     KittenTTSBackend,
    "mlx-audio":     MLXAudioBackend,
    "voxcpm2":       VoxCPM2Backend,
    "moss-tts-nano": MossTTSNanoBackend,
    # "indextts2": resolved lazily via _LAZY_REGISTRY -> engines.indextts
    "gpt-sovits":    GPTSoVITSBackend,
    "sherpa-onnx":   SherpaOnnxBackend,
})


# ── ENGINE-06 last-error cache ─────────────────────────────────────────────
#
# Populated by `list_backends()` whenever a backend's `is_available()`
# returns ok=False or raises an exception. Cleared per-id when the same
# backend reports ok=True. Surfaced via the `last_error` field on each
# registry entry so the Compat Matrix UI (Plan 02-04) can show the most
# recent failure even between calls — and prove which engine is the source
# of a hung Settings panel.
_LAST_ERRORS: dict[str, str] = {}



# Short install hints surfaced as tooltips on the Model Catalogue UI.
# Helps users understand what pip package to install and where.
_INSTALL_HINTS: dict[str, str] = {
    "omnivoice":     "pip install omnivoice  (bundled — no extra install needed)",
    "omnivoice-subprocess": "No extra install; uses the host OmniVoice install. Opt in with OMNIVOICE_TTS_BACKEND=omnivoice-subprocess (same model in a killable sidecar, for unattended reliability).",
    "cosyvoice":     "git clone --recursive FunAudioLLM/CosyVoice + pip install -r requirements.txt + SoX",
    "caramel-2":     "naklecha/caramel-2 (2.4 GB)",
    "kittentts":     "pip install kittentts  (ONNX, CPU-only, ~80 MB)",
    "mlx-audio":     "pip install mlx-audio  (Apple Silicon only)",
    "qwen3-tts":     "Install Qwen3-TTS from Model Catalogue (NVIDIA CUDA, own venv), then download its 1.7B Base weights row. See docs/engines/qwen3-tts.md.",
    "voxcpm2":       'pip install "voxcpm>=2.0.3"  (floor: 2.0.3 fixed Apple-Silicon audio quality; CPU/MPS supported, CUDA recommended for speed)',
    "moss-tts-nano": "git clone OpenMOSS/MOSS-TTS-Nano && pip install -e .  (not on PyPI)",
    "indextts2":     "git clone --branch indextts-2.5 https://github.com/index-tts/index-tts.git && cd index-tts && uv venv .venv && uv pip install --python .venv/bin/python -e .  (Windows: .venv\\Scripts\\python.exe; NOT uv sync --all-extras)",
    "gpt-sovits":    "External API server — start api_v2.py on port 9880",
    "sherpa-onnx":   "pip install sherpa-onnx  (universal ONNX runtime, WASM-ready)",
    "omnivoice-mlx": "pip install mlx-audio  (Apple Silicon only), then install the mlx-community/OmniVoice-bf16 checkpoint from the Model Catalogue (the engine never downloads it while generating); override the model with OMNIVOICE_MLX_OMNIVOICE_MODEL",
    "omnivoice-gguf":"Bundled — runs the C++ omnivoice-tts binary in bin/. An installed quant pair is reused; a missing one downloads from Serveurperso/OmniVoice-GGUF (pinned revision) on first generate. Offline hosts: see docs/engines/omnivoice-gguf.md.",
    "supertonic3":   "uv sync --extra supertonic  (CPU-only ONNX, 31 langs, ~400 MB model on first use; OpenRAIL-M model license)",
    "pockettts":     "uv sync --extra pockettts  (Kyutai, CPU-only, ~100 MB model on first use; MIT code + CC-BY-4.0 weights; HF-gated, review terms and set HF_TOKEN)",
    "moss-tts-v15":  "git clone OpenMOSS/MOSS-TTS + set OMNIVOICE_MOSS_TTS_V15_DIR  (own venv, transformers==5.0; 8B, ~16 GB weights; CUDA/ROCm/XPU/NPU/CPU, no MPS; Apache-2.0)",
    "dots-tts":      "git clone rednote-hilab/dots.tts + set OMNIVOICE_DOTS_TTS_DIR  (own venv, transformers==4.57; 2B, ~9 GB weights; CUDA/CPU, Linux/macOS only — on Windows use the audio.cpp dots.tts engine; Apache-2.0)",
    "confucius4-tts":"git clone netease-youdao/Confucius4-TTS + set OMNIVOICE_CONFUCIUS4_TTS_DIR  (own Python 3.10 venv; 14-lang cross-lingual zero-shot clone; ~5 GB weights auto-download; CUDA/ROCm/XPU/NPU/CPU, no MPS; Apache-2.0)",
    "ming-tts":      "git clone inclusionAI/Ming-3.0-tts + set OMNIVOICE_MING_TTS_DIR  (own Python 3.10 venv, transformers==4.46.3; 0.5B, ~3 GB weights auto-download; 7 langs zero-shot clone; NVIDIA CUDA only; MIT)",
    "zonos3-small":  "Install ZONOS3-Small from Model Catalogue (Apple Silicon with 64 GB of memory or more, own venv), then download its 40 GB weights row. See docs/engines/zonos3-small.md.",
    "audiocpp":     "download the matching audio.cpp v0.9.7 prebuilt + set OMNIVOICE_AUDIOCPP_BIN, then explicitly install Breeze-TTS-2 in Model Catalogue → Models  (native CPU/Vulkan/CUDA/Metal GGUF server, no Python; en+zh clone+design; ~4.73 GiB; weights research/non-commercial only)",
    "audiocpp-dots": "download the matching audio.cpp v0.9.7 prebuilt (Model Catalogue installs it) + explicitly install dots.tts SOAR in Model Catalogue → Models  (native CPU/Vulkan/CUDA/Metal GGUF on Windows, macOS and Linux; multilingual voice cloning; ~3 GB; Apache-2.0)",
    "audiocpp-drama3": "install audio.cpp v0.9.7 (Model Catalogue installs it) + Drama 3 GGUF in Model Catalogue → Models  (35B MoE multilingual clone + inline/scoped tags, 15.88–23.87 GiB download, GPU staging or CPU fallback; Built with Fish Audio — Fish Audio Community License v1.0)",
    "cosyvoice-gguf": "Build Lourdle/cosyvoice.cpp at the documented pinned revision with Vulkan enabled; set OMNIVOICE_COSYVOICE_GGUF_DIR and install its GGUF/ONNX model assets from Model Catalogue (native Vulkan/CPU; no automatic runtime download).",
}


# Copy-paste-ready setup line for opt-in engines gated behind a filesystem-path
# env var (issue #498 / #590). The install_hint tells users a var exists; this
# is the *exact* `export VAR=...` line to run, so they don't have to reconstruct
# it from the docs. Surfaced verbatim in the Compat Matrix's "Why unavailable?"
# disclosure with a Copy button. Single-sourced here so it can't drift from the
# var each engine's is_available() actually reads. bash/zsh form (the dominant
# clone-and-run workflow for these engines; dots.tts is *nix-only anyway).
_SETUP_SNIPPETS: dict[str, str] = {
    "indextts2":      "export OMNIVOICE_INDEXTTS_DIR=/path/to/index-tts",
    "moss-tts-v15":   "export OMNIVOICE_MOSS_TTS_V15_DIR=/path/to/MOSS-TTS",
    "dots-tts":       "export OMNIVOICE_DOTS_TTS_DIR=/path/to/dots.tts",
    "confucius4-tts": "export OMNIVOICE_CONFUCIUS4_TTS_DIR=/path/to/Confucius4-TTS",
    "ming-tts":       "export OMNIVOICE_MING_TTS_DIR=/path/to/Ming-3.0-tts",
    # #919: sherpa-onnx gates on a downloaded model dir (model.onnx + tokens.txt).
    "sherpa-onnx":    "export OMNIVOICE_SHERPA_MODEL=/path/to/sherpa-onnx-model",
}


# Per-engine documentation page, as a repo-relative path (#1866). Every one of
# these docs already exists and several are CI-guarded against the code they
# describe (e.g. tests/test_cosyvoice_install_docs.py), but nothing in the app
# linked to them, so the point of failure — an unavailable engine row — was a
# dead end. Paths rather than URLs so tests/test_engine_docs.py can assert the
# file is really there; the URL is built once, at read time, from core.links.
#
# Keyed on the engine id, so it stays correct when the doc filename does not
# match the id (indextts2 → indextts.md).
_ENGINE_DOCS: dict[str, str] = {
    "omnivoice":            "docs/engines/omnivoice.md",
    "omnivoice-subprocess": "docs/engines/omnivoice-subprocess.md",
    "omnivoice-gguf":       "docs/engines/omnivoice-gguf.md",
    "omnivoice-mlx":        "docs/engines/omnivoice-mlx.md",
    "cosyvoice":            "docs/engines/cosyvoice.md",
    "caramel-2":            "docs/engines/caramel-2.md",
    "kittentts":            "docs/engines/kittentts.md",
    "mlx-audio":            "docs/engines/mlx-audio.md",
    "voxcpm2":              "docs/engines/voxcpm2.md",
    "moss-tts-nano":        "docs/engines/moss-tts-nano.md",
    "moss-tts-v15":         "docs/engines/moss-tts-v15.md",
    "dots-tts":             "docs/engines/dots-tts.md",
    "confucius4-tts":       "docs/engines/confucius4-tts.md",
    "ming-tts":             "docs/engines/ming-tts.md",
    "zonos3-small":         "docs/engines/zonos3-small.md",
    "indextts2":            "docs/engines/indextts.md",
    "gpt-sovits":           "docs/engines/gpt-sovits.md",
    "sherpa-onnx":          "docs/engines/sherpa-onnx.md",
    "supertonic3":          "docs/engines/supertonic3.md",
    "pockettts":            "docs/engines/pockettts.md",
    "audiocpp":             "docs/engines/audio-cpp.md",
    "audiocpp-dots":        "docs/engines/audio-cpp.md",
    "audiocpp-drama3":      "docs/engines/audio-cpp.md",
    "cosyvoice-gguf":       "docs/engines/cosyvoice-gguf.md",
    "qwen3-tts":            "docs/engines/qwen3-tts.md",
}


def _engine_docs_url(bid: str) -> str | None:
    """Public URL of this engine's doc page, or None when it has none.

    VoiceStudio-owned constant either way: the path comes from the registry
    above and the base from :mod:`core.links`, so no part of it is derived
    from an engine probe. That is what lets it cross the public boundary
    intact (see api.public_engine_metadata).
    """
    path = _ENGINE_DOCS.get(bid)
    if not path:
        return None
    from core import links
    return f"{links.PROJECT_REPO_BLOB_MAIN}/{path}"


# Short, readable labels for mlx-audio's curated models (#981) — surfaced in
# the Model Catalogue model picker so users see more than a bare key.
# Single-sourced here rather than on MLXAudioBackend.CURATED_MODELS itself so
# the class dict stays a plain key → repo-id map (what __init__ needs).
_MLX_AUDIO_MODEL_LABELS: dict[str, str] = {
    "kokoro":     "Kokoro (default, fast)",
    "csm":        "CSM (voice cloning)",
    "qwen3-tts":  "Qwen3-TTS (voice design)",
    "qwen3-tts-base": "Qwen3-TTS Base (voice cloning)",
    "dia":        "Dia",
    "chatterbox": "Chatterbox",
    "melotts":    "MeloTTS (lightweight)",
    "outetts":    "OuteTTS",
    "voxcpm2":    "VoxCPM2 8-bit (30 languages, 48 kHz, voice cloning)",
}


def _sidecar_installable_ids() -> frozenset[str]:
    """Engine ids with a one-click sidecar installer. Deferred import — the
    installer module is tiny, but keeping the import inside the function
    means a broken/absent installer can never take the engine picker down.

    SPECS span TTS and ASR sidecar engines; asr_backend.list_backends carries
    the same ``one_click_install`` field so the Install button renders in the
    ASR matrix rows too (llm_backend has no sidecar engine yet).
    """
    try:
        # Host-aware: an engine whose installer cannot work on THIS machine
        # (dots.tts on Windows, a CUDA-only install on a CPU host) must not get
        # an Install button that can only fail.
        from services.sidecar_install import installable_engine_ids
        return installable_engine_ids()
    except Exception:  # pragma: no cover — defensive only
        return frozenset()


def voice_design_support(cls) -> Optional[bool]:
    """``supports_voice_design`` as reported to clients: a declared bool, or
    None when the engine never declared it (or it depends on the model)."""
    value = getattr(cls, "supports_voice_design", None)
    return value if isinstance(value, bool) else None


def speaks_in_default_voice(backend) -> bool:
    """True when a request that names no voice still gets a fixed built-in one,
    so its speaker does not depend on the seed."""
    default = getattr(backend, "DEFAULT_VOICE", None)
    try:
        active = getattr(backend, "active_preset_voices", None)
        voices = active() if callable(active) else preset_voices_of(type(backend))
        return isinstance(default, str) and default in voices
    except Exception:  # noqa: BLE001 — unknown means the seed may define the voice
        return False


def built_in_voices(backend) -> Optional[list[str]]:
    """The voice names this engine speaks right now, or None when they cannot
    be known: a custom MLX model, or a Kokoro folder the user chose, may bring
    voices of its own."""
    active = getattr(backend, "active_preset_voices", None)
    if callable(active):
        curated = getattr(backend, "_curated_key", None)
        key = curated() if callable(curated) else ""
        own_folder = key == "kokoro" and os.path.isabs(str(backend.model_identity() or ""))
        return None if key is None or own_folder else active()
    return preset_voices_of(type(backend))


def preset_voices_of(cls) -> list[str]:
    """Built-in voice ids an engine class exposes for selection (empty if none)."""
    voices = getattr(cls, "PRESET_VOICES", None)
    if not isinstance(voices, (list, tuple)):
        return []
    return [v for v in voices if isinstance(v, str)]


def list_backends(*, include_hidden: bool = False, only: str | None = None) -> list[dict]:
    """Enumerate every registered backend with its availability state.

    On MPS, the explicit ``omnivoice-subprocess`` compatibility entry is
    omitted unless ``include_hidden`` is true. Internal callers validating or
    retaining that stored id must opt in to hidden entries. ``only`` lists that
    one engine: probing the others imports their libraries, which takes long on
    a first run.

    Per-entry shape (ENGINE-05 + ENGINE-06):

        {
          "id":             str,
          "display_name":   str,
          "available":      bool,
          "reason":         Optional[str],          # message when not available
          "hint":           Optional[str],          # advice when available-but-has-advice
                                                    #   (is_available "ready — <advice>" convention;
                                                    #   e.g. VoxCPM2's >=2.0.3 upgrade hint)
          "install_hint":   Optional[str],
          "setup_snippet":  Optional[str],          # exact `export VAR=...` for path-gated opt-in engines
          "docs_url":       Optional[str],          # this engine's doc page (registry-authored constant)
          "one_click_install": bool,                # services.sidecar_install can provision it in-app
          "install_device": Optional[str],         # torch device that install pins; null when it does not force one
          "last_error":     Optional[str],          # cached most-recent failure
          "isolation_mode": "in-process" | "subprocess",
          "gpu_compat":     list[str],              # subset of {cuda, rocm, mps, vulkan, xpu, npu, cpu}
          "supports_cloning": Optional[bool],       # True/False from the class attr; None when
                                                    #   model-dependent (property, e.g. mlx-audio)
          "instruct_vocabulary": "tags" | "freeform",  # how ``instruct`` is read: closed OmniVoice
                                                    #   attribute list vs text used as written
          "supports_instruct": bool,              # separately declared text instructions
          "expression_caps": {"emotion": "graded" | "direction" | "none",
                              "tags": list[str]},   # inline reaction tags it renders (#3422)
          "phoneme_formats": list[str],             # lowered phoneme notations (e.g. ["cmu"])
          "supports_voice_design": Optional[bool],  # False = needs a reference clip;
                                                    #   None = undeclared (design allowed)
          "preset_voices":  list[str],              # built-in voice ids a request may pick (``voice``); [] = none
          "preset_voice_names": dict[str, str],     # names to show for those ids; an id without one is shown as is
          "default_voice":  Optional[str],          # preset used when none is picked
          "max_ref_seconds": Optional[float],       # seconds of a clone clip the engine uses
          "ref_strategy": Optional[str],            # "best_window" | "head" | "full"; None = unverified
          "effective_device": str,                  # device this engine uses on THIS host
          "routing_status": "accelerated" | "cpu_fallback" | "cpu_only" | "unavailable",
          "routing_reason": Optional[str],          # scrubbed; null when none
        }

    Guarantees (ENGINE-05): a backend whose `is_available()` raises does
    NOT prevent the list from returning. The exception is captured into
    the `reason`/`last_error` fields for that one entry and every other
    backend is still listed normally.

    Security (Plan 02-04 / T-02-12): any HF-shaped token substring in
    ``reason`` or ``last_error`` is redacted before the entry is
    serialized — :func:`_mask_hf_tokens`. The frontend can render these
    fields verbatim without leaking credentials.
    """
    # Detect subprocess-isolated backends via a duck-typed marker rather
    # than `issubclass(cls, SubprocessBackend)`. Test fixtures (e.g. the
    # token_resolver suite) purge `sys.modules["services"]` between tests
    # for DB isolation, which produces a re-imported SubprocessBackend
    # class object that no longer == the one this test's subclasses closed
    # over. The marker attribute is set on SubprocessBackend itself, so
    # subclasses inherit it through any re-import path.
    # Routing is host-aware but the host caps are constant per process, so probe
    # ONCE here and resolve each engine's effective device against the same caps.
    from core.device_caps import detect_host_caps
    from services.engine_disk_usage import disk_summary_for
    from services.engine_evidence import snapshot as execution_snapshot
    try:
        from services.sidecar_install import install_compute_device
    except Exception:  # noqa: BLE001 - a broken installer must not empty the engine list
        logger.warning("list_backends: sidecar installer unavailable", exc_info=True)

        def install_compute_device(_engine_id):
            return None
    from core.device_caps import mlx_supported
    caps = detect_host_caps()
    installable = _sidecar_installable_ids()

    out: list[dict] = []
    # Reading a lazy entry imports its module, so choose before reading.
    for bid in [b for b in _REGISTRY if only is None or b == only]:
        cls = _REGISTRY[bid]
        if not include_hidden and caps.family == "mps" and bid == "omnivoice-subprocess":
            continue
        # The MLX twin of OmniVoice is not listed where MLX cannot exist.
        if not include_hidden and bid == "omnivoice-mlx" and not mlx_supported()[0]:
            continue
        try:
            cls = _effective_backend_class(bid, cls, caps.family)
        except Exception:  # noqa: BLE001 - list the registered class instead
            logger.warning("list_backends: could not resolve the sidecar of %s", bid, exc_info=True)
        try:
            ok, msg = cls.is_available()
        except Exception:
            ok = False
            msg = "Availability probe failed; check the backend log."
            logger.warning("list_backends: availability probe failed for registered backend %s", bid)
        if ok:
            _LAST_ERRORS.pop(bid, None)
        else:
            # Mask any HF token inside the failure message BEFORE it lands
            # in the in-memory cache — otherwise a later list_backends()
            # call would re-surface the unmasked string.
            _LAST_ERRORS[bid] = _mask_hf_tokens(msg)
        # ENGINE-06 isolation_mode: duck-typed marker for SubprocessBackend
        # subclasses (see services.subprocess_backend.SubprocessBackend).
        if getattr(cls, "_is_subprocess_isolated", False):
            isolation = "subprocess"
        else:
            isolation = "in-process"
        from services.engine_routing import parent_self_test_policy, resolve_routing, runtime_compute_profile, uses_parent_torch
        try:
            profile = runtime_compute_profile(cls, caps)
        except Exception:
            # Runtime-aware native probes remain optional metadata. A broken
            # provider probe must not take down the engine picker, especially
            # when availability already explains a missing binary or model.
            compat = tuple(getattr(cls, "gpu_compat", ("cpu",)))
            floor = float(getattr(cls, "min_vram_gb", 0.0) or 0.0)
            profile = {
                "gpu_compat": compat,
                "min_vram_gb": floor,
                **resolve_routing(
                    compat, caps, floor,
                    parent_torch=uses_parent_torch(cls),
                    parent_process=not getattr(cls, "_is_subprocess_isolated", False),
                    self_test_policy=parent_self_test_policy(cls),
                ),
                "runtime_backend": None,
                "runtime_device_index": None,
                "runtime_device_name": None,
                "runtime_hardware_family": None,
                "runtime_vram_gb": None,
                "runtime_device_verified": None,
            }
        gpu_compat = profile["gpu_compat"]
        # Cloning capability: same descriptor guard as
        # cloning_capable_engine_ids() — a class-level getattr on a *property*
        # (mlx-audio: capability depends on the picked model) returns the
        # descriptor, not a bool, so report None (= model-dependent) there
        # instead of an always-truthy false positive.
        _clone = getattr(cls, "supports_cloning", True)
        from core.scrub import scrub_text
        routing = {
            "effective_device": profile["effective_device"],
            "routing_status": profile["routing_status"],
            "routing_reason": scrub_text(profile["routing_reason"])
            if profile["routing_reason"] else None,
        }
        loaded_instance = None
        if _active_instance_id == bid:
            loaded_instance = _active_instance
        if loaded_instance is None:
            loaded_instance = _ENGINE_INSTANCES.get(cls)
        if loaded_instance is None and bid == "omnivoice":
            # Startup preloads OmniVoice through model_manager directly, before
            # any generation route needs an adapter instance. Reflect that
            # shared resident model here instead of contradicting
            # /model/loaded with a stale `not_loaded` engine state.
            try:
                from services import model_manager

                if model_manager.model is not None:
                    loaded_instance = OmniVoiceBackend(model=model_manager.model)
            except Exception:  # noqa: BLE001 - catalogue reads never fail on diagnostics
                pass
        out.append({
            "id": bid,
            "display_name": cls.display_name,
            "catalogue_language_codes": (
                list(cls.catalogue_language_codes)
                if getattr(cls, "catalogue_language_codes", None) is not None
                else None
            ),
            "available": ok,
            "reason": None if ok else _mask_hf_tokens(msg),
            # Available-but-has-advice (e.g. VoxCPM2's ">=2.0.3 recommended"
            # upgrade hint). None unless ok and the message carries advice.
            "hint": _available_hint(msg) if ok else None,
            "supports_cloning": _clone if isinstance(_clone, bool) else None,
            # Speech-to-speech conversion (#3421): Convert's "Keep my delivery".
            "supports_voice_conversion": bool(getattr(cls, "supports_voice_conversion", False)),
            # Graded-emotion capability (#1208) — drives the Audiobook emotion
            # panel's engine gate. Class attr, defaults False.
            "supports_emotion": bool(getattr(cls, "supports_emotion", False)),
            "instruct_vocabulary": getattr(cls, "instruct_vocabulary", "freeform"),
            "supports_instruct": getattr(cls, "supports_instruct", False) is True,
            # Emotion mechanism + inline reaction tags the engine renders (#3422).
            "expression_caps": expression_caps(cls),
            "phoneme_formats": list(getattr(cls, "phoneme_formats", ())),
            # Voice Design gate: False hides Design for reference-only engines.
            "supports_voice_design": voice_design_support(cls),
            # Reference-length truth (#2281): how much of a clone clip the
            # engine really uses and how it picks it. None = not verified.
            "max_ref_seconds": getattr(cls, "max_ref_seconds", None),
            "preset_voices": preset_voices_of(cls),
            "preset_voice_names": dict(getattr(cls, "PRESET_VOICE_NAMES", None) or {}),
            "default_voice": getattr(cls, "DEFAULT_VOICE", None) if preset_voices_of(cls) else None,
            "ref_strategy": getattr(cls, "ref_strategy", None),
            "install_hint": _INSTALL_HINTS.get(bid),
            # Exact `export VAR=...` line for path-gated opt-in engines, or None.
            "setup_snippet": _SETUP_SNIPPETS.get(bid),
            # This engine's doc page (#1866). Registry-authored constant, so it
            # survives api.public_engine_metadata and gives an unavailable row
            # somewhere to send the user.
            "docs_url": _engine_docs_url(bid),
            # True when services.sidecar_install can provision this engine
            # in-app (Settings renders an Install button instead of leading
            # with the manual setup snippet).
            "one_click_install": bid in installable,
            # The install button names this, not the host accelerator: a
            # Windows ROCm host still pins a CPU sidecar torch (#4827).
            "install_device": install_compute_device(bid),
            "disk_usage": disk_summary_for(bid),
            "last_error": _LAST_ERRORS.get(bid),
            "isolation_mode": isolation,
            "gpu_compat": list(gpu_compat),
            # effective_device / routing_status / routing_reason (scrubbed):
            "min_vram_gb": profile["min_vram_gb"] or None,
            # effective_device / routing_status / routing_reason (scrubbed);
            # the reason now also carries the under-provisioned-GPU caveat.
            **routing,
            "execution_evidence": execution_snapshot(
                engine_id=bid,
                engine_cls=cls,
                instance=loaded_instance,
                routing={**profile, **routing},
                caps=caps,
            ),
        })
        # #981: mlx-audio multiplexes 7+ curated models behind one backend id
        # — surface the roster + the currently-active pick so Settings can
        # render a model picker instead of always defaulting to Kokoro.
        # mlx-audio ONLY; every other backend loads a single fixed model.
        if bid == "mlx-audio":
            from core import prefs
            active_model = prefs.resolve(
                "mlx_audio_model_id",
                env="OMNIVOICE_MLX_AUDIO_MODEL",
                default=cls.DEFAULT_MODEL_KEY,
            )
            out[-1]["curated_models"] = [
                {"key": key, "label": _MLX_AUDIO_MODEL_LABELS.get(key, key), "repo_id": repo_id}
                for key, repo_id in cls.CURATED_MODELS.items()
            ]
            out[-1]["active_model_id"] = active_model
    return out


# In-process engines that also run from a venv of their own once the
# one-click installer has made one: engine id -> (sidecar module, class). Each
# module exposes own_venv_python(); an install made into the app's environment
# keeps running in-process.
_OWN_VENV_SIDECARS: dict[str, tuple[str, str]] = {
    "voxcpm2": ("engines.voxcpm2_subprocess", "VoxCPM2SubprocessBackend"),
    "moss-tts-nano": ("engines.moss_tts_nano_subprocess", "MossTTSNanoSubprocessBackend"),
    "cosyvoice": ("engines.cosyvoice_subprocess", "CosyVoiceSubprocessBackend"),
    "qwen3-tts": ("engines.qwen3_tts_cuda_subprocess", "QwenCUDASubprocessBackend"),
}


def _effective_backend_class(
    backend_id: str,
    backend_cls: type[TTSBackend],
    host_family: str | None = None,
) -> type[TTSBackend]:
    """Resolve host-specific containment without changing the configured id."""
    if backend_id == "qwen3-tts":
        from services.qwen_checkpoint import checkpoint_variant

        # The isolated worker implements reference-conditioned Base only.
        if checkpoint_variant() != "base":
            return backend_cls
    sidecar = _OWN_VENV_SIDECARS.get(backend_id)
    if sidecar is not None:
        import importlib

        module = importlib.import_module(sidecar[0])
        return getattr(module, sidecar[1]) if module.own_venv_python() is not None else backend_cls
    if backend_id != "omnivoice":
        return backend_cls
    if host_family is None:
        from core.device_caps import detect_host_caps

        host_family = detect_host_caps().family
    if host_family != "mps":
        return backend_cls
    from engines.omnivoice_subprocess import OmniVoiceMPSSubprocessBackend

    return OmniVoiceMPSSubprocessBackend


def get_backend_class(backend_id: str) -> type[TTSBackend]:
    if backend_id not in _REGISTRY:
        raise ValueError(f"Unknown TTS backend: {backend_id!r}. Known: {list(_REGISTRY)}")
    return _effective_backend_class(backend_id, _REGISTRY[backend_id])


def output_sample_rate(backend_id: str) -> Optional[int]:
    """Read a live rate or an adapter's declared default without loading a model."""
    try:
        if backend_id == "mlx-audio":
            # The rate belongs to the selected model, which the live instance
            # may not hold yet.
            rate = MLXAudioBackend.rate_for(MLXAudioBackend.configured_identity())
        elif _active_instance is not None and _active_instance_id == backend_id:
            rate = _active_instance.sample_rate
        else:
            rate = getattr(get_backend_class(backend_id), "_DEFAULT_SAMPLE_RATE", None)
        return rate if isinstance(rate, int) and not isinstance(rate, bool) and rate > 0 else None
    except Exception:
        return None  # Model-specific or unavailable metadata remains unknown.


def language_options(backend_id: str) -> Optional[list[str]]:
    """Picker names for a finite engine; None leaves unknown/model-specific sets open.

    Adapter constructors configure references only. Never load weights or call
    get_active_tts_backend here: discovery must not switch or unload an engine.
    """
    from omnivoice.utils.lang_map import APP_LANGUAGE_NAMES, LANG_NAME_TO_ID
    from core.language_variants import with_variant_names

    backend = None
    try:
        # The native OmniVoice adapters use this exact vocabulary at inference,
        # plus the app picker names it resolves ("Arabic" for dub, #3651).
        if backend_id in {"omnivoice", "omnivoice-subprocess", "omnivoice-gguf", "omnivoice-mlx"}:
            return with_variant_names(sorted(set(LANG_NAME_TO_ID) | set(APP_LANGUAGE_NAMES)))
        backend = get_backend_class(backend_id)()
        if backend_id == "mlx-audio" and backend.model_identity() == backend.CURATED_MODELS.get("kokoro"):
            return with_variant_names(_installed_kokoro_language_options())
        declared = backend.supported_languages
        if not declared or "multi" in declared:
            return None
        codes = {backend._normalize_language_code(code) for code in declared}
        candidates = set(LANG_NAME_TO_ID) | set(APP_LANGUAGE_NAMES) | {"mandarin", "arabic", "tagalog"}
        candidates.update(name.lower() for name in backend.language_display_names.values())
        return with_variant_names(sorted(
            name for name in candidates
            if declared_language_code(backend._normalize_language_code(name), codes) is not None
        ))
    except Exception:  # Optional metadata must not take down discovery.
        logger.debug("Could not resolve language options for %s", backend_id, exc_info=True)
        return None
    finally:
        # Sidecar constructors register a bound exit handler, which otherwise
        # retains every temporary metadata instance for the process lifetime.
        shutdown = getattr(backend, "shutdown", None)
        if callable(shutdown) and getattr(backend, "_is_subprocess_isolated", False):
            import atexit
            try:
                shutdown()
            except Exception:
                logger.debug("Could not clean up language metadata instance", exc_info=True)
            finally:
                atexit.unregister(shutdown)


def rendered_dialects(backend_id: str) -> list[str]:
    """Dialects the engine renders with their own accent (#3143).

    Kokoro's only Portuguese voice set is Brazilian (``p`` = ``pt-br`` in its
    own table), so it declares pt-BR; a pt-PT pick there still sounds
    Brazilian and the UI says so. Never loads weights.
    """
    try:
        cls = get_backend_class(backend_id)
        if backend_id == "mlx-audio":
            backend = cls()
            if backend.model_identity() == backend.CURATED_MODELS.get("kokoro"):
                return ["pt-BR"]
        return list(getattr(cls, "rendered_dialects", ()) or ())
    except Exception:  # Optional metadata must not take down discovery.
        logger.debug("Could not resolve dialects for %s", backend_id, exc_info=True)
        return []


# The language tables shipped by the mlx-audio release this app is tested with
# (mlx_audio/tts/models/kokoro/pipeline.py, 0.3–0.5). Used only when the
# installed tables cannot be read, so Kokoro never falls back to "every
# language" in the picker — synthesis would reject most of them (#977).
_KOKORO_FALLBACK_TABLES = (
    {"en": "a", "en-us": "a", "en-gb": "b", "es": "e", "fr-fr": "f", "fr": "f",
     "hi": "h", "it": "i", "pt-br": "p", "pt": "p", "ja": "j", "zh": "z"},
    {"a": "American English", "b": "British English", "e": "es", "f": "fr-fr",
     "h": "hi", "i": "it", "p": "pt-br", "j": "Japanese", "z": "Mandarin Chinese"},
)


def _literal_table(node):
    """Evaluate ``{...}`` or ``dict(key=value, ...)`` without executing code.

    mlx-audio declares ``LANG_CODES = dict(a=..., ...)``; ``literal_eval``
    alone rejects that call, which silently hid Kokoro's real language set.
    """
    import ast

    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict"
            and all(keyword.arg for keyword in node.keywords)):
        table = {}
        for argument in node.args:
            table.update(ast.literal_eval(argument))
        table.update({keyword.arg: ast.literal_eval(keyword.value) for keyword in node.keywords})
        return table
    return ast.literal_eval(node)


def _installed_kokoro_language_options() -> list[str]:
    """Read the installed model's literal tables without importing MLX or weights.

    An unreadable or new package layout falls back to the tested release's
    declared tables instead of leaving the picker open to every language.
    """
    import ast
    from importlib import metadata
    from omnivoice.utils.lang_map import LANG_NAME_TO_ID

    try:
        distribution = metadata.distribution("mlx-audio")
        path = distribution.locate_file("mlx_audio/tts/models/kokoro/pipeline.py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        tables = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in {"ALIASES", "LANG_CODES"}:
                        tables[target.id] = _literal_table(node.value)
        aliases, languages = tables["ALIASES"], tables["LANG_CODES"]
    except Exception:
        logger.warning("Kokoro language tables unreadable; using the declared set", exc_info=True)
        aliases, languages = _KOKORO_FALLBACK_TABLES
    return sorted(name for name, code in LANG_NAME_TO_ID.items()
                  if aliases.get(_KOKORO_ISO_BY_FULL_NAME.get(name, code), code) in languages)



def cloning_unavailable_detail(engine_id: str, backend, cloning_purpose: str) -> str:
    """Explain a cloning refusal, including a model change when applicable."""
    adapter_type = backend.__class__
    class_capability = getattr(adapter_type, "supports_cloning", True)
    picker_names: tuple[str, ...]
    try:
        label_method = getattr(adapter_type, "cloning_model_labels")
        picker_names = tuple(filter(None, map(str, label_method())))
    except Exception:
        picker_names = ()

    alternatives = ", ".join(cloning_capable_engine_ids())
    if picker_names and not isinstance(class_capability, bool):
        try:
            current_model = str(backend.model_identity() or "").strip()
        except Exception:
            current_model = ""
        model_suffix = f" (currently {current_model})" if current_model else ""
        return (
            f"'{engine_id}' supports reference voices, but its selected model{model_suffix} does not. "
            f"That prevents {cloning_purpose} from retaining each speaker. Choose "
            f"{' or '.join(picker_names)} for this engine in Model Catalogue; the remaining settings "
            f"can stay as they are. You can instead choose one of these engines: {alternatives}."
        )
    return (
        f"The active TTS engine '{engine_id}' doesn't support voice cloning, "
        f"so {cloning_purpose} can't preserve speaker voices. Switch to one "
        f"of: {alternatives} in Model Catalogue, or use OmniVoice for this job."
    )


def cloning_capable_engine_ids() -> list[str]:
    """Engine ids that support reference-audio voice cloning — used to build
    an actionable error when the active engine can't (dub/batch gating).

    Iterates the same registry ``list_backends()`` uses, via ``.items()`` so
    lazy entries resolve through ``_LazyRegistry``'s snapshot-safe iteration
    (see ``_LazyRegistry.__iter__``) exactly like every other registry scan
    in this module.

    A class-level ``getattr`` on a *property* returns the descriptor object
    itself (always truthy) rather than its computed value — so a
    model-dependent adapter like ``MLXAudioBackend`` (only some of its 7+
    curated models can clone) would always show up here regardless of which
    model is actually configured. Excluded rather than falsely recommended:
    ``isinstance(..., bool)`` is False for a descriptor, True for a plain
    class attribute.
    """
    return [
        bid for bid, cls in _REGISTRY.items()
        if isinstance((v := getattr(cls, "supports_cloning", True)), bool) and v
    ]


def active_routing() -> dict | None:
    """Routing verdict for the currently-active TTS engine, or ``None`` if it
    can't be determined (no engine / probe failure).

    Derived from :func:`list_backends` so the verdict is byte-identical to what
    the Engine Compatibility Matrix shows for the same engine. Consumed by
    ``/setup/preflight`` and ``/system/diagnose`` to surface a GPU-routing
    verdict for the active engine (no silent CPU fallback). Never raises.
    """
    try:
        # runner-agnostic on purpose: routing verdict display; generation routes map it with effective_engine_id().
        active = active_backend_id()
        for b in list_backends(include_hidden=True, only=active):
            if b.get("id") == active:
                return {
                    "engine": active,
                    "available": b.get("available"),
                    "effective_device": b.get("effective_device"),
                    "routing_status": b.get("routing_status"),
                    "routing_reason": b.get("routing_reason"),
                }
    except Exception:
        # Routing is advisory — never let a probe/registry hiccup break the
        # caller (preflight/diagnose must stay responsive — local-first).
        return None
    return None


def gpu_routing_verdict() -> dict:
    """The GpuRouting payload (see api.schemas.GpuRouting) for the active TTS
    engine + this host's compute summary. Used by ``/setup/preflight`` and
    ``/system/diagnose``. Never raises — degrades to a host-only verdict with
    ``routing_status:"none"`` if the active engine can't be resolved."""
    from core.device_caps import detect_host_caps
    try:
        caps = detect_host_caps()
        host_family, vram_gb = caps.family, round(caps.vram_gb, 1)
    except Exception:
        host_family, vram_gb = "cpu", 0.0
    r = active_routing()
    if not r:
        return {
            "engine": None, "effective_device": None,
            "routing_status": "none", "routing_reason": None,
            "host_family": host_family, "vram_gb": vram_gb,
        }
    return {
        "engine": r.get("engine"),
        "effective_device": r.get("effective_device"),
        "routing_status": r.get("routing_status"),
        "routing_reason": r.get("routing_reason"),
        "host_family": host_family, "vram_gb": vram_gb,
    }


def active_backend_id() -> str:
    # Env var > persisted UI choice > default. Env wins so power-users can
    # pin a backend without the Settings picker silently undoing it.
    from core import prefs
    return prefs.resolve("tts_backend", env="OMNIVOICE_TTS_BACKEND", default="omnivoice")


# Cached active backend instance + its id (MM2-01). Without this, every call
# built a fresh instance and the previous engine's VRAM/sidecar leaked until GC
# — measurable when switching engines on an 8 GB MPS Mac (root cause behind the
# #278 comment thread). We now keep one instance per configured backend id and
# call the outgoing engine's unload() before switching.
_active_instance: "TTSBackend | None" = None
_active_instance_id: "str | None" = None
# mlx-audio multiplexes 7+ curated models behind one backend id — a model-only
# switch (same "mlx-audio" id, different curated model) must also invalidate
# the cache, or picking a different model in Settings has no effect until the
# app restarts (#981). Only meaningful when _active_instance_id == "mlx-audio".
_active_mlx_model_key: "str | None" = None


def reset_active_backend() -> None:
    """Unload + clear the cached active backend. For app shutdown and tests.
    Idempotent and best-effort — a raising unload() never propagates."""
    global _active_instance, _active_instance_id, _active_mlx_model_key
    inst = _active_instance
    _active_instance = None
    _active_instance_id = None
    _active_mlx_model_key = None
    if inst is not None:
        try:
            inst.unload()
        except Exception as exc:  # noqa: BLE001
            logger.warning("reset_active_backend: %s.unload() raised: %s",
                           type(inst).__name__, exc)


def ensure_engine_licence(cls) -> None:
    """Refuse a TTS engine whose gated model licences the user has not accepted.

    Checked on every resolution, not only at construction, so revoking
    acceptance also stops an already-cached instance. Raises
    ``ModelLicenceNotAccepted`` before any weights load or sidecar starts.
    """
    from services.model_acceptance import ensure_engine_accepted

    engine_id = getattr(cls, "id", None)
    if not engine_id:
        return
    try:
        identity = cls.configured_identity()
    except Exception:  # noqa: BLE001 — unknown model: gate every model the engine ships
        identity = None
    ensure_engine_accepted(engine_id, identity)


def ensure_active_engine_licence() -> None:
    """:func:`ensure_engine_licence` for the configured engine, before any routing.

    For job entry points that may render remotely and so never reach the local
    instance cache. An unknown engine id is left to the caller's own error.
    """
    from services.omnivoice_runner import effective_engine_id

    try:
        # Check the engine that will actually render: with the MLX runner on,
        # ``omnivoice`` is served by ``omnivoice-mlx`` (another model and
        # licence record), exactly as get_active_tts_backend() maps it.
        cls = get_backend_class(effective_engine_id(active_backend_id()))
    except ValueError:
        return
    ensure_engine_licence(cls)


def shares_engine_instance(cls) -> bool:
    """Whether the active-engine slot follows the shared engine cache for ``cls``.

    One MLX engine per process, and one child process per isolated engine:
    otherwise streaming and Generate would each keep the same model in memory.
    """
    return getattr(cls, "id", None) == "omnivoice-mlx" or hasattr(cls, "sidecar_script")


def get_active_tts_backend(*, model=None) -> TTSBackend:
    """Return the configured backend, reusing a cached instance and releasing
    the previous engine on a switch (MM2-01).

    Rule: the cache tracks the configured backend id. Switching id always
    unload()s the outgoing instance first. For OmniVoice with an explicit
    ``model=`` (caller already holds a loaded model), we return a fresh view
    over the shared singleton rather than caching it — but a switch *away from*
    a different engine still triggers that engine's unload().

    For mlx-audio specifically, the backend id alone doesn't capture *which*
    curated model is loaded (#981) — so we also track the resolved model key
    and treat a model-only change as a switch, reusing the exact same
    unload-and-reconstruct path as an id switch.
    """
    global _active_instance, _active_instance_id, _active_mlx_model_key
    from services.omnivoice_runner import effective_engine_id
    bid = effective_engine_id(active_backend_id())
    cls = get_backend_class(bid)
    # Before the switch below: a refused engine must not unload the working one.
    ensure_engine_licence(cls)

    mlx_model_key = None
    if bid == "mlx-audio":
        from core import prefs
        mlx_model_key = prefs.resolve(
            "mlx_audio_model_id",
            env="OMNIVOICE_MLX_AUDIO_MODEL",
            default=MLXAudioBackend.DEFAULT_MODEL_KEY,
        )

    # Switching engines (or, for mlx-audio, switching curated models): release
    # the outgoing one first. Best-effort so a bad unload() can never block
    # the switch.
    # The same id can also change class: an own-venv install that appears
    # after the in-process instance was cached (_OWN_VENV_SIDECARS) must take
    # over, not leave the stale in-process engine serving it (#4694).
    switching = _active_instance is not None and (
        _active_instance_id != bid
        or (bid == "mlx-audio" and mlx_model_key != _active_mlx_model_key)
        or (cls is not OmniVoiceBackend and type(_active_instance) is not cls)
    )
    if switching:
        try:
            _retire_engine(_active_instance)
        except Exception as exc:  # noqa: BLE001
            logger.warning("engine switch: %s.unload() raised: %s",
                           type(_active_instance).__name__, exc)
        _active_instance = None
        _active_instance_id = None
        _active_mlx_model_key = None

    if cls is OmniVoiceBackend and model is not None:
        # Per-call view over the already-loaded shared singleton; don't cache it
        # (the model lifecycle is owned by model_manager), but the switch above
        # already released any *different* previous engine.
        return OmniVoiceBackend(model=model)

    mlx = bid == "omnivoice-mlx"
    shares_instance = shares_engine_instance(cls)
    if shares_instance and _active_instance_id == bid:
        # The shared cache entry may have been dropped (runner switch) or swept
        # since this slot was filled: follow it, never keep a second copy.
        # Resolve, publish and return under one hold of the cache lock: a
        # Settings thread clearing the slot (drop_engine_instance) cannot land
        # between the identity check and the return, and what is returned is the
        # locally resolved instance, never a re-read of the global.
        stale = None
        with _ENGINE_CACHE_LOCK:
            shared = get_engine_instance(cls)
            if shared is not _active_instance:
                stale = _active_instance
            _active_instance = shared
            _active_instance_id = bid
            _active_mlx_model_key = mlx_model_key
        # A child process dropped from the cache was stopped there, and its
        # ``unload`` goes by engine id: it would stop the shared one instead.
        if stale is not None and mlx:
            _retire_and_stop(stale)
        return shared

    if _active_instance is None or _active_instance_id != bid:
        if cls is OmniVoiceBackend:
            _active_instance = OmniVoiceBackend(model=model)
        elif shares_instance:
            # Published and returned under the cache lock, as above.
            with _ENGINE_CACHE_LOCK:
                shared = _active_instance = get_engine_instance(cls)
                _active_instance_id = bid
                _active_mlx_model_key = mlx_model_key
            return shared
        else:
            _active_instance = cls()
        _active_instance_id = bid
        _active_mlx_model_key = mlx_model_key
    return _active_instance


# ── Shared engine-instance cache ──────────────────────────────────────────
#
# One instance per engine class for the lifetime of the process. It lived in
# ``api/routers/engines.py`` until the worker needed it too: a worker executing
# a remote assignment must reuse the same warm engine the local generate path
# uses, and importing an API router from ``worker/`` would invert the layering
# (``worker/executor.py`` is a translator over ``services/``). The router now
# aliases this dict, so every consumer that already reaches for
# ``engines._ENGINE_INSTANCES`` — engine_memory's eviction, model_lifecycle's
# inventory and unload — keeps operating on the one true cache.
#
# Keyed by CLASS, not by engine id, because registry-sandbox tests rebind ids
# transiently; ``get_engine_instance_for`` resolves an id through
# ``get_backend_class`` so callers can key by id without the cache doing so.
_ENGINE_INSTANCES: dict[type, object] = {}
_ENGINE_CACHE_LOCK = threading.RLock()

# Last use, on the monotonic clock — a wall clock would make an NTP step or a
# laptop resume look like a ten-minute idle and unload a model mid-job.
_ENGINE_LAST_USED: dict[type, float] = {}

# How many jobs are inside an engine right now. A long generation touches the
# cache once at the start, so on elapsed time alone a 40-minute dub looks
# exactly like an abandoned model — and the sweep would unload it out from
# under the thread rendering it.
_ENGINE_IN_USE: dict[type, int] = {}
_RETIRED_ENGINES: dict[type, list[object]] = {}
#: Instances dropped from the cache for good (runner switch, idle sweep). A
#: request that looked one up before the drop must not load it again next to
#: its replacement; it re-resolves instead (see :func:`engine_dropped`).
_DROPPED_ENGINES: "weakref.WeakSet" = weakref.WeakSet()


def _mark_dropped(inst) -> None:
    try:
        _DROPPED_ENGINES.add(inst)
    except TypeError:  # not weak-referenceable (test doubles)
        pass


def engine_dropped(instance) -> bool:
    """True when ``instance`` left the engine cache for good."""
    with _ENGINE_CACHE_LOCK:
        try:
            return instance in _DROPPED_ENGINES
        except TypeError:
            return False


def engine_released(instance) -> bool:
    """True when ``instance`` was dropped and its unload is no longer pending.

    A dropped engine that a request still leases is parked until the lease ends
    and may keep serving it; once released, loading it again would leave a model
    outside the cache that nothing ever frees.
    """
    with _ENGINE_CACHE_LOCK:
        parked = any(old is instance for old in _RETIRED_ENGINES.get(type(instance), ()))
        return engine_dropped(instance) and not parked


def _retire_engine(instance) -> bool:
    """Unload a replaced model once every request holding its class has finished.

    Returns True when the model was unloaded now, False when it was deferred to
    the last lease holder. The unload runs OUTSIDE ``_ENGINE_CACHE_LOCK``: an
    engine's ``unload()`` may wait for its own model lock, which a loader holds
    while it needs the cache lock, so unloading under the cache lock could
    deadlock the two in opposite order (every engine lookup would then block).
    """
    with _ENGINE_CACHE_LOCK:
        # Out of the cache in the same step: a lookup takes a leased engine back
        # from the retired set and otherwise builds a new one. It never gets an
        # engine about to be unloaded.
        if _ENGINE_INSTANCES.get(type(instance)) is instance:
            _ENGINE_INSTANCES.pop(type(instance))
            _mark_dropped(instance)
        if _defer_retirement_locked(instance):
            return False
    instance.unload()
    return True

def _idle_seconds_from_env(name: str, default: float, *, floor: float) -> float:
    """Read a tunable idle duration, ignoring anything unusable.

    These exist so the ten-minute behaviour can be observed in a minute during
    testing instead of a coffee break. A bad value must not change behaviour
    silently, and must never reach zero: a zero threshold unloads an engine the
    instant it goes idle, which on a busy machine means reloading it for every
    request.
    """
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring %s=%r: not a number.", name, raw)
        return default
    if value < floor:
        logger.warning("Ignoring %s=%s: below the %ss floor.", name, value, floor)
        return default
    return value


#: How long an engine may sit unused before its weights are handed back.
#: Override with OMNIVOICE_ENGINE_IDLE_UNLOAD_SECONDS (testing).
ENGINE_IDLE_UNLOAD_SECONDS = _idle_seconds_from_env(
    "OMNIVOICE_ENGINE_IDLE_UNLOAD_SECONDS", 600.0, floor=5.0
)


class EngineBusyError(RuntimeError):
    """A native stream and other generation may not share one engine at once."""


_ENGINE_NATIVE_STREAM: set[type] = set()


@contextmanager
def engine_leased_for(engine_id: str, **kw):
    """Look up the cached engine for ``engine_id`` AND lease it in one step.

    Lookup and lease happen under one hold of the cache lock, so a runner
    switch cannot retire the instance between the two: once this yields, a
    retirement defers the unload (and the broker stop) until the lease ends, and
    a queued job cannot revive an engine that was retired before it started.
    """
    with contextlib.ExitStack() as stack:
        with _ENGINE_CACHE_LOCK:
            inst = get_engine_instance_for(engine_id)
            stack.enter_context(engine_in_use(inst, **kw))
        yield inst


@contextmanager
def engine_in_use(instance, *, now: Optional[float] = None,
                  native: bool = False, yield_to_native: bool = False):
    """Hold an engine against the idle sweep for the duration of one job.

    Leaving on the exit stamp rather than the entry one makes "idle" mean
    "idle since the work finished", which is the only reading under which the
    ten-minute window measures what it claims to.

    ``native=True`` claims the engine for a paused-between-chunks stream and
    fails fast with ``EngineBusyError`` if any other job holds it;
    ``yield_to_native=True`` makes a buffered job fail fast while a native
    stream holds it, so the two never share model/sampler state.
    """
    cls = type(instance)
    with _ENGINE_CACHE_LOCK:
        if native and (_ENGINE_IN_USE.get(cls) or cls in _ENGINE_NATIVE_STREAM):
            raise EngineBusyError(f"{cls.__name__} is busy")
        if yield_to_native and cls in _ENGINE_NATIVE_STREAM:
            raise EngineBusyError(f"{cls.__name__} is streaming")
        if native:
            _ENGINE_NATIVE_STREAM.add(cls)
        _ENGINE_IN_USE[cls] = _ENGINE_IN_USE.get(cls, 0) + 1
    try:
        yield instance
    finally:
        retired = []
        with _ENGINE_CACHE_LOCK:
            if native:
                _ENGINE_NATIVE_STREAM.discard(cls)
            remaining = _ENGINE_IN_USE.get(cls, 1) - 1
            if remaining > 0:
                _ENGINE_IN_USE[cls] = remaining
            else:
                _ENGINE_IN_USE.pop(cls, None)
                retired = _RETIRED_ENGINES.pop(cls, [])
            _ENGINE_LAST_USED[cls] = time.monotonic() if now is None else float(now)
        for old in retired:
            try:
                old.unload()
                if hasattr(old, "shutdown_broker"):
                    old.shutdown_broker()
            except Exception:
                logger.warning("retired engine unload failed", exc_info=True)


def get_engine_instance(cls, *, now: Optional[float] = None):
    """Return the cached singleton instance of ``cls``, creating it once.

    ``SubprocessBackend.__init__`` registers an atexit shutdown hook, so
    re-instantiating per call would leak handler entries — and on real engines,
    an extra sidecar process the first time the lock is acquired. One instance
    per process is the right move.
    """
    ensure_engine_licence(cls)
    stale = None
    with _ENGINE_CACHE_LOCK:
        inst = _ENGINE_INSTANCES.get(cls)
        if inst is not None and _built_for_other_model(cls, inst):
            # A model picked in Settings after this instance was built (mlx-audio's
            # curated models) must take effect; otherwise the old model keeps
            # speaking under the new name. A job still holding it keeps its copy.
            stale = inst
            _mark_dropped(stale)
            inst = None
        if inst is None:
            # A runner switch away and back while a request still holds the
            # engine leaves the first instance retired but alive (loaded model,
            # running broker or child process). Take it back instead of building a second engine
            # and broker next to it; it is only reused when still built for the
            # wanted model.
            retired = _RETIRED_ENGINES.get(cls) or []
            for cand in list(retired):
                shared = hasattr(cand, "shutdown_broker") or hasattr(cls, "sidecar_script")
                if shared and not _built_for_other_model(cls, cand):
                    retired.remove(cand)
                    inst = cand
                    _DROPPED_ENGINES.discard(cand)
                    break
            if not retired:
                _RETIRED_ENGINES.pop(cls, None)
        if inst is None:
            inst = cls()
        _ENGINE_INSTANCES[cls] = inst
        _ENGINE_LAST_USED[cls] = time.monotonic() if now is None else float(now)
    if stale is not None:
        try:
            _retire_engine(stale)
        except Exception as exc:  # noqa: BLE001
            logger.warning("model switch: %s.unload() raised: %s", type(stale).__name__, exc)
    return inst


def drop_engine_instance(engine_id: str) -> bool:
    """Forget the cached instance of ``engine_id`` and free what it holds.

    Used when a runner switch makes an engine unreachable (omnivoice-mlx after
    switching back to PyTorch), so its model and batching thread do not stay
    resident. Clears the active-engine slot too when it holds that engine, so
    the next request of either path builds one new instance instead of one
    path reloading the dropped copy next to it. A request still using the
    engine finishes first; only an idle engine also has its broker stopped
    (it is recreated lazily if reused). Returns True when an instance was
    dropped.
    """
    global _active_instance, _active_instance_id, _active_mlx_model_key
    dropped: list = []
    idle: list = []
    with _ENGINE_CACHE_LOCK:
        for cls in [c for c, i in _ENGINE_INSTANCES.items() if getattr(i, "id", None) == engine_id]:
            dropped.append(_ENGINE_INSTANCES.pop(cls))
            _ENGINE_LAST_USED.pop(cls, None)
        active = _active_instance
        if active is not None and (
                _active_instance_id == engine_id or getattr(active, "id", None) == engine_id):
            _active_instance = None
            _active_instance_id = None
            _active_mlx_model_key = None
            if not any(i is active for i in dropped):
                dropped.append(active)
        # Decide each instance's fate in the SAME lock hold that removed it: a
        # leased engine goes straight into the retired set, so a concurrent
        # get_engine_instance() finds it there and takes it back instead of
        # building a second engine and broker next to it while it still renders.
        for inst in dropped:
            _mark_dropped(inst)
            if not _defer_retirement_locked(inst):
                idle.append(inst)
    # The unload and broker stop never run under the cache lock (see
    # _retire_engine): unload() may wait for the model lock.
    for inst in idle:
        _stop_idle(inst)
    return bool(dropped)


def _defer_retirement_locked(inst) -> bool:
    """Park ``inst`` in the retired set when a job still holds its class.

    Caller holds ``_ENGINE_CACHE_LOCK``. Returns True when deferred (the last
    lease holder unloads it and stops its broker), False when it is idle and
    the caller must stop it after releasing the lock.
    """
    if not _ENGINE_IN_USE.get(type(inst)):
        return False
    retired = _RETIRED_ENGINES.setdefault(type(inst), [])
    if not any(old is inst for old in retired):
        retired.append(inst)
    return True


def _stop_idle(inst) -> None:
    """Unload an idle dropped engine and stop its batching thread. Never raises."""
    try:
        inst.unload()
        if hasattr(inst, "shutdown_broker"):
            inst.shutdown_broker()
    except Exception as exc:  # noqa: BLE001
        logger.warning("drop %s: %s", getattr(inst, "id", type(inst).__name__), exc)


def _retire_and_stop(inst) -> None:
    """Retire ``inst`` and, when no job holds it, stop its batching thread too."""
    try:
        # Never unload under the cache lock (see _retire_engine); the return
        # value says whether the unload ran now or waits for a lease holder.
        if _retire_engine(inst) and hasattr(inst, "shutdown_broker"):
            inst.shutdown_broker()
    except Exception as exc:  # noqa: BLE001
        logger.warning("drop %s: %s", getattr(inst, "id", type(inst).__name__), exc)


def _built_for_other_model(cls, inst) -> bool:
    try:
        wanted = cls.configured_identity()
    except Exception:  # noqa: BLE001 — a preference read must never block synthesis
        return False
    return wanted is not None and wanted != inst.built_identity()


def get_engine_instance_for(engine_id: str, *, now: Optional[float] = None):
    """Cached instance of the TTS engine registered under ``engine_id``.

    Deliberately NOT :func:`get_active_tts_backend`: callers provide the exact
    engine identity instead of resolving the current Settings preference.
    """
    return get_engine_instance(get_backend_class(engine_id), now=now)


def release_idle_engines(
    idle_seconds: float = ENGINE_IDLE_UNLOAD_SECONDS,
    *,
    now: Optional[float] = None,
) -> list[str]:
    """Unload and drop every cached engine unused for ``idle_seconds``.

    Least-recently-used first, so a sweep cut short by a raising ``unload()``
    has already freed the coldest engine. Never raises: a stuck unload must not
    take down the loop that called it. Returns the engine ids released.
    """
    stamp = time.monotonic() if now is None else float(now)
    pending: list[tuple[str, object]] = []
    with _ENGINE_CACHE_LOCK:
        # Entries other consumers popped straight out of the cache
        # (engine_memory's eviction, model_lifecycle's unload) would otherwise
        # pin a stale class.
        for cls in [c for c in _ENGINE_LAST_USED if c not in _ENGINE_INSTANCES]:
            _ENGINE_LAST_USED.pop(cls, None)
        coldest_first = sorted(
            _ENGINE_INSTANCES, key=lambda c: _ENGINE_LAST_USED.get(c, 0.0)
        )
        for cls in coldest_first:
            if _ENGINE_IN_USE.get(cls):
                continue
            # An instance put here by some other path has no timestamp; start
            # its clock now rather than leaving it resident forever.
            last_used = _ENGINE_LAST_USED.setdefault(cls, stamp)
            if stamp - last_used < idle_seconds:
                continue
            inst = _ENGINE_INSTANCES.pop(cls, None)
            _ENGINE_LAST_USED.pop(cls, None)
            if inst is not None:
                _mark_dropped(inst)
                pending.append((getattr(cls, "id", cls.__name__), inst))

    released: list[str] = []
    for engine_id, inst in pending:
        try:
            inst.unload()
            # The instance left the cache: stop its batching thread too, so
            # neither the thread nor anything it still references outlives it.
            if hasattr(inst, "shutdown_broker"):
                inst.shutdown_broker()
        except Exception as exc:  # noqa: BLE001
            logger.warning("idle unload: %s.unload() raised: %s", engine_id, exc)
        released.append(engine_id)
    if released:
        logger.info("Released %d idle engine(s): %s", len(released), ", ".join(released))
    return released


def release_idle_resident_servers(idle_seconds: float) -> list[str]:
    """Stop idle out-of-process model servers an engine keeps between requests.

    Reaches the active instance as well as the engine cache, because
    generation holds its engine in ``_active_instance``, which the cache sweep
    above never sees. Never raises: it runs inside the idle worker.
    """
    with _ENGINE_CACHE_LOCK:
        held = [i for i in (_active_instance, *_ENGINE_INSTANCES.values()) if i is not None]
    released: list[str] = []
    for inst in dict.fromkeys(held):
        hook = getattr(inst, "release_if_idle", None)
        if hook is None:
            continue
        try:
            if hook(idle_seconds):
                released.append(getattr(type(inst), "id", type(inst).__name__))
        except Exception:  # noqa: BLE001
            logger.warning("idle resident-server release failed", exc_info=True)
    return released


# ── Shared generation-time engine resolution (issue #312 class) ───────────
#
# dub_generate.py and batch.py used to call services.model_manager.get_model()
# directly, hardcoding OmniVoice regardless of the engine selected in
# Model Catalogue — a SILENT fallback: pick VoxCPM2, dub anyway with
# OmniVoice, no error. This is the single resolution path both routers now
# call instead, mirroring generation.py's /generate resolution (engine id →
# is_available() → routing gate) plus a voice-cloning capability gate that
# /generate doesn't need (OmniVoice's native path always clones).


async def resolve_generation_backend(
    *, require_cloning: bool = False, cloning_purpose: str = "dubbing",
) -> TTSBackend:
    """Resolve + validate the active TTS engine for a generation call.

    Returns the live backend instance (:func:`get_active_tts_backend`) —
    cached, and properly unload()ed on an engine switch. Raises ``ValueError``
    with an actionable message (never silently falls back to OmniVoice) when:

      * the configured engine id is unknown (bad env var / stale pref),
      * the engine reports itself unavailable (``is_available()``),
      * the engine needs an accelerator this host lacks and has no CPU path
        (``routing_status == "unavailable"``),
      * ``require_cloning`` is True and the resolved backend can't clone
        from reference audio (``supports_cloning`` False) — checked on the
        live *instance*, not the class, so a model-dependent adapter like
        MLX-Audio (Kokoro vs. CSM) is judged by what's actually loaded.
    """
    from services.omnivoice_runner import effective_engine_id
    engine_id = effective_engine_id(active_backend_id())
    try:
        backend_cls = get_backend_class(engine_id)
    except ValueError as e:
        raise ValueError(
            f"Active TTS engine '{engine_id}' is not a recognized backend ({e}). "
            "Check Model Catalogue or the OMNIVOICE_TTS_BACKEND env var."
        ) from e

    ensure_engine_licence(backend_cls)
    try:
        # An engine's first probe can import its entire inference runtime.
        ok, msg = await asyncio.to_thread(backend_cls.is_available)
    except Exception as exc:  # noqa: BLE001 — surface as an actionable ValueError
        ok, msg = False, f"{type(exc).__name__}: {exc}"
    if not ok:
        raise ValueError(f"TTS engine '{engine_id}' is not available: {_mask_hf_tokens(msg)}")

    from core.device_caps import detect_host_caps
    from services.engine_routing import runtime_compute_profile_async
    routing = await runtime_compute_profile_async(
        backend_cls, detect_host_caps()
    )
    if routing["routing_status"] == "unavailable":
        raise ValueError(routing["routing_reason"])

    _model = None
    if backend_cls is OmniVoiceBackend:
        # OmniVoice needs its model pre-loaded before construction: called
        # from an async context, OmniVoiceBackend._ensure_loaded() refuses to
        # bootstrap its own event loop (see its docstring) — same reason
        # generation.py's /generate special-cases this backend.
        from services.model_manager import get_model
        _model = await get_model()
    backend = get_active_tts_backend(model=_model)

    if require_cloning and not getattr(backend, "supports_cloning", True):
        raise ValueError(cloning_unavailable_detail(engine_id, backend, cloning_purpose))

    return backend


def voice_conversion_engine_ids() -> list[str]:
    """Registered engines whose effective class converts speech to speech."""
    return [
        bid for bid, cls in _REGISTRY.items()
        if getattr(_effective_backend_class(bid, cls), "supports_voice_conversion", False) is True
    ]


VOICE_CONVERSION_MISSING = (
    "Keep my delivery needs an engine that converts a recording directly. "
    "Install CosyVoice 3 from Model Catalogue → Engines, or turn off Keep my "
    "delivery to re-speak the text instead."
)


# ── PEP 562 lazy attribute re-export ───────────────────────────────────────
#
# Allows ``from services.tts_backend import IndexTTS2Backend`` to keep
# working even though the class itself lives in ``engines.indextts``.
# Triggers the engines.indextts import on first attribute access, which
# is after this module has finished loading — so no import cycle.

def __getattr__(name: str):  # pragma: no cover - exercised via tests
    if name in _LAZY_REGISTRY:
        return _REGISTRY[name if name in _REGISTRY else None]
    if name == "IndexTTS2Backend":
        return _REGISTRY["indextts2"]
    if name == "AudioCPPBackend":
        return _REGISTRY["audiocpp"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
