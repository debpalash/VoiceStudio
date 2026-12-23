#!/usr/bin/env python3
"""Render the voice gallery: every archetype preview, once, as a signed bundle.

The app renders archetype previews on the GPU on first request, which means a
fresh install hears nothing until the 2.4 GB TTS checkpoint has downloaded, and
every user pays a cold model load per voice. This script does that work once, on
a machine that already has the weights, and produces the artifacts
``backend/services/gallery.py`` downloads:

    <out>/manifest.json          schema + per-key filename/sha256/bytes/duration
    <out>/previews/<key>.mp3     64 kbps mono, one per distinct preview key
    <out>/featured.tar.gz        the 51 featured previews, as one request

**Publishing is a manual owner step.** This script only builds the directory and
prints the two commands that follow: signing ``manifest.json`` with the existing
Tauri release key (the client verifies against the pubkey already baked into the
binary — no second trust root) and uploading the result. Nothing here talks to
GitHub.

MP3 at 64 kbps mono is a bytes decision, not a quality one: 1126 previews of a
sample script are ~110 MB as WAV and ~9 MB as MP3, and the featured tarball a
first run pulls is ~450 kB. The app already plays user-dropped MP3s.

Provenance: every clip is passed through ``mark_synthetic(force=True)`` at the
tensor stage before encoding — ``force`` because publication must not depend on
the *publisher's* watermark preference — and detection is then re-run **on the
decoded MP3**. A rebuild replaces an existing preview only after verification.
For offline builds, cache both the AudioSeal generator and detector first.

Usage (from the repo root, with the model cached):

    python3 scripts/render_gallery.py --out dist/gallery
    python3 scripts/render_gallery.py --out dist/gallery --featured-only
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import gzip
import json
import os
import re
import stat
import sys
import tarfile
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

#: Must match ``services.gallery.SCHEMA_VERSION`` — the client refuses anything
#: else rather than guessing at an unknown layout.
SCHEMA_VERSION = 1

MP3_BITRATE = "64k"
MP3_CHANNELS = 1


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _encode_mp3(wav_path: Path, mp3_path: Path) -> None:
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg

    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(wav_path),
        "-ac", str(MP3_CHANNELS), "-b:a", MP3_BITRATE,
        # No metadata: the previews are identical for every user, and an
        # encoder/date tag would make otherwise-identical bytes differ per run.
        "-map_metadata", "-1",
        str(mp3_path),
    ]
    rc, _, err = await run_ffmpeg(cmd, timeout=120.0)
    if rc != 0 or not mp3_path.is_file():
        raise RuntimeError(f"mp3 encode failed: {err.decode('utf-8', 'replace')[:400]}")


async def _decode_wav(mp3_path: Path, wav_path: Path) -> None:
    """Decode back through ffmpeg so detection sees exactly the published bytes."""
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg

    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(mp3_path), "-c:a", "pcm_s16le", str(wav_path),
    ]
    rc, _, err = await run_ffmpeg(cmd, timeout=120.0)
    if rc != 0 or not wav_path.is_file():
        raise RuntimeError(f"mp3 decode failed: {err.decode('utf-8', 'replace')[:400]}")


def _load(path: Path):
    from services.audio_io import load_audio

    wav, sr = load_audio(str(path))
    return wav, int(sr)


async def _build_one(archetype: dict, key: str, work: Path, out_previews: Path) -> dict:
    """Render, mark, encode, verify — returns the manifest entry for *key*."""
    from api.routers.archetypes import _render_archetype_wav
    from services.watermark import detect_watermark, mark_synthetic

    raw_wav = work / f"{key}.raw.wav"
    marked_wav = work / f"{key}.marked.wav"
    mp3_path = out_previews / f"{key}.mp3"

    await _render_archetype_wav(archetype, raw_wav)
    wav, sr = _load(raw_wav)

    # force=True: the published clip carries the mark regardless of whether the
    # machine doing the publishing has invisible watermarking switched on. Same
    # contract as persona_bundle's preview embed.
    marked = mark_synthetic(wav, sr, force=True, context="gallery.publish")
    from api.routers.generation import _safe_torchaudio_save

    _safe_torchaudio_save(str(marked_wav), marked, sr)
    # Stage on the destination filesystem so replacement is atomic even if
    # the WAV scratch directory is on another volume.
    with tempfile.TemporaryDirectory(dir=out_previews, prefix=".render-") as staging:
        candidate = Path(staging) / mp3_path.name
        await _encode_mp3(marked_wav, candidate)
        check_wav = work / f"{key}.check.wav"
        await _decode_wav(candidate, check_wav)
        decoded, decoded_sr = _load(check_wav)
        verdict = detect_watermark(decoded, decoded_sr)
        if not verdict.get("is_watermarked"):
            raise AssertionError(
                f"watermark did not survive {MP3_BITRATE} mono encoding for {key} "
                f"(confidence {verdict.get('confidence')}, {verdict.get('error', '')}) — "
                "raise the bitrate or fix the embed before publishing"
            )

        data = candidate.read_bytes()
        duration = round(decoded.shape[-1] / max(decoded_sr, 1), 3)
        for scratch in (raw_wav, marked_wav, check_wav):
            scratch.unlink(missing_ok=True)
        candidate.replace(mp3_path)
    return {
        "filename": mp3_path.name,
        "sha256": _sha256(data),
        "bytes": len(data),
        "duration": duration,
        "featured": bool(archetype.get("is_featured")),
    }


def _write_featured_tarball(out: Path, previews: dict) -> dict:
    """Bundle the featured previews so a first run costs one request, not 51."""
    featured = sorted(k for k, e in previews.items() if e["featured"])
    archive = out / "featured.tar.gz"
    # mtime/uid/gid pinned so re-running with unchanged audio produces the same
    # archive bytes — the client diffs on sha256, and a timestamp would make
    # every rebuild look like a change worth re-downloading.
    with archive.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, mtime=0
    ) as compressed, tarfile.open(fileobj=compressed, mode="w") as tar:
        for key in featured:
            path = out / "previews" / f"{key}.mp3"
            info = tar.gettarinfo(str(path), arcname=f"previews/{key}.mp3")
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            with path.open("rb") as fh:
                tar.addfile(info, fh)
    data = archive.read_bytes()
    return {
        "filename": archive.name,
        "sha256": _sha256(data),
        "bytes": len(data),
        "count": len(featured),
    }


def _matches_preview(directory: Path, key: str, entry: dict) -> bool:
    """An interruption can leave a verified new MP3 beside the previous manifest."""
    if not re.fullmatch(r"[0-9a-f]{16}", key) or not isinstance(entry, dict):
        return False
    path = directory / f"{key}.mp3"
    size = entry.get("bytes")
    if (entry.get("filename") != path.name or type(size) is not int or size <= 0
            or not isinstance(entry.get("featured"), bool)):
        return False
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return False

        def nofollow(name, flags):
            return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0))

        with open(path, "rb", opener=nofollow) as source:
            if not os.path.samestat(info, os.fstat(source.fileno())):
                return False
            return hashlib.file_digest(source, "sha256").hexdigest() == entry.get("sha256")
    except OSError:
        return False


async def _main(args: argparse.Namespace) -> int:
    from core import archetypes as catalog
    from core.version import APP_VERSION
    from api.routers.archetypes import _preview_key
    from services.tts_backend import active_backend_id

    out = Path(args.out).resolve()
    out_previews = out / "previews"
    manifest_path = out / "manifest.json"
    if any(path.is_symlink() for path in (out_previews, manifest_path, out / "featured.tar.gz")):
        raise ValueError("Gallery output paths must not be symbolic links")
    out_previews.mkdir(parents=True, exist_ok=True)

    items = catalog.list_archetypes()
    if args.featured_only:
        items = [a for a in items if a["is_featured"]]
    # One clip per distinct key: archetypes that resolve to the same
    # (instruct, language) share a preview, exactly as the app's cache does.
    by_key: dict[str, dict] = {}
    for a in items:
        by_key.setdefault(_preview_key(a), a)
    keys = sorted(by_key)
    if args.limit:
        keys = keys[: args.limit]

    previews: dict[str, dict] = {}
    if args.resume and manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            previous = {}  # Interrupted manifest write. Rebuild from the catalogue.
        if (isinstance(previous, dict) and previous.get("schema") == SCHEMA_VERSION
                and isinstance(previous.get("previews"), dict)):
            previews = {
                k: e for k, e in previous["previews"].items()
                if _matches_preview(out_previews, k, e)
            }

    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="gallery-render-") as tmp:
        work = Path(tmp)
        for index, key in enumerate(keys, 1):
            if key in previews:
                continue
            archetype = by_key[key]
            print(f"[{index}/{len(keys)}] {key} {archetype['name']}", flush=True)
            try:
                previews[key] = await _build_one(archetype, key, work, out_previews)
            except AssertionError:
                raise  # a lost watermark is a build failure, not a bad voice
            except Exception as exc:
                failures.append(f"{key} ({archetype['id']}): {type(exc).__name__}: {exc}")
                print(f"    FAILED: {exc}", file=sys.stderr, flush=True)

    if not previews:
        print("nothing rendered", file=sys.stderr)
        return 1

    manifest = {
        "schema": SCHEMA_VERSION,
        "generated_at": int(time.time()),
        "engine": active_backend_id(),
        "engine_version": APP_VERSION,
        "format": {"codec": "mp3", "bitrate": MP3_BITRATE, "channels": MP3_CHANNELS},
        "featured": _write_featured_tarball(out, previews),
        "previews": dict(sorted(previews.items())),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")

    print(f"\n{len(previews)} previews → {out}")
    if failures:
        print(f"{len(failures)} archetype(s) did not render:", file=sys.stderr)
        for line in failures:
            print(f"  {line}", file=sys.stderr)
    print(
        "\nNext (manual, owner):\n"
        f"  minisign -Sm {manifest_path} -s <tauri-release.key> "
        f"-x {manifest_path}.minisig\n"
        "  gh release create gallery-v1 --repo debpalash/voicestudio-gallery "
        f"{manifest_path} {manifest_path}.minisig {out / 'featured.tar.gz'} "
        f"{out_previews}/*.mp3"
    )
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="dist/gallery", help="output directory")
    parser.add_argument("--featured-only", action="store_true",
                        help="render only the 51 featured archetypes")
    parser.add_argument("--limit", type=int, default=0, help="stop after N keys")
    parser.add_argument("--resume", action="store_true",
                        help="keep regular MP3s whose size and SHA-256 match <out>/manifest.json")
    return asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
