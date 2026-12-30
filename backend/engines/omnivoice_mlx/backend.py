"""OmniVoice MLX backend — Apple-Silicon batch TTS via mlx-audio.

Same model and voices as the in-process ``omnivoice`` (PyTorch) engine, but
runs on Apple MLX through ``mlx_audio``'s native ``Model.generate`` /
``Model.generate_batch`` so concurrent requests can be batched into one GPU
pass instead of refused with 429.

Design notes:
  * NO monkey-patching of mlx_audio, no ``mlx_audio.server``, no webrtcvad:
    ``Model.generate`` and ``Model.generate_batch`` are called exactly as shipped.
  * ONE ``threading.Lock`` owns every model call (load included). The
    batch broker (services/mlx_batch_broker.py) sits above it: only the broker
    thread calls the model; request threads submit and wait on futures.
  * Reference tokens are cached in a bounded LRU keyed by
    ``(abs ref path, mtime, ref_text)`` via mlx-audio's own
    ``create_voice_clone_prompt``, so the
    clip is NOT cut to 10 s while the full transcript is kept.
  * ``ref_text`` ALWAYS accompanies ``ref_tokens`` (generate and
    generate_batch alike): mlx-audio prepends it to the text tokens
    (``_combine_text``, omnivoice.py:24-27, used at :198) whether or not the
    reference came as tokens, so the transcript of the clip is required.
  * ``speed`` has no mlx-audio equivalent: it is never passed into the model
    call. Like PyTorch OmniVoice it is folded into the target duration
    estimate (``_target_duration_s``); an explicit ``duration`` wins.
  * ``postprocess_output`` and ``denoise`` are accepted but IGNORED (mlx-audio
    has no equivalent; ``postprocess_output`` only splits batch groups). The
    PyTorch engine applies both, so clip edges and leading/trailing silence
    can differ between the two runners.
  * Model id from ``OMNIVOICE_MLX_OMNIVOICE_MODEL`` (deliberately distinct
    from ``OMNIVOICE_MLX_AUDIO_MODEL``, the Qwen3-TTS mlx-audio engine),
    default ``mlx-community/OmniVoice-bf16``. No hard-coded user paths.
"""
from __future__ import annotations

import copy
import logging
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

import torch

from services.expression import OMNIVOICE_INLINE_TAGS
from services.mlx_batch_broker import MLXBatchBroker, env_max_batch
from services.pronunciation import OMNIVOICE_PHONEME_FORMATS
from services.tts_backend import TTSBackend

# The recognizer (MLX Whisper) is not safe to load or run from several threads
# at once (cold concurrent requests segfaulted); one at a time, process-wide.
_ref_asr_lock = threading.Lock()

logger = logging.getLogger("omnivoice.mlx")

#: Env var naming the model (HF repo id or a local snapshot path).
MODEL_ENV = "OMNIVOICE_MLX_OMNIVOICE_MODEL"
DEFAULT_MODEL = "mlx-community/OmniVoice-bf16"

#: Bounded LRU of reference-token prompts. Keyed by (abs path, mtime, ref_text).
_REF_CACHE_MAX = 64

#: Batch width cap: ONE value for the engine and the broker (default 8, the
#: mlx-audio Model.generate_batch default); env override for tuning.
_MAX_BATCH_SIZE = env_max_batch()

#: Reference-clip trim ceiling, matching the PyTorch engine's best-window
#: behaviour (omnivoice.utils.audio.CLONE_REF_TEXT_MAX_SECONDS = 15 s).
_REF_AUDIO_MAX_DURATION_S = 15.0

#: The PyTorch engine splits speech longer than 30 s into pieces of about 15 s;
#: mlx-audio does not. In one pass a cloned voice loses most words at 50 s and
#: ends in noise (#5127).
_LONG_SPEECH_S = 30.0
_PIECE_S = 15.0
#: Silence ``cross_fade_chunks`` puts between two pieces.
_JOIN_S = 0.1
#: Shortest piece a sentence is cut into. A wrong reference transcript can make
#: any sentence look minutes long; cutting it word by word would sound worse.
_MIN_WORD_CUT_CHARS = 60


def _split_between_words(text: str, size: int) -> list[str]:
    """Pieces of at most ``size`` characters, cut at spaces and never inside a
    ``[tag]``. Text written without spaces is cut at ``size``, never between a
    letter and its tone or vowel mark."""
    from services.chunked_tts import _safe_hard_cut

    units = []
    for unit in re.findall(r"\[[^\[\]]*\]\s*|[^\s\[]+\s*|\s+|\[", text):
        while unit[0] != "[" and len(unit.rstrip()) > size:
            cut = _safe_hard_cut(unit, size) + 1
            units.append(unit[:cut])
            unit = unit[cut:]
        units.append(unit)
    pieces = [""]
    for unit in units:
        if pieces[-1] and len((pieces[-1] + unit).rstrip()) > size:
            pieces.append("")
        pieces[-1] += unit
    return [piece.strip() for piece in pieces if piece.strip()]


class _PreparedRef:
    """A reference clip resolved in the request thread (no model needed)."""

    __slots__ = ("key", "audio", "text", "owned")

    def __init__(self, key, audio=None, text=None, owned=None):
        self.key, self.audio, self.text, self.owned = key, audio, text, owned


class _SpeechItem:
    """One queued clip. ``tokens``/``ref_text`` are filled on the broker thread."""

    def __init__(self, *, text, ref, lang, instruct, speed, duration,
                 num_step, guidance, seed, post):
        self.text, self.ref, self.lang, self.instruct = text, ref, lang, instruct
        self.speed, self.duration = speed, duration
        self.num_step, self.guidance, self.seed, self.post = num_step, guidance, seed, post
        self.bundle_seed = None  # one shared seed for an explicit batch
        self.tokens = None
        self.ref_text = None

    @property
    def group_key(self):
        """Items sharing this key may share one ``generate_batch`` call
        (num_steps and guidance_scale are per-call scalars in mlx-audio).
        A per-request seed cannot be shared: that item runs alone (None)."""
        if self.seed is not None:
            return None
        return (self.num_step, self.guidance, self.post, self.bundle_seed)


class OmniVoiceMLXBackend(TTSBackend):
    """OmniVoice on Apple MLX (mlx-audio), with native batch generation.

    Exposed as engine id ``omnivoice-mlx``. Availability: Apple Silicon with
    ``mlx_audio`` importable (same gate as the mlx-audio adapter).
    """

    id = "omnivoice-mlx"
    display_name = "OmniVoice MLX (Apple Silicon, batched, mlx-audio)"
    instruct_vocabulary = "tags"
    # mlx-audio tokenizes the text as PyTorch OmniVoice does (same tokenizer,
    # same reaction-tag split), so inline CMU markup and reactions both reach
    # the model.
    inline_tags = OMNIVOICE_INLINE_TAGS
    phoneme_formats = OMNIVOICE_PHONEME_FORMATS
    supports_voice_design = True
    supports_generation_seed = True
    gpu_compat = ("mps", "cpu")
    # Same reference semantics as the PyTorch OmniVoice engine.
    max_ref_seconds = 20.0
    ref_strategy = "best_window"
    # mlx-audio's OmniVoice generate() takes num_steps / guidance_scale.
    supports_num_step = True
    supports_guidance_scale = True

    _DEFAULT_SAMPLE_RATE = 24000

    def __init__(self):
        # ONE owner for every model call (load + generate + batch).
        self._model_lock = threading.Lock()
        self._model = None
        # Bounded LRU: (abs_path, mtime, ref_text) -> ref_tokens mlx array.
        self._ref_cache: "OrderedDict[tuple, object]" = OrderedDict()
        self._ref_cache_lock = threading.Lock()
        # Broker thread = the only caller of the model (created lazily).
        self._broker: "MLXBatchBroker | None" = None
        self._broker_lock = threading.RLock()
        self._model_id = os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    @classmethod
    def cache_identity(cls) -> str:
        """Saved chapters from before long text was split can be noise: render them again."""
        return "omnivoice-mlx:split-long-text"

    @property
    def supported_languages(self) -> list[str]:
        # OmniVoice advertises 600+ zero-shot — "multi" is the honest tag.
        return ["multi"]

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        # Platform gate FIRST, before importing the package (same as the
        # mlx-audio adapter #390): a stray mlx wheel on Linux/Windows/mac-Intel
        # must never report available.
        from core.device_caps import mlx_supported

        ok, why = mlx_supported()
        if not ok:
            return False, why
        try:
            import mlx_audio  # noqa: F401
        except (ImportError, OSError, RuntimeError) as e:
            return False, (
                f"mlx-audio unavailable: {e}. This backend is Apple Silicon "
                "only — available on mac-ARM dev installs."
            )
        return True, "ready"

    # ── Model loading ────────────────────────────────────────────────────

    def _ensure_loaded(self):
        """Load the model lazily via mlx-audio's own loader, under the lock.

        Called with ``self._model_lock`` already held by the public entry
        points (generate / generate_batch), so this never re-acquires.
        """
        if self._model is not None:
            return self._model
        from mlx_audio.tts.utils import load_model
        from services.model_manager import bound_mlx_cache

        bound_mlx_cache()
        target = self._model_id
        # Log a label, never the resolved path: the cache or a local snapshot
        # lives under the user's home directory.
        label = os.path.basename(str(target).rstrip("/\\")) or "model"
        load_kwargs = {}
        logger.info("Loading OmniVoice MLX model %s", label)
        try:
            # A repo id resolves to the installed local snapshot, never a fresh
            # download (same discipline as the mlx-audio adapter #3776). It is
            # the snapshot the runner's own installed check accepts.
            if not os.path.exists(target):
                from api.routers.setup.models import installed_snapshot_path
                from services.tts_backend import _installed_tts_snapshot
                from mlx_audio.utils import get_model_name_parts

                load_kwargs["model_name_parts"] = get_model_name_parts(target)
                target = Path(installed_snapshot_path(target) or _installed_tts_snapshot(target))
            self._model = load_model(target, **load_kwargs)
        except Exception as exc:
            from services.omnivoice_runner import mark_load_failed

            mark_load_failed(type(exc).__name__)
            raise
        return self._model

    def unload(self) -> None:
        """Release the model and the reference cache (engine-switch contract)."""
        # The model lock is held by the broker thread for a whole batch, so
        # this waits for the in-flight batch instead of freeing it mid-run.
        with self._model_lock:
            self._model = None
            with self._ref_cache_lock:
                self._ref_cache.clear()
            # Every drop path calls unload(), so the worker thread ends with
            # it. Busy (queued work) keeps it: those items reload lazily.
            with self._broker_lock:
                if self._broker is not None and self._broker.shutdown_if_idle():
                    self._broker = None
        return None

    # ── Reference-token LRU ──────────────────────────────────────────────

    def _prepare_ref(self, ref_audio, ref_text):
        """Resolve one reference clip WITHOUT touching the model.

        Runs in the REQUEST thread, before the item is queued: validates the
        path and, on a cache miss, runs the shared ``omnivoice_inline_reference``
        (it may rank passages with the recognizer, slow CPU/ASR work that must
        not run on the thread that owns the model). Returns None (no
        reference) or a ``_PreparedRef``.
        """
        if ref_audio is None:
            # No reference: ref_text must NOT reach the model (mlx-audio
            # _combine_text would prepend it to the spoken text).
            return None
        if not isinstance(ref_audio, (str, os.PathLike)):
            # mlx-audio can take a raw mx.array, but with no resample, no
            # 15 s window and no transcript trimming; refuse instead of
            # silently generating an unconditioned voice.
            raise ValueError(
                "omnivoice-mlx ref_audio must be a file path, got "
                f"{type(ref_audio).__name__}"
            )
        path = os.path.abspath(str(ref_audio))
        try:
            mtime = os.path.getmtime(path)
        except OSError as e:
            raise ValueError(
                f"omnivoice-mlx reference audio not readable: {path} ({e})"
            ) from e
        key = (path, mtime, ref_text)
        with self._ref_cache_lock:
            if key in self._ref_cache:
                return _PreparedRef(key)
        from services.tts_backend import omnivoice_inline_reference

        with _ref_asr_lock:
            audio, text, owned = omnivoice_inline_reference(path, ref_text)
        return _PreparedRef(key, audio, text, owned)

    @staticmethod
    def _drop_ref(prep) -> None:
        """Delete a prepared reference's temp window if it was never encoded."""
        owned = getattr(prep, "owned", None)
        if owned:
            prep.owned = None
            try:
                os.remove(owned)
            except OSError:
                logger.debug("failed to remove reference window")

    def _tokens_for(self, prep):
        """``(ref_tokens, ref_text)`` for a prepared reference, via the LRU.

        Only the broker thread (or a test) calls this, with the model lock
        held: it needs the audio tokenizer. Keyed by (abs path, mtime, raw
        ref_text) so an edited clip or corrected transcript misses.
        """
        if prep is None:
            return None, None
        with self._ref_cache_lock:
            cached = self._ref_cache.get(prep.key)
            if cached is not None:
                self._ref_cache.move_to_end(prep.key)
        if cached is not None:
            self._drop_ref(prep)  # duplicate miss: its temp window is unused
            return cached
        from mlx_audio.tts.models.omnivoice.utils import create_voice_clone_prompt

        audio, text = prep.audio, prep.text
        if audio is None:
            # Was a cache hit at prepare time, evicted or unloaded since (rare).
            from services.tts_backend import omnivoice_inline_reference

            with _ref_asr_lock:
                audio, text, prep.owned = omnivoice_inline_reference(
                    prep.key[0], prep.key[2])
        try:
            tokens = create_voice_clone_prompt(
                audio,
                tokenizer=self._ensure_loaded().audio_tokenizer,
                ref_text=text,
                max_duration_s=_REF_AUDIO_MAX_DURATION_S,
            )
        finally:
            self._drop_ref(prep)
        with self._ref_cache_lock:
            self._ref_cache[prep.key] = (tokens, text)
            while len(self._ref_cache) > _REF_CACHE_MAX:
                self._ref_cache.popitem(last=False)
        return tokens, text

    # ── Parameter mapping ────────────────────────────────────────────────

    @staticmethod
    def _lang_id(language) -> str:
        """Language name or id -> OmniVoice id, "None" when unset/unknown.

        Same resolution as the PyTorch engine (``_resolve_language``).
        """
        if language is None or str(language).strip().lower() in ("", "auto"):
            return "None"
        from omnivoice.models.omnivoice import _resolve_language

        return _resolve_language(str(language).strip()) or "None"

    @staticmethod
    def _expand(value, n: int, name: str) -> list:
        """Per-item list of length n from a scalar or an n-item list."""
        if isinstance(value, (list, tuple)):
            if len(value) != n:
                raise ValueError(
                    f"omnivoice-mlx generate_batch: {name} has "
                    f"{len(value)} items for {n} texts"
                )
            return list(value)
        return [value] * n

    # ── Duration (same rule as the PyTorch engine) ────────────────────────

    _TOKENS_PER_SEC = 25.0  # OmniVoice audio tokenizer frame rate (24 kHz / 960)

    def _target_duration_s(self, text, ref_text, ref_tokens, speed, explicit):
        """Seconds of audio to ask for.

        mlx-audio's own default estimates against a fixed reference
        ("Nice to meet you.", 25 tokens) and pads by 1.15, which ignores the
        cloned voice's pace and overshoots. PyTorch OmniVoice estimates from
        the real reference text/token count and divides by ``speed``; do the
        same here and pass the result as ``duration_s``. An explicit duration
        wins and ``speed`` is ignored, exactly as in PyTorch.
        """
        if explicit is not None:
            return float(explicit)
        from mlx_audio.tts.models.omnivoice.duration import RuleDurationEstimator

        if ref_tokens is None or not ref_text:
            ref_text, n_ref = "Nice to meet you.", 25
        else:
            n_ref = int(ref_tokens.shape[0])
        est = RuleDurationEstimator().estimate_duration(text, ref_text, n_ref)
        if speed and float(speed) > 0 and float(speed) != 1.0:
            est = est / float(speed)
        return max(1, int(est)) / self._TOKENS_PER_SEC

    @staticmethod
    def _norm_speed(speed) -> float:
        """None (or missing) means normal speed."""
        return 1.0 if speed is None else float(speed)

    # ── Audio finalization ───────────────────────────────────────────────

    @staticmethod
    def _to_tensor(audio, sr: int) -> torch.Tensor:
        """Normalize one mlx-audio GenerationResult audio to a (1, n) float32
        tensor at the engine sample rate."""
        import numpy as np

        arr = getattr(audio, "audio", audio)
        if hasattr(arr, "numpy"):
            arr = arr.numpy()
        arr = np.asarray(arr, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        elif arr.ndim == 2 and arr.shape[0] > 1:
            arr = arr.mean(axis=0, keepdims=True)
        rate = getattr(audio, "sample_rate", sr) or sr
        if rate != sr:
            from mlx_audio.utils import resample_audio

            arr = np.asarray(
                resample_audio(arr, rate, sr, axis=-1), dtype=np.float32
            )
            if arr.ndim == 1:
                arr = arr.reshape(1, -1)
        return torch.from_numpy(arr).float()

    # ── Generation (every model call runs on the broker thread) ──────────

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def _get_broker(self) -> MLXBatchBroker:
        with self._broker_lock:
            if self._broker is None:
                self._broker = MLXBatchBroker(
                    self.run_items,
                    max_batch=_MAX_BATCH_SIZE,  # one constant for engine + broker
                    on_discard=lambda item: self._drop_ref(item.ref),
                    hold=self._render_lease,
                )
            return self._broker

    def _current(self) -> "OmniVoiceMLXBackend":
        """This engine, or the cached one when this one was already released.

        A request can look the engine up, wait on something else, and get here
        after a runner switch or idle sweep freed it (``engine_released``).
        Call it inside ``engine_in_use``: a drop from then on waits for the lease.
        """
        from services.tts_backend import engine_released, get_engine_instance

        return get_engine_instance(type(self)) if engine_released(self) else self

    def _enqueue(self, put):
        """Queue on the live broker; atomic against unload() retiring it."""
        from services.tts_backend import engine_in_use

        with engine_in_use(self):
            live = self._current()
            with live._broker_lock:
                return put(live._get_broker())

    def shutdown_broker(self) -> None:
        with self._broker_lock:
            broker, self._broker = self._broker, None
        if broker is not None:
            broker.shutdown()

    def ensure_ready(self) -> None:
        """Load on the broker thread, the only thread that touches the model."""
        # Hold an engine lease across the cold load: a runner switch that
        # retires this engine meanwhile defers unload() until the load
        # finishes, so unload (waiting for _model_lock, held by the load)
        # and the load never wait on each other.
        from services.tts_backend import engine_in_use

        with engine_in_use(self):
            live = self._current()
            if live._model is None:
                live._enqueue(lambda b: b.call(live._load_locked)).result()

    def _load_locked(self) -> None:
        # Returns nothing: the broker's control future must not keep a second
        # reference to the weights after unload().
        with self._model_lock:
            self._ensure_loaded()

    def _make_item(self, text: str, kw: dict) -> "_SpeechItem":
        """Everything that needs no model: language, instruct, reference."""
        self._check_language(kw.get("language"))
        instruct = kw.get("instruct")
        if instruct:
            from services.instruct_safety import tag_safe_instruct

            instruct = tag_safe_instruct(instruct)
        duration = kw.get("duration")
        return _SpeechItem(
            text=text,
            ref=self._prepare_ref(kw.get("ref_audio"), kw.get("ref_text")),
            lang=self._lang_id(kw.get("language")),
            instruct=instruct or None,
            speed=self._norm_speed(kw.get("speed")),
            duration=None if duration is None else float(duration),
            num_step=int(kw.get("num_step", 16)),
            guidance=float(kw.get("guidance_scale", 2.0)),
            seed=kw.get("seed"),
            post=kw.get("postprocess_output"),
        )

    def submit_speech(self, text: str, **kw):
        """Queue one clip on the broker; returns a Future of a (1, n) tensor.

        Blocking part (reference ASR on a cache miss) runs in the calling
        thread; call it from a worker thread, not the event loop. Raises
        BrokerQueueFull when the bounded queue is full (HTTP 429).
        """
        item = self._make_item(text, kw)
        try:
            return self._enqueue(lambda b: b.submit(item, item.group_key))
        except BaseException:
            self._drop_ref(item.ref)
            raise

    def generate(self, text: str, **kw) -> torch.Tensor:
        """Synthesize one clip. Returns a (1, n_samples) float tensor.

        In a guarded pool job the wait stops when the job is abandoned
        (timeout, client gone) and the queued item is cancelled, so it neither
        renders later nor keeps a broker slot.
        """
        from services.mlx_batch_broker import wait_results

        return wait_results([self.submit_speech(text, **kw)], "MLX TTS request")[0]

    def generate_batch(self, texts: list[str], **kw) -> list[torch.Tensor]:
        """Batched generation for explicit batch callers (dub, batch jobs).

        Per-item lists are expanded and queued as one atomic bundle, so the
        broker batches them (and anything else waiting) in one GPU pass.
        Output order matches input order (futures, never list position).

        Seed note: output for a seed is reproducible only for the same batch
        composition. Bundles sharing one seed share a group key, and a bundle
        larger than the room left in a batch is split across waves and
        reseeded per wave. Seeded single requests run alone.
        """
        if not texts:
            return []
        n = len(texts)
        cols = {name: self._expand(kw.get(name), n, name) for name in (
            "language", "instruct", "ref_audio", "ref_text", "speed", "duration")}
        # Seeded items run alone, each seeded with mx.random.seed.
        shared = {k: v for k, v in kw.items() if k not in cols}
        items = []
        try:
            for i, text in enumerate(texts):
                item_kw = dict(shared, **{k: c[i] for k, c in cols.items()})
                items.append(self._make_item(text, item_kw))
            seeds = {it.seed for it in items}
            if len(seeds) == 1 and None not in seeds:
                for it in items:
                    it.bundle_seed, it.seed = it.seed, None
            futs = self._enqueue(lambda b: b.submit_many(
                items, [it.group_key for it in items]))
        except BaseException:
            for it in items:
                self._drop_ref(it.ref)
            raise
        from services.mlx_batch_broker import wait_results

        return wait_results(futs, "MLX TTS batch")

    # ── Broker-thread side (the ONLY code that calls the MLX model) ──────

    def _render_lease(self):
        """Engine lease the broker thread holds for one group (and its retries).

        Taken outside ``_model_lock``, as ``ensure_ready`` does for a cold
        load. A caller whose guarded job was abandoned stops waiting and drops
        its own lease while the render goes on; without this lease an eviction
        or runner switch could call ``unload()`` under the engine-cache lock,
        and that ``unload()`` would wait on ``_model_lock`` for the whole
        render. Held across the broker's single-item retries too, so a retired
        engine is never reloaded between a failed batch and its retries.
        """
        from services.tts_backend import engine_in_use

        return engine_in_use(self)

    def run_items(self, items: list) -> list:
        """Run one compatible group; a result per item (tensor or Exception).

        A bad reference fails only its own item; a model-level error raises
        and the broker retries the items singly once.

        The broker holds :meth:`_render_lease` around the whole group,
        retries included.
        """
        out: list = [None] * len(items)
        ready = []
        with self._model_lock:
            try:
                model = self._ensure_loaded()
            except Exception as e:  # noqa: BLE001 - per item, no retry storm
                for it in items:
                    self._drop_ref(it.ref)
                return [e] * len(items)
            for i, it in enumerate(items):
                try:
                    it.tokens, it.ref_text = self._tokens_for(it.ref)
                    ready.append(i)
                except Exception as e:  # noqa: BLE001 - this item only
                    self._drop_ref(it.ref)
                    out[i] = e
            pieces = {i: self._split_long(items[i]) for i in ready}
            short = [i for i in ready if len(pieces[i]) == 1]
            if short:
                clips = self._run_group(model, [items[i] for i in short])
                for i, clip in zip(short, clips):
                    out[i] = clip
            for i in ready:
                if len(pieces[i]) > 1:
                    out[i] = self._run_pieces(model, pieces[i])
        return out

    def _split_long(self, it) -> list:
        """The item, or its text in pieces of about 15 s when it would exceed 30 s.

        Same thresholds and splitter as PyTorch OmniVoice's own long-text path.
        That one cuts only at punctuation, so a sentence that is still too long
        (a transcript without any) is cut between words, never inside a tag.
        """
        total = self._item_duration(it)
        if total <= _LONG_SPEECH_S:
            return [it]
        from omnivoice.utils.text import chunk_text_punctuation

        chars_per_s = len(it.text) / total
        piece_len = max(1, int(_PIECE_S * chars_per_s))
        cut_len = max(piece_len, _MIN_WORD_CUT_CHARS)
        texts = []
        for text in chunk_text_punctuation(text=it.text, chunk_len=piece_len, min_chunk_len=3):
            if len(text) > 2 * cut_len:
                texts += _split_between_words(text, cut_len)
            else:
                texts.append(text)
        if len(texts) < 2:
            return [it]
        size = sum(len(t) for t in texts)
        speech = max(total - _JOIN_S * (len(texts) - 1), total / 2)
        pieces = []
        for text in texts:
            piece = copy.copy(it)
            piece.text = text
            if it.duration is not None:
                # A requested total length is shared out by text length.
                piece.duration = speech * len(text) / size
            pieces.append(piece)
        return pieces

    def _run_pieces(self, model, pieces: list) -> torch.Tensor:
        """Render one long text's pieces and join them, in one voice.

        One at a time, as PyTorch does: in a batch mlx-audio pads the shorter
        last piece, which garbled its final words, and it was not faster.
        """
        from omnivoice.utils.audio import cross_fade_chunks

        clips = self._run_group(model, pieces[:1])
        if pieces[0].tokens is None:
            # No reference: the first piece is the voice of the others, or each
            # would pick its own.
            voice = self._encode_clip(model, clips[0])
            for piece in pieces[1:]:
                piece.tokens, piece.ref_text = voice, pieces[0].text
                # That voice already has the requested speed.
                piece.speed = 1.0
        for piece in pieces[1:]:
            clips += self._run_group(model, [piece])
        return cross_fade_chunks(clips, self._DEFAULT_SAMPLE_RATE)

    @staticmethod
    def _encode_clip(model, clip: torch.Tensor):
        """Reference tokens of a clip this model just rendered (24 kHz mono)."""
        import mlx.core as mx

        return model.audio_tokenizer.encode(mx.array(clip.numpy()[0])[None, :, None])[0]

    def _item_duration(self, it) -> float:
        return self._target_duration_s(
            it.text, it.ref_text, it.tokens, it.speed, it.duration)

    def _run_group(self, model, group: list) -> list:
        first = group[0]
        gen = {"num_steps": first.num_step, "guidance_scale": first.guidance}
        seed = first.seed if first.seed is not None else first.bundle_seed
        if seed is not None:
            # mlx sampling is global state, torch.manual_seed does not
            # reach it. A seeded request runs alone; an explicit batch with
            # one shared seed is seeded once (batch composition then matters).
            import mlx.core as mx

            mx.random.seed(int(seed))
        if len(group) == 1:
            gen["duration_s"] = self._item_duration(first)
            if first.lang != "None":
                gen["language"] = first.lang
            if first.instruct:
                gen["instruct"] = first.instruct
            results = list(model.generate(
                text=first.text, ref_tokens=first.tokens,
                ref_text=first.ref_text, **gen))
            if not results:
                raise RuntimeError("omnivoice-mlx produced no audio")
            return [self._to_tensor(results[0], self._DEFAULT_SAMPLE_RATE)]
        gen["language"] = [it.lang for it in group]
        if any(it.instruct for it in group):
            gen["instruct"] = [it.instruct or "None" for it in group]
        gen["duration_s"] = [self._item_duration(it) for it in group]
        results = model.generate_batch(
            text=[it.text for it in group],
            ref_text=[it.ref_text for it in group],
            ref_tokens=[it.tokens for it in group],
            max_batch_size=_MAX_BATCH_SIZE,
            **gen,
        )
        # Map back by the result's own segment_idx and assert the count.
        ordered = sorted(results, key=lambda r: getattr(r, "segment_idx", 0))
        if len(ordered) != len(group):
            raise RuntimeError(
                f"omnivoice-mlx batch returned {len(ordered)} clips for "
                f"{len(group)} texts"
            )
        return [self._to_tensor(r, self._DEFAULT_SAMPLE_RATE) for r in ordered]
