#!/usr/bin/env python3
"""Smoke-test the standalone GGUF CLI without installing the Python ML backend."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
import wave


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--codec", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    for path in (args.binary, args.model, args.codec):
        if not path.is_file():
            parser.error(f"Missing file: {path}")
    if not os.access(args.binary, os.X_OK):
        parser.error(f"Binary is not executable: {args.binary}")
    if args.output.exists():
        parser.error(f"Refusing to overwrite: {args.output}")
    if args.timeout <= 0:
        parser.error("Timeout must be positive")

    binary = args.binary.resolve()
    env = dict(os.environ, GGML_BACKEND="CPU")
    # The native build places its dynamically linked GGML libraries alongside
    # the executable; on macOS the loader needs to find that directory.
    if sys.platform == "darwin":
        current = env.get("DYLD_LIBRARY_PATH", "")
        env["DYLD_LIBRARY_PATH"] = os.pathsep.join(
            part for part in (str(binary.parent), current) if part
        )
    started = time.monotonic()
    subprocess.run(
        [
            str(binary), "--model", str(args.model.resolve()),
            "--codec", str(args.codec.resolve()), "--lang", "English",
            "-o", str(args.output.resolve()),
        ],
        input=b"Hello, this is an Intel Mac voice test.\n",
        env=env, check=True, timeout=args.timeout,
    )
    elapsed = time.monotonic() - started
    with wave.open(str(args.output), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (24000, 1, 2):
            raise RuntimeError("Expected 24 kHz, mono, 16-bit PCM")
        frames = wav.getnframes()
        if frames < 24000:
            raise RuntimeError("Expected at least one second of non-silent speech")
        pcm = wav.readframes(frames)
        if len(pcm) != frames * wav.getnchannels() * wav.getsampwidth():
            raise RuntimeError("Truncated WAV payload: fewer bytes than declared frames")
        if not any(pcm):
            raise RuntimeError("Expected at least one second of non-silent speech")
    duration = frames / 24000
    print(f"PASS: {duration:.2f}s WAV, {elapsed:.2f}s wall time, RTF={elapsed/duration:.2f}")
    print("Listen to the output to check intelligibility; this is not a full app test.")


if __name__ == "__main__":
    main()
