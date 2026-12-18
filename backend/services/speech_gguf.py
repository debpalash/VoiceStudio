"""Local speech recognition with a resident, process-isolated transcribe.cpp session."""

from __future__ import annotations

import hashlib
import os
import re
import struct
import subprocess
import threading
import weakref
from functools import lru_cache
from pathlib import Path

from core import config
from services.model_catalogue import KNOWN_MODELS

CATALOG = {
    m["dictation_id"]: m for m in KNOWN_MODELS if m.get("engine") == "transcribe-cpp"
}
MAX_BYTES = 4 * 1024**3


def executable() -> Path:
    root = Path(__file__).resolve().parents[2]
    name = "vs-asr.exe" if os.name == "nt" else "vs-asr"
    if directory := os.environ.get("OMNIVOICE_ASR_BIN_DIR"):
        return Path(directory) / name
    bundled = root / "tools" / "asr" / name
    return bundled if bundled.is_file() else root / "electron" / "build" / "asr" / name


def folder() -> Path:
    return Path(config.DATA_DIR) / "speech-gguf"


def imported() -> list[str]:
    return [
        p.stem
        for p in sorted(folder().glob("custom-*.gguf"))
        if re.fullmatch(r"custom-[0-9a-f]{64}", p.stem) and not p.is_symlink()
    ]


def spec_for(mid):
    from services.sherpa_dictation import SherpaModelSpec

    if not isinstance(mid, str):
        return None
    model = CATALOG.get(mid)
    if model:
        return SherpaModelSpec(
            mid,
            model["repo_id"],
            model["label"],
            "offline",
            "transcribe-cpp",
            model["size_gb"],
            model["languages"],
            {"weights": model["required_files"][0]},
            recommended=mid == "asr-parakeet-v3",
        )
    if re.fullmatch(r"custom-[0-9a-f]{64}", mid):
        path = folder() / (mid + ".gguf")
        if path.is_file() and not path.is_symlink():
            return SherpaModelSpec(
                mid,
                "local/" + mid,
                "GGUF · " + mid[7:17],
                "offline",
                "transcribe-cpp",
                path.stat().st_size / 1024**3,
                "",
                {},
            )
    return None


def weights(spec) -> Path | None:
    from services.sherpa_dictation import _installed_snapshot

    if spec.id.startswith("custom-"):
        path = folder() / (spec.id + ".gguf")
        return path if path.is_file() and not path.is_symlink() else None
    base = _installed_snapshot(spec)
    if base:
        path = Path(base) / spec.files["weights"]
        if (
            path.is_file()
            and path.stat().st_size
            == CATALOG[spec.id]["required_file_min_bytes"][path.name]
        ):
            return path
    return None


@lru_cache(maxsize=24)
def _verify(path, mtime, expected):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("Speech model checksum mismatch")


def _stop(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    proc.stdin.close()
    proc.stdout.close()


class Session:
    def __init__(self, spec):
        self.spec = spec
        path = weights(spec)
        if not path:
            raise FileNotFoundError("Install the selected speech model first")
        digest = CATALOG[spec.id]["sha256"] if spec.id in CATALOG else spec.id[7:]
        _verify(path, path.stat().st_mtime_ns, digest)
        self.lock = threading.Lock()
        self.proc = subprocess.Popen(
            [str(executable()), str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.close = weakref.finalize(self, _stop, self.proc)
        timer = threading.Timer(90, self.proc.kill)
        timer.start()
        try:
            if self._number() != 1:
                raise ValueError("Unsupported speech model")
        except Exception:
            self.close()
            raise
        finally:
            timer.cancel()

    def _read(self, n):
        if n > 16 * 1024**2:
            raise ValueError("Invalid speech result")
        data = self.proc.stdout.read(n)
        if len(data) != n:
            raise RuntimeError(
                "Speech worker stopped or could not load the selected model"
            )
        return data

    def _number(self):
        return struct.unpack("<I", self._read(4))[0]

    def _text(self):
        return self._read(self._number()).decode("utf-8")

    def decode(self, samples, rate, hint=""):
        import numpy as np
        from scipy.signal import resample_poly

        if rate != 16000:
            samples = resample_poly(samples, 16000, rate)
        samples = np.ascontiguousarray(samples, dtype="<f4").reshape(-1)
        if samples.size > 16000 * 3600:
            raise ValueError("Speech worker accepts up to one hour at a time")
        prompt = (
            hint[:1000].encode()
            if self.spec.id
            in {
                "asr-whisper-turbo",
                "asr-qwen-06",
                "asr-qwencleo",
                "asr-ivrit",
                "asr-nb-whisper",
                "asr-kb-whisper",
            }
            else b""
        )
        with self.lock:
            timer = threading.Timer(max(60, samples.size / 8000), self.proc.kill)
            timer.start()
            try:
                self.proc.stdin.write(
                    struct.pack("<I", len(prompt))
                    + prompt
                    + struct.pack("<I", samples.size)
                )
                self.proc.stdin.write(memoryview(samples).cast("B"))
                self.proc.stdin.flush()
                status = self._number()
                if status:
                    raise RuntimeError(f"Speech recognition failed ({status})")
                text, language = self._text().strip(), self._text()
                words = []
                for _ in range(self._number()):
                    start, end, token = self._number(), self._number(), self._text()
                    if 0 <= start < end <= samples.size / 16 + 1000 and token.strip():
                        words.append(
                            {"word": token, "start": start / 1000, "end": end / 1000}
                        )
            finally:
                timer.cancel()
        from services.asr_backend import _sherpa_result

        result = _sherpa_result(text, samples, 16000)
        result["language"] = language or "auto"
        if words and text:
            result["segments"][0].update(
                words=words, start=words[0]["start"], end=words[-1]["end"]
            )
            result["chunks"][0]["timestamp"] = (words[0]["start"], words[-1]["end"])
            result["timestamps_available"] = True
        return result


def picker_specs():
    from services.sherpa_dictation import get_spec

    if not executable().is_file():
        return [get_spec("sherpa-parakeet-tdt-v3"), get_spec("sherpa-parakeet-tdt-v2")]
    return [spec for mid in [*CATALOG, *imported()] if (spec := spec_for(mid))]


def picker_default():
    return "asr-parakeet-v3" if executable().is_file() else "sherpa-parakeet-tdt-v3"


def validate_file(path):
    with path.open("rb") as source:
        if source.read(4) != b"GGUF":
            return False
    try:
        probe = subprocess.run(
            [str(executable()), str(path)],
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and probe.stdout == struct.pack("<I", 1)
