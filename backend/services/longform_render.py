"""Shared long-form render core (Stories + Audiobook convergence).

Both the Audiobook tab and the Stories Editor produce the *same* artifact: a
chapter-marked audio file built from chapter WAVs. This module owns the pure,
engine-agnostic ffmpeg/metadata builders for that mux so neither feature has to
reimplement it:

  * ``build_ffmetadata`` — FFMETADATA1 doc: an optional ``[global]`` tag block
    (title / author / narrator / year / genre / description) followed by one
    ``[CHAPTER]`` per (title, duration_ms).
  * ``build_concat_list`` — ffmpeg concat-demuxer list of chapter WAVs.
  * ``build_loudnorm_filter`` — an ``-af loudnorm=…`` string for an ACX /
    podcast loudness preset (off by default — opt-in, so the default-behavior
    stays platform-identical).
  * ``validate_cover_image`` — guard a cover path (type + size) before it
    reaches ffmpeg.
  * ``build_render_cmd`` — pure argv for the mux: chapter WAVs + FFMETADATA
    (+ optional cover art, loudness filter), output as ``m4b`` or ``mp3``.
  * ``chapter_cache_key`` — deterministic content hash so a re-run reuses
    already-rendered chapters (resume) and re-renders only what changed.
  * ``segment_cache_key`` / ``SegmentCache`` — the inner cache layer: each
    spoken span's WAV is content-addressed under ``<cache_dir>/segments`` so
    editing one sentence re-renders one segment (not the chapter) and an
    interrupted chapter render resumes from its finished segments.

The builders are pure (string/argv in, string/argv out) so they're unit tested
without ffmpeg, torch, or a GPU; the cache helpers (``prune_cache_dir``,
``SegmentCache``) touch only local files and import torch lazily. The impure
ffmpeg run lives in the caller (the audiobook router today; the stories job
tomorrow).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.failure import strip_ansi
from services.ffmpeg_utils import local_inputs_only

_BITRATE_RE = re.compile(r"^\d{2,3}k$")
#: Default ceiling for the content-addressed chapter cache. Above this, the
#: oldest cached chapter WAVs are evicted (LRU by mtime). Override via
#: OMNIVOICE_LONGFORM_CACHE_MAX_GB.
_CACHE_MAX_BYTES = int(float(os.environ.get("OMNIVOICE_LONGFORM_CACHE_MAX_GB", "2")) * 1024 ** 3)
_COVER_EXTS = {".jpg", ".jpeg", ".png"}
_COVER_MAX_BYTES = 8 * 1024 * 1024  # 8 MB — a book cover, not a payload

_cache_lock = threading.Lock()
_cache_pins: Counter[str] = Counter()


class CacheLease:
    """Keep a render's cache inputs until mux/cancellation cleanup finishes."""

    def __init__(self) -> None:
        self._paths: set[str] = set()
        self._released = False

    def hold(self, path: str) -> str:
        key = os.path.normcase(os.path.realpath(path))
        with _cache_lock:
            self._hold_locked(key)
        return path

    def _hold_locked(self, key: str) -> None:
        # A native worker may finish after its request was cancelled.
        if not self._released and key not in self._paths:
            self._paths.add(key)
            _cache_pins[key] += 1

    def hold_existing(self, cache_dir: str) -> None:
        """Reserve existing audio while asynchronous engine setup resolves keys.

        Use a temporary lease and release it after the plan's exact inputs have
        their own pins. Snapshot and pruning share a lock, so eviction cannot
        slip between discovering a later chapter/segment and reserving it.
        """
        with _cache_lock:
            for root, _dirs, names in os.walk(cache_dir):
                for name in names:
                    if name.lower().endswith(".wav"):
                        self._hold_locked(os.path.normcase(os.path.realpath(
                            os.path.join(root, name))))

    def release(self) -> None:
        with _cache_lock:
            if self._released:
                return
            self._released = True
            for key in self._paths:
                _cache_pins[key] -= 1
                if not _cache_pins[key]:
                    del _cache_pins[key]
            self._paths.clear()

#: Our metadata field → FFMETADATA tag key. Order is stable for deterministic
#: output (tested). ``author`` maps to ``artist`` and ``narrator`` to
#: ``composer`` — the tags audiobook players (Apple Books, Audible) read for
#: those roles.
_GLOBAL_TAG_KEYS: list[tuple[str, str]] = [
    ("title", "title"),
    ("author", "artist"),
    ("album", "album"),
    ("narrator", "composer"),
    ("year", "date"),
    ("genre", "genre"),
    ("description", "comment"),
]


def _escape_meta(value: str) -> str:
    """Escape an FFMETADATA value (``=``, ``;``, ``#``, ``\\``, newline).

    CRLF and lone CR are folded to LF first: FFmpeg's parser ends a metadata
    line at a bare CR, so only LF is escapable and an unescaped CR silently
    truncated every description paragraph after the first (#2528).
    """
    value = re.sub(r"\r\n?", "\n", value or "")
    return re.sub(r"([=;#\\\n])", r"\\\1", value)


def prune_cache_dir(cache_dir: str, max_bytes: int = _CACHE_MAX_BYTES) -> tuple[int, int]:
    """Evict the oldest audio/cache files in ``cache_dir`` until the total size is within
    ``max_bytes`` (LRU by mtime). The content-addressed render cache otherwise
    grows without bound — uncompressed WAVs accumulate across every render.

    Walks the whole tree, so chapter WAVs at the root and segment WAVs under
    ``segments/`` share ONE byte budget — the cap holds no matter which layer
    grew. Bookkeeping (including the voices-root index needed to find legacy
    WAVs after a data-dir move) is counted but never evicted. Metadata alone may
    exceed the budget. Files held by a :class:`CacheLease` are also counted but
    never evicted. Prune at render exit, before releasing that render's lease:
    a book larger than the budget keeps its completed work for a later resume.
    Best-effort: returns ``(remaining_bytes, removed_count)`` and never raises
    (a missing dir / unstattable file is just skipped).
    """
    entries: list[tuple[float, int, str]] = []
    total = 0
    for root, _dirs, names in os.walk(cache_dir):
        for name in names:
            p = os.path.join(root, name)
            try:
                if not os.path.isfile(p):
                    continue
                size = os.path.getsize(p)
                mtime = os.path.getmtime(p)
            except OSError:
                continue
            if not name.lower().endswith(".json"):
                entries.append((mtime, size, p))
            total += size
    if total <= max_bytes:
        return (total, 0)
    entries.sort()  # oldest first
    removed = 0
    for _mtime, size, p in entries:
        if total <= max_bytes:
            break
        try:
            with _cache_lock:
                key = os.path.normcase(os.path.realpath(p))
                if _cache_pins.get(key, 0):
                    continue
                # atomic_save_wav publishes from .<target>.<random>.wav.
                # The target's lease also protects that unfinished write.
                temporary = re.fullmatch(r"\.(.+)\.[^.]+\.wav", os.path.basename(key))
                if temporary and _cache_pins.get(
                    os.path.join(os.path.dirname(key), temporary[1]), 0,
                ):
                    continue
                os.remove(p)
            total -= size
            removed += 1
        except OSError:
            continue
    return (total, removed)


# ── Chapter cache key (resume) ──────────────────────────────────────────────

def chapter_cache_key(
    spans: Iterable[tuple],
    *,
    sample_rate: int,
    engine_id: str,
    voice_sig: Optional[dict] = None,
) -> str:
    """Deterministic content hash for a chapter's rendered audio.

    ``spans`` is an ordered list of ``(voice_id, text, pause_ms_after[, speed[, *extras]])``
    (speed optional, defaults to None). ``extras`` are the span's ``join`` (only where
    inline markup split a line) and ``{"emotion": ...}`` (only where one is set,
    #3422) — the dict form keeps an emotion from ever hashing like a join. Same inputs → same key → reuse the
    cached chapter WAV on a re-run (resume); any change (text, voice, order,
    pauses, speed, sample rate, engine, or a voice's resolved signature) → new
    key → re-render. ``voice_sig`` maps each voice id to a stable signature
    string (e.g. ``ref_audio|instruct|seed``) so editing the underlying profile
    also invalidates the cache.
    """
    payload = {
        "sr": int(sample_rate),
        "engine": engine_id or "",
        # Elements after speed — ``join`` ("continue"/"paragraph", it picks the
        # silence after the span) and ``{"emotion": ...}`` — move the key only
        # when present: a plan without them hashes exactly as it always has.
        "spans": [[s[0], s[1], int(s[2]), (s[3] if len(s) > 3 else None)]
                  + [x for x in s[4:] if x] for s in spans],
        "voices": {k: voice_sig[k] for k in sorted(voice_sig)} if voice_sig else {},
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # Content-addressing only — not a security digest. usedforsecurity=False
    # keeps bandit's B324 (weak-hash) check quiet.
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:20]


def adopt_cached_file(legacy_path: str, path: str) -> str:
    """Move a cache entry found under a legacy key to its current key (#2279).

    Returns the path that now holds the audio: ``path`` after a successful
    move, else ``legacy_path`` (still a valid hit — only the migration failed).
    A move, not a copy, so a migrated cache never costs twice its disk.
    """
    from core.durable_io import flush_dir

    try:
        os.replace(legacy_path, path)
    except OSError:
        return legacy_path
    # Persist the new directory entry, or a power-off can undo the move and
    # the chapter re-renders after all.
    flush_dir(os.path.dirname(path))
    return path


#: Per-content records of which inputs produced a cached chapter, so a later
#: chapter-cache miss can say *what* changed instead of silently re-rendering
#: (#2279). Tiny JSON files under the cache root, so they share its byte cap.
CHAPTER_INPUTS_SUBDIR = "inputs"


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def chapter_content_id(spans: Iterable[tuple]) -> str:
    """Identity of a chapter's *script* (the raw span tuples), independent of
    every render input — the handle a miss explanation is looked up by."""
    return _digest([list(s) for s in spans])


def _inputs_path(cache_dir: str, content_id: str) -> str:
    return os.path.join(cache_dir, CHAPTER_INPUTS_SUBDIR, f"{content_id}.json")


def record_chapter_inputs(cache_dir: str, content_id: str, inputs: dict) -> None:
    """Remember digests of the inputs a chapter was rendered with. Values are
    hashed, so no script text, transcript or lexicon is copied. Best-effort."""
    path = _inputs_path(cache_dir, content_id)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: _digest(v) for k, v in inputs.items()}, f, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        return


def has_chapter_inputs(cache_dir: str, content_id: str) -> bool:
    return os.path.isfile(_inputs_path(cache_dir, content_id))


def explain_chapter_miss(cache_dir: str, content_id: str, inputs: dict) -> Optional[list[str]]:
    """Name the inputs that differ from the last render of this chapter.

    ``None`` when this chapter was never rendered (or its record is gone);
    ``[]`` when every input matches, i.e. the audio file itself was evicted or
    deleted; otherwise the sorted names of the inputs that changed.
    """
    try:
        with open(_inputs_path(cache_dir, content_id), encoding="utf-8") as f:
            before = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(before, dict):
        return None
    now = {k: _digest(v) for k, v in inputs.items()}
    return sorted(k for k in set(before) | set(now) if before.get(k) != now.get(k))


#: Voices-dir roots this cache has been rendered under (#2279). Builds before
#: the portable key hashed the ABSOLUTE reference path, so an entry they wrote
#: is only reachable by rebuilding that path under the root it was written
#: with — which, after a data-dir move, is no longer the current one.
VOICES_ROOTS_FILE = "voices_roots.json"
_MAX_VOICES_ROOTS = 8


def remember_voices_root(cache_dir: str, root: str) -> list[str]:
    """Record ``root`` as a voices root of this cache and return the OTHER
    roots seen before it, newest first. Written only when ``root`` is new, so
    a render does not rewrite it per chapter. Best-effort: a read or write
    failure just means fewer legacy roots to probe."""
    path = os.path.join(cache_dir, VOICES_ROOTS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            seen = json.load(f)
        if not isinstance(seen, list):
            seen = []
    except (OSError, ValueError):
        seen = []
    seen = [r for r in seen if isinstance(r, str) and r]
    if not root or (seen and seen[0] == root):
        return [r for r in seen if r != root]
    others = [r for r in seen if r != root]
    from core.durable_io import flush_dir, flush_fd

    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([root, *others][:_MAX_VOICES_ROOTS], f)
            # Durable like the cache it indexes: a power-off must not leave an
            # empty history, which would orphan every legacy-keyed entry.
            f.flush()
            flush_fd(f.fileno())
        os.replace(tmp, path)
        flush_dir(cache_dir)
    except OSError:
        # Best-effort by contract: a read-only or full cache dir only means
        # fewer legacy roots to probe, never a failed render.
        return others
    return others


#: The longform render cache, relative to the data dir's outputs folder —
#: shared by the audiobook router, startup and the Electron data-dir move.
LONGFORM_CACHE_SUBDIR = "longform_cache"


def record_startup_voices_root() -> None:
    """Remember the current voices root in an existing longform cache at
    backend start (#2279), so a data-dir move made before this build renders
    anything still leaves the old root on record for legacy-key lookups.
    No cache yet → nothing legacy to find, so nothing is created."""
    try:
        from core.config import OUTPUTS_DIR, VOICES_DIR

        cache_dir = os.path.join(OUTPUTS_DIR, LONGFORM_CACHE_SUBDIR)
        if os.path.isdir(cache_dir):
            remember_voices_root(cache_dir, VOICES_DIR)
    except Exception:  # never block startup on a cache index
        return


def rebase_path(path: Optional[str], root: str, old_root: str) -> Optional[str]:
    """``path`` as it was spelled when its root was ``old_root`` — the
    absolute reference path a pre-#2279 build keyed its cache with. Paths
    outside ``root`` (engine defaults, pass-through paths) never moved."""
    if not path or not root or not path.startswith(root):
        return path
    rest = path[len(root):]
    if rest and rest[0] not in (os.sep, os.altsep or os.sep) and not root.endswith(("/", "\\")):
        return path  # a sibling that merely shares the prefix ("voices2/…")
    return old_root + rest


def wav_is_complete(path: str) -> bool:
    """True iff ``path`` is a RIFF/WAVE file whose ``data`` chunk is entirely
    on disk (#2279).

    A power-off before the data reaches the disk can leave a header that
    promises more audio than the file holds. ``wave``/``soundfile`` open such a
    file without complaint and simply return less audio, so a cache hit on it
    would publish a silently shortened chapter. Walks the chunk headers only —
    no sample decode — so it is cheap on hour-long chapters.
    """
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return False
            riff_end = 8 + int.from_bytes(head[4:8], "little")
            if riff_end > size:
                return False
            block_align = 0
            pos = 12
            while pos + 8 <= riff_end:
                f.seek(pos)
                hdr = f.read(8)
                if len(hdr) < 8:
                    return False
                chunk_len = int.from_bytes(hdr[4:8], "little")
                chunk_end = pos + 8 + chunk_len + (chunk_len & 1)
                if chunk_end > riff_end:
                    return False
                if hdr[:4] == b"fmt " and chunk_len >= 16:
                    fmt = f.read(16)
                    block_align = int.from_bytes(fmt[12:14], "little")
                if hdr[:4] == b"data":
                    return block_align > 0 and chunk_len > 0 and chunk_len % block_align == 0
                pos = chunk_end
    except OSError:
        return False
    return False


# ── Segment cache (sub-chapter granularity) ─────────────────────────────────

#: Segment WAVs live in a subdirectory of the chapter cache dir so both layers
#: share one root — and one byte cap (``prune_cache_dir`` walks the tree).
SEGMENT_SUBDIR = "segments"


def segment_cache_key(
    text: str,
    *,
    sample_rate: int,
    engine_id: str,
    voice_id: Optional[str] = None,
    voice_sig: str = "",
    speed: Optional[float] = None,
    extra_sig: str = "",
    nonce: int = 0,
    emotion: Optional[str] = None,
) -> str:
    """Deterministic content hash for ONE rendered segment (a single spoken
    span). Same dimensions as :func:`chapter_cache_key` minus span order and
    pauses (pauses are synthesized silence — never cached): text, voice
    identity (id + resolved signature), speed, sample rate, engine, plus
    ``extra_sig`` for anything else that changes the rendered audio (the
    pronunciation lexicon + the #1208 expressive signature). Any change → new
    key → re-synthesize just this segment.

    ``nonce`` (default 0 — omitted from the key, so pre-#1208 caches keep
    hitting) is the per-occurrence disambiguator the cache opt-out feeds so a
    repeated identical line gets a distinct segment instead of replaying one.
    """
    payload = {
        "sr": int(sample_rate),
        "engine": engine_id or "",
        "voice": voice_id or "",
        "text": text or "",
        "speed": speed,
        "voice_sig": voice_sig or "",
        "extra": extra_sig or "",
    }
    if nonce:
        # Absent when 0 so the derivation is byte-identical to pre-#1208 for
        # every normal (non-vary_repeats) render.
        payload["nonce"] = int(nonce)
    if emotion:
        # A per-span ``[emotion:]`` (#3422); absent otherwise for the same reason.
        payload["emotion"] = emotion
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    # Content-addressing only — not a security digest (see chapter_cache_key).
    return hashlib.sha1(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:20]


class SegmentCache:
    """Content-addressed per-segment WAV store under ``cache_dir/segments``.

    The chapter cache stays the fast outer layer — a fully-unchanged chapter
    hits at the chapter key and never touches segment files. This inner layer
    makes a *changed* chapter cheap: only the edited/new segments synthesize
    (the rest load from disk), and an interrupted chapter render resumes from
    the segments that already finished, because each segment is persisted the
    moment it renders.

    ``voice_sig`` maps ``voice_id or ""`` → resolved-profile signature (same
    strings the chapter key uses) so a profile edit invalidates segments too.
    Load/store are best-effort: a missing/corrupt/foreign-rate file is a clean
    cache miss (re-render), and a failed store never fails the render — so
    caches written by any app version degrade safely. torch/torchaudio import
    lazily to keep this module import-light for the pure-builder callers.
    """

    def __init__(
        self,
        cache_dir: str,
        *,
        sample_rate: int,
        engine_id: str,
        voice_sig: Optional[dict] = None,
        extra_sig: str = "",
        vary_repeats: bool = False,
        legacy_voice_sigs: Iterable[dict] = (),
        lease: Optional[CacheLease] = None,
        gap_sig: str = "",
        gap_spans: Optional[Callable[[object], bool]] = None,
        lexicon: Optional[dict] = None,
        respeed: Optional[Callable[[object], bool]] = None,
    ) -> None:
        self.dir = os.path.join(cache_dir, SEGMENT_SUBDIR)
        self.sample_rate = int(sample_rate)
        self.engine_id = engine_id or ""
        self.voice_sig = dict(voice_sig or {})
        # Signatures an older build keyed segments by (#2279: the absolute
        # reference-audio path, one set per voices root the cache has seen).
        # Looked up after ``voice_sig`` misses, and a hit is moved to the
        # current key, so segments rendered before the portable signature
        # keep counting.
        self.legacy_voice_sigs = [dict(s) for s in legacy_voice_sigs if s]
        self.extra_sig = extra_sig or ""
        # A render input that only changes segments with gaps inside them
        # (room tone between paragraphs, #3611): keyed into those segments
        # alone, so segments without such gaps stay reusable.
        self.gap_sig = gap_sig or ""
        self.gap_spans = gap_spans
        # Already part of ``extra_sig``; read only to spot affected segments.
        self.lexicon = lexicon
        # Segments whose saved audio has a wrong speed (#5128).
        self.respeed = respeed
        # Cache opt-out (#1208): when on, a per-occurrence nonce enters the key
        # so identical repeated lines no longer share one WAV. Off → the nonce
        # is dropped and keys are byte-identical to pre-#1208 (default render).
        self.vary_repeats = bool(vary_repeats)
        self.hits = 0
        self.misses = 0
        self.lease = lease

    def _path(self, span, nonce: int = 0, *, sigs: Optional[dict] = None) -> str:
        sigs = self.voice_sig if sigs is None else sigs
        key = segment_cache_key(
            span.text,
            sample_rate=self.sample_rate,
            engine_id=self.engine_id,
            voice_id=span.voice_id,
            voice_sig=sigs.get(span.voice_id or "", ""),
            speed=getattr(span, "speed", None),
            extra_sig=self._extra_sig_for(span),
            nonce=nonce if self.vary_repeats else 0,
            emotion=getattr(span, "emotion", None),
        )
        path = os.path.join(self.dir, f"{key}.wav")
        return self.lease.hold(path) if self.lease is not None else path

    def _extra_sig_for(self, span) -> str:
        from services.pronunciation import has_inline_override, lexicon_cut_word

        sig = self.extra_sig
        if self.gap_sig and self.gap_spans is not None and self.gap_spans(span):
            sig = f"{sig}\x00{self.gap_sig}"
        if has_inline_override(span.text):
            # Segments with an inline [[…]] override were rendered with the
            # brackets before #3561; only those re-key, the rest keep hitting.
            sig = f"{sig}\x00inline_overrides"
        if lexicon_cut_word(span.text, self.lexicon):
            # Rendered with a respelling inside a longer word: only those re-key.
            sig = f"{sig}\x00word_marks"
        if self.respeed is not None and self.respeed(span):
            sig = f"{sig}\x00speed_once"
        return sig

    def _existing_path(self, span, nonce: int = 0) -> Optional[str]:
        """The file holding ``span``'s audio under the current key, adopting a
        legacy-keyed file into it when only that one exists."""
        path = self._path(span, nonce)
        if os.path.isfile(path):
            return path
        for sigs in self.legacy_voice_sigs:
            legacy = self._path(span, nonce, sigs=sigs)
            if legacy != path and os.path.isfile(legacy):
                return adopt_cached_file(legacy, path)
        return None

    def reserve(self, spans: Iterable) -> None:
        """Hold all possible inputs before any span can suspend the render."""
        if self.lease is None:
            return
        try:
            files = os.listdir(self.dir)
        except OSError:
            files = []
        pieces: dict[str, list[str]] = {}
        for name in files:
            passage, dash, _ = name.partition("-")
            if dash:
                pieces.setdefault(passage, []).append(name)
        occurrences: Counter = Counter()
        for span in spans:
            if not span.text:
                continue
            key = (span.voice_id, span.text, getattr(span, "speed", None),
                   getattr(span, "emotion", None))
            nonce = occurrences[key]
            occurrences[key] += 1
            path = self._path(span, nonce)
            for name in pieces.get(os.path.basename(path)[:-len(".wav")], ()):
                self.lease.hold(os.path.join(self.dir, name))
            for sigs in self.legacy_voice_sigs:
                self._path(span, nonce, sigs=sigs)

    def load(self, span, nonce: int = 0):
        """Cached audio tensor for ``span``, or ``None`` (miss). A hit bumps
        the file's mtime so LRU eviction sees the segment as recently used.
        ``nonce`` disambiguates repeated identical lines under the cache
        opt-out (inert otherwise)."""
        path = self._existing_path(span, nonce)
        audio = self._read(path) if path is not None else None
        if audio is None:
            self.misses += 1
        else:
            self.hits += 1
        return audio

    def _read(self, path: str):
        """Audio of one cached file, or ``None`` when it cannot be reused."""
        try:
            import torchaudio
            from services.audio_io import load_audio
            audio, sr = load_audio(path)
        except Exception:
            return None  # unreadable/corrupt entry — clean miss, re-render
        if not wav_is_complete(path):
            return None  # torn by a power-off: decodes short, so re-render (#2279)
        if int(sr) != self.sample_rate or audio.numel() == 0:
            return None  # foreign-rate/empty entry — clean miss, re-render
        try:
            os.utime(path, None)
        except OSError:
            pass  # only the last-used time is lost; the audio itself is good
        return audio

    # A long passage without markup is one span, up to a whole chapter. Its
    # finished pieces are kept until the span is stored, so a failure near the
    # end (out of memory, #5120) does not cost everything before it.

    def _piece_path(self, span, text: str, index: int) -> str:
        # Named after the span's own file, so reserve() finds the pieces of a
        # span that was not reached yet. The index keeps a repeated sentence
        # from replaying one take.
        path = f"{self._path(span)[:-len('.wav')]}-{index}-{_digest(text)}.wav"
        return self.lease.hold(path) if self.lease is not None else path

    def load_piece(self, span, text: str, index: int):
        """Audio of a piece an interrupted render finished, or ``None``."""
        if self.vary_repeats:
            return None  # its takes depend on how many calls came before
        path = self._piece_path(span, text, index)
        return self._read(path) if os.path.isfile(path) else None

    def store_piece(self, span, text: str, index: int, audio) -> None:
        """Keep one finished piece. Best-effort, like :meth:`store`."""
        if not self.vary_repeats and getattr(audio, "numel", lambda: 0)():
            self._write(self._piece_path(span, text, index), audio)

    def drop_pieces(self, span, texts: Iterable[str]) -> None:
        """Remove a span's pieces, once :meth:`store` has saved the span itself."""
        if self.vary_repeats:
            return
        for index, text in enumerate(texts):
            try:
                os.remove(self._piece_path(span, text, index))
            except OSError:
                pass  # already gone, or still open in another render: pruning removes it

    def store(self, span, audio, nonce: int = 0) -> bool:
        """Persist a freshly rendered segment. Best-effort — a full disk or
        unwritable cache dir must never fail the chapter render. ``nonce``
        matches :meth:`load` so a varied repeat lands in its own slot.
        Returns whether the segment is on disk."""
        return self._write(self._path(span, nonce), audio)

    def _write(self, path: str, audio) -> bool:
        try:
            from services.audio_io import atomic_save_wav
            os.makedirs(self.dir, exist_ok=True)
            # Durable: a power-off can leave a full-length file whose sample
            # blocks were never written, which ``wav_is_complete`` (header and
            # length only) cannot detect, and the span would then be reused.
            atomic_save_wav(path, audio, self.sample_rate, durable=True)
        except Exception:
            return False
        return True


# ── Loudness normalization ──────────────────────────────────────────────────

@dataclass(frozen=True)
class LoudnessPreset:
    """A loudnorm target. ``i`` = integrated LUFS, ``tp`` = true-peak ceiling
    (dBTP), ``lra`` = loudness range."""
    key: str
    i: float
    tp: float
    lra: float


#: ``acx`` targets Audible/ACX submission (≈ -19 LUFS integrated, ≤ -3 dBTP
#: peak — inside ACX's -23…-18 dB RMS / -3 dB peak window). ``podcast`` targets
#: the -16 LUFS streaming norm.
LOUDNESS_PRESETS: dict[str, LoudnessPreset] = {
    "acx": LoudnessPreset("acx", -19.0, -3.0, 11.0),
    "podcast": LoudnessPreset("podcast", -16.0, -1.5, 11.0),
}


def build_loudnorm_filter(preset: Optional[str]) -> Optional[str]:
    """Return an ``-af`` loudnorm filter string for ``preset``, or ``None`` for
    off / unknown (single-pass; two-pass measure→apply is a runner enhancement).
    """
    if not preset:
        return None
    p = LOUDNESS_PRESETS.get(preset.lower())
    if p is None:  # "off", "none", or anything unrecognized → no filter
        return None
    return f"loudnorm=I={p.i}:TP={p.tp}:LRA={p.lra}"


@dataclass(frozen=True)
class MeasuredLoudness:
    """The five loudnorm measure-pass values (FFmpeg JSON keys), all finite
    floats. Fed back into the second (apply) pass as ``measured_*`` + ``offset``."""
    input_i: float
    input_tp: float
    input_lra: float
    input_thresh: float
    target_offset: float


def build_loudnorm_measure_filter(preset: Optional[str]) -> Optional[str]:
    """First-pass loudnorm filter (``print_format=json``) for ``preset``, or
    ``None`` for off/unknown — mirrors :func:`build_loudnorm_filter`'s lookup
    (no whitespace stripping) so the same values count as 'no filter'."""
    if not preset:
        return None
    p = LOUDNESS_PRESETS.get(preset.lower())
    if p is None:
        return None
    return f"loudnorm=I={p.i}:TP={p.tp}:LRA={p.lra}:print_format=json"


def parse_loudnorm_measure(stderr_text: Optional[str]) -> Optional[MeasuredLoudness]:
    """Extract the loudnorm measure JSON from ffmpeg stderr → MeasuredLoudness,
    or ``None`` on ANY failure (caller falls back to single-pass). FFmpeg prints
    the JSON object amid other non-JSON lines (and possibly a config dump block),
    so we take the LAST balanced ``{...}`` via a linear brace-depth scan — no
    regex (CodeQL-safe), O(n), no backtracking — then json.loads + coerce/validate
    the five required keys to finite floats."""
    if not stderr_text:
        return None
    stderr_text = strip_ansi(stderr_text)
    # FFmpeg can mention arbitrary filenames before the measurement. A brace
    # in a path is not the opening of the JSON report.
    report_start = 0
    for report in re.finditer(r"(?m)^\[Parsed_loudnorm_\d+ @ [^\r\n]*\][ \t]*\r?\n[ \t]*(?=\{)", stderr_text):
        report_start = report.end()
    stderr_text = stderr_text[report_start:]
    # Find the last balanced top-level {...} block via a single linear scan.
    start = -1
    depth = 0
    block = None
    for i, ch in enumerate(stderr_text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth > 0:
                depth -= 1
                if depth == 0 and start != -1:
                    block = stderr_text[start:i + 1]  # keep scanning → last wins
    if block is None:
        return None
    try:
        obj = json.loads(block)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    vals = {}
    for k in keys:
        if k not in obj:
            return None
        try:
            v = float(obj[k])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(v):  # rejects "-inf"/"inf"/"nan" (silent clip)
            return None
        vals[k] = v
    return MeasuredLoudness(**vals)


def build_loudnorm_apply_filter(
    preset: Optional[str], measured: Optional["MeasuredLoudness"],
) -> Optional[str]:
    """Second-pass (apply) loudnorm filter feeding the measured values back in.
    ``None`` for off/unknown preset OR when ``measured`` is None (so a caller
    that forgot to branch never emits ``measured_I=None``)."""
    if not preset or measured is None:
        return None
    p = LOUDNESS_PRESETS.get(preset.lower())
    if p is None:
        return None
    return (
        f"loudnorm=I={p.i}:TP={p.tp}:LRA={p.lra}"
        f":measured_I={measured.input_i}:measured_TP={measured.input_tp}"
        f":measured_LRA={measured.input_lra}:measured_thresh={measured.input_thresh}"
        f":offset={measured.target_offset}:linear=true:print_format=summary"
    )


def build_loudnorm_measure_cmd(ffmpeg: str, concat_list_path: str, filt: str) -> list[str]:
    """Pure argv for the measure pass: decode the concat list, run the
    print_format=json loudnorm filter, discard audio to the portable null muxer.
    Input segment is byte-identical to build_render_cmd so measured == muxed."""
    return local_inputs_only([
        ffmpeg, "-y", "-hide_banner", "-loglevel", "info",
        "-f", "concat", "-safe", "0", "-i", str(concat_list_path),
        "-af", filt, "-f", "null", "-",
    ], tool="ffmpeg")


# ── FFMETADATA ──────────────────────────────────────────────────────────────

def build_ffmetadata(
    chapters: Iterable[tuple[str, int]],
    global_meta: Optional[dict] = None,
) -> str:
    """Build an FFMETADATA1 doc: optional global tags + one ``[CHAPTER]`` per
    ``(title, duration_ms)``. START/END are cumulative millisecond offsets.
    """
    lines = [";FFMETADATA1"]
    if global_meta:
        for field_key, meta_key in _GLOBAL_TAG_KEYS:
            val = global_meta.get(field_key)
            if val is not None and str(val).strip():
                lines.append(f"{meta_key}={_escape_meta(str(val).strip())}")
    start = 0
    for title, dur_ms in chapters:
        end = start + max(0, int(dur_ms))
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={start}",
            f"END={end}",
            f"title={_escape_meta(title)}",
        ]
        start = end
    return "\n".join(lines) + "\n"


def write_lf_text(path: str, text: str) -> None:
    """Write an ffmpeg-parsed text file (FFMETADATA, concat list) as UTF-8 with
    bare LF endings. Text mode would turn the LF in an escaped ``\\<LF>``
    paragraph break into CRLF on Windows, where FFmpeg then ends the tag at that
    line and drops the rest (#2528)."""
    with open(path, "wb") as f:
        f.write(text.encode("utf-8"))


def build_concat_list(wav_paths: Iterable[str]) -> str:
    """Build an ffmpeg concat-demuxer list. Single quotes in paths are escaped
    the ffmpeg way (``'`` → ``'\\''``) so paths can't break the list or inject
    arguments."""
    lines = []
    for p in wav_paths:
        safe = str(p).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
    return "\n".join(lines) + "\n"


# ── Cover art ───────────────────────────────────────────────────────────────

def validate_cover_image(path: Optional[str]) -> bool:
    """True if ``path`` is a readable jpg/png within the size cap. Anything
    dubious (missing, wrong type, too big, unreadable) → False, and the caller
    simply omits the cover rather than failing the render."""
    if not path:
        return False
    try:
        p = Path(path)
        return (
            p.is_file()
            and p.suffix.lower() in _COVER_EXTS
            and 0 < p.stat().st_size <= _COVER_MAX_BYTES
        )
    except OSError:
        return False


# ── Render command ──────────────────────────────────────────────────────────

def build_render_cmd(
    ffmpeg: str,
    concat_list_path: str,
    metadata_path: str,
    out_path: str,
    *,
    fmt: str = "m4b",
    bitrate: str = "128k",
    cover_path: Optional[str] = None,
    loudness: Optional[str] = None,
    measured: Optional[MeasuredLoudness] = None,
) -> list[str]:
    """Pure argv for muxing chapter WAVs + FFMETADATA into a tagged,
    chapter-marked audio file.

    Inputs: 0 = concat-demuxer list of chapter WAVs, 1 = FFMETADATA (chapters +
    global tags), 2 = cover image (only when present + valid). ``fmt`` is
    ``m4b`` (AAC in mp4, faststart) or ``mp3`` (libmp3lame). A loudness preset
    adds an ``-af loudnorm`` pass; an invalid/oversized cover is silently
    dropped (see :func:`validate_cover_image`).
    """
    if not _BITRATE_RE.match(bitrate or ""):
        bitrate = "128k"
    is_mp3 = (fmt or "").lower() == "mp3"
    # Cover art is embedded for M4B only. The MP3 muxer rejects an
    # ``attached_pic`` video stream via ``-c:v copy`` (produces a corrupt file
    # across ffmpeg versions), and a reliable cross-version ID3 APIC path is
    # finicky — so for MP3 we skip the cover rather than ship a broken file.
    # M4B is the cover-bearing audiobook format anyway.
    embed_cover = validate_cover_image(cover_path) and not is_mp3

    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list_path),
        "-i", str(metadata_path),
    ]
    if embed_cover:
        cmd += ["-i", str(cover_path)]

    cmd += ["-map", "0:a", "-map_metadata", "1"]
    if embed_cover:
        cmd += ["-map", "2:v", "-disposition:v", "attached_pic"]

    # Two-pass apply when measured values are present; else single-pass. Both
    # return None for a non-preset loudness, so the `if filt:` guard below
    # gives an off-render no -af (byte-identical to today).
    filt = build_loudnorm_apply_filter(loudness, measured) if measured is not None else build_loudnorm_filter(loudness)
    if filt:
        cmd += ["-af", filt]

    if is_mp3:
        cmd += ["-c:a", "libmp3lame", "-b:a", bitrate, "-f", "mp3", str(out_path)]
    else:  # m4b — AAC in an mp4 container
        cmd += ["-c:a", "aac", "-b:a", bitrate]
        if embed_cover:
            cmd += ["-c:v", "copy"]
        cmd += ["-movflags", "+faststart", "-f", "mp4", str(out_path)]
    return local_inputs_only(cmd, tool="ffmpeg")


# ── Render summary ───────────────────────────────────────────────────────────
# A content-free note on how a finished render was made (settings and counts,
# never script text), shown later in the Projects list.

#: At most this many chapter titles are kept in a summary.
_SUMMARY_MAX_TITLES = 60


def _summary_json_value(value):
    """Keep nested settings JSON-safe even when recovering an old manifest."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): _summary_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_summary_json_value(v) for v in value]
    return value


def render_summary(chapters, *, voices, engine_id="", language=None, fmt="",
                   options=None) -> dict:
    """Describe a finished render without including any of its text.

    ``chapters`` are objects with ``title`` and ``spans`` (``text``, ``speed``).
    Only non-blank spans count as lines. ``options`` keeps every entry that is
    not ``None`` (a seed of 0 or an explicit False is a real choice).
    """
    lines = 0
    words = 0
    speeds: set = set()
    for chapter in chapters:
        for span in chapter.spans:
            text = (span.text or "").strip()
            if not text:
                continue
            lines += 1
            words += len(text.split())
            raw = getattr(span, "speed", None)
            rate = 1.0 if not raw else raw
            try:
                rate = float(rate)
            except (TypeError, ValueError):
                continue
            if math.isfinite(rate):
                speeds.add(round(rate, 2))
    voice_list = []
    for v in voices or []:
        if isinstance(v, dict):
            voice_list.append({"id": str(v.get("id") or ""), "name": str(v.get("name") or "")})
    return {
        "engine": engine_id or "",
        "voices": voice_list,
        "language": language or "",
        "format": fmt or "",
        "lines": lines,
        "words": words,
        "speeds": sorted(speeds),
        "options": {str(k): _summary_json_value(v)
                    for k, v in (options or {}).items() if v is not None},
        "chapter_titles": [str(c.title) for c in list(chapters)[:_SUMMARY_MAX_TITLES]],
    }
