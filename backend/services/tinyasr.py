"""Local TinyASR C API. Models are immutable, sessions belong to one recording."""

from __future__ import annotations

import ctypes as c
import gzip
import hashlib
import json
import os
import sys
import weakref
from functools import lru_cache
from pathlib import Path

from services.dictation_common import SherpaModelSpec, _live_hub_cache_dir
from services.hf_revisions import revision_for
from services.model_catalogue import KNOWN_MODELS, model_key

REPO = "TelegramMessenger/TinyASR"
PACKS = {model_key(m): m for m in KNOWN_MODELS if m.get("engine") == "tinyasr"}


def library_path() -> Path:
    from services.speech_gguf import executable

    name = {"darwin": "libtinyasr.dylib", "win32": "tinyasr.dll"}.get(
        sys.platform, "libtinyasr.so"
    )
    if directory := os.getenv("OMNIVOICE_ASR_BIN_DIR"):
        return Path(directory) / name
    bundled = Path(__file__).resolve().parents[2] / "tools/asr" / name
    return bundled if bundled.is_file() else executable().with_name(name)


def snapshot() -> Path:
    return (
        Path(_live_hub_cache_dir())
        / "models--TelegramMessenger--TinyASR"
        / "snapshots"
        / revision_for(REPO)
    )


def installed(spec: SherpaModelSpec) -> bool:
    if not library_path().is_file():
        return False
    from services.model_catalogue import snapshot_is_complete

    return snapshot_is_complete(PACKS[spec.repo_id], str(snapshot()))


def _specs():
    for key, pack in PACKS.items():
        for code in pack["language_codes"]:
            mid = "tinyasr-" + code.lower().replace("å", "a").replace("_", "-")
            yield SherpaModelSpec(
                mid,
                key,
                "TinyASR · " + code.upper(),
                "streaming",
                "tinyasr",
                pack["size_gb"],
                code.split("-")[0].split("_")[0],
                dict(zip(("weights", "vad"), pack["required_files"])),
                extra={"language": code},
            )


SPECS = {s.id: s for s in _specs()}


def picker_specs():
    if not library_path().is_file():
        return []
    return list(SPECS.values())


@lru_cache(maxsize=1)
def _library(path: Path):
    lib = c.CDLL(str(path))
    ptr, string, size, uint = c.c_void_p, c.c_char_p, c.c_size_t, c.c_uint32

    def bind(name, result, *args):
        fn = getattr(lib, "tinyasr_" + name)
        fn.restype, fn.argtypes = result, args

    bind("version", uint)
    if lib.tinyasr_version() != 10:
        raise RuntimeError("Incompatible TinyASR runtime")
    bind("load", ptr, ptr, size, ptr, size, ptr, size)
    bind("set_threads", None, ptr, uint)
    bind("free", None, ptr)
    bind("session_new", ptr, ptr, string, ptr, uint, c.c_int, ptr, size)
    bind("file_new", ptr, ptr, string, uint, ptr, size)
    for mode in ("session", "file"):
        bind(mode + "_set_context", None, ptr, string, string, string, c.c_float)
        bind(mode + "_free", None, ptr)
        bind(mode + "_push", string if mode == "session" else None, ptr, ptr, size)
        bind(mode + "_finish", string if mode == "session" else None, ptr)
    bind("file_next", string, ptr)
    return lib


def _asset(pack: dict, name: str) -> bytes:
    with (snapshot() / name).open("rb") as f:
        data = f.read(pack["required_file_min_bytes"][name] + 1)
    if hashlib.sha256(data).hexdigest() != pack["checksums"][name]:
        raise ValueError("TinyASR checksum mismatch: " + name)
    return gzip.decompress(data)


def _text(words: list[dict]) -> str:
    return "".join(("" if w.get("join") else " ") + w["text"] for w in words).strip()


class Recognizer:
    def __init__(self, spec: SherpaModelSpec):
        if not installed(spec):
            raise FileNotFoundError(spec.repo_id)
        self.spec = spec
        self.language = spec.extra["language"].encode()
        pack = PACKS[spec.repo_id]
        weights, vad = (_asset(pack, spec.files[key]) for key in ("weights", "vad"))
        self.lib = _library(library_path())
        err = c.create_string_buffer(512)
        self.handle = self.lib.tinyasr_load(
            weights, len(weights), vad, len(vad), err, len(err)
        )
        if not self.handle:
            raise ValueError(err.value.decode())
        weakref.finalize(self, self.lib.tinyasr_free, self.handle)
        self.lib.tinyasr_set_threads(self.handle, 2)

    def stream(self, hint: str = "") -> Stream:
        return Stream(self, hint)

    def decode(self, samples, rate: int, hint: str) -> dict:
        import numpy as np
        from services.inference_cancellation import raise_if_cancelled
        from services.dictation_cleanup import join_dictation_pieces

        if rate != 16000:
            raise ValueError("Expected 16 kHz mono audio")
        err = c.create_string_buffer(512)
        lib = self.lib
        f = lib.tinyasr_file_new(self.handle, self.language, 4, err, len(err))
        if not f:
            raise ValueError(err.value.decode())
        segments = []
        duration = len(samples) / rate

        def drain():
            while raw := lib.tinyasr_file_next(f):
                raise_if_cancelled()
                words = json.loads(raw)
                if not words or words[0]["start"] >= duration:
                    continue
                segments.append(
                    {
                        "text": _text(words),
                        "start": words[0]["start"],
                        "end": min(words[-1]["end"], duration),
                        "words": [
                            {
                                "word": w["text"],
                                "start": min(w["start"], duration),
                                "end": min(w["end"], duration),
                            }
                            for w in words
                        ],
                    }
                )

        try:
            if hint:
                lib.tinyasr_file_set_context(f, hint[:1000].encode(), None, None, 0)
            for start in range(0, len(samples), rate * 10):
                raise_if_cancelled()
                block = np.ascontiguousarray(
                    samples[start : start + rate * 10], dtype=np.float32
                )
                lib.tinyasr_file_push(f, block.ctypes.data, len(block))
                drain()
            lib.tinyasr_file_finish(f)
            drain()
        finally:
            lib.tinyasr_file_free(f)
        return {
            "text": join_dictation_pieces([s["text"] for s in segments]),
            "language": self.spec.languages,
            "segments": segments,
            "chunks": [
                {"text": s["text"], "timestamp": (s["start"], s["end"])}
                for s in segments
            ],
            "timestamps_available": bool(segments),
        }


def _events(raw):
    out = []
    for event in json.loads(raw or b"[]"):
        if event["type"] == "commit":
            out.append(("commit", _text(event["words"])))
        elif event["type"] == "partial":
            out.append(("partial", _text(event["open"] + event["tail"])))
    return out


class Stream:
    def __init__(self, model: Recognizer, hint: str):
        self.model = model
        err = c.create_string_buffer(512)
        self.handle = model.lib.tinyasr_session_new(
            model.handle, model.language, None, 4, 1, err, len(err)
        )
        if not self.handle:
            raise ValueError(err.value.decode())
        self.close = weakref.finalize(self, model.lib.tinyasr_session_free, self.handle)
        if hint:
            model.lib.tinyasr_session_set_context(
                self.handle, hint[:1000].encode(), None, None, 0
            )
        self.offset = 0

    def push(self, samples, rate):
        import numpy as np

        if not self.close.alive:
            raise RuntimeError("Stream already finished")
        if not len(samples):
            return []
        if rate != 16000:
            # Carry fractional frame position across arbitrary websocket boundaries.
            end = len(samples) * 16000
            positions = np.arange(self.offset, end, rate)
            self.offset += len(positions) * rate - end
            samples = np.interp(positions / 16000, np.arange(len(samples)), samples)
        audio = np.ascontiguousarray(samples, dtype=np.float32)
        return _events(
            self.model.lib.tinyasr_session_push(
                self.handle, audio.ctypes.data, len(audio)
            )
        )

    def finish(self):
        if not self.close.alive:
            return []
        try:
            return _events(self.model.lib.tinyasr_session_finish(self.handle))
        finally:
            self.close()
