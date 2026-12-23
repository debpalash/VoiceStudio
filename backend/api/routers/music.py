"""Opt-in music generation for the Music workspace. ACE Music https://acemusic.ai"""

import asyncio
import contextlib
import functools
import json
import re
import secrets
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from api.dependencies import consumer_generation, require_consumer_credential, require_consumer_reads_admin_writes
from core import event_bus
from core.browser_guard import reject_cross_site_get
from fastapi.responses import FileResponse
from core.db import db_conn
from engines import ace_music
from services.music_tags import portable_recipe, read_recipe, track_recipe

router = APIRouter(
    prefix="/api/music", dependencies=[Depends(require_consumer_reads_admin_writes)]
)


ShortText = Annotated[str, Field(max_length=120)]
DirectionKey = Literal[
    "genre", "mood", "instruments", "bpm", "key", "language",
    "gender", "age", "vocal range", "personality", "voice style", "accent",
]


class TrackCredits(BaseModel):
    title: ShortText = ""
    artist: ShortText = ""
    album: ShortText = ""
    year: ShortText = ""
    playlist: ShortText = ""
    cover: int = Field(0, ge=0, le=6)


class Song(BaseModel):
    direction: dict[DirectionKey, ShortText] = Field(default_factory=dict)
    credits: TrackCredits = Field(default_factory=TrackCredits)
    parent: ShortText | None = None
    prompt: str = Field(min_length=1, max_length=4096)
    lyrics: str = Field("", max_length=4096)
    duration: int = Field(30, ge=1, le=600)
    seed: int | None = Field(None, ge=0, le=2**32 - 1)
    score: bool = False
    operation: Literal["new", "extend", "remix"] = "new"
    source_track: ShortText | None = None

    @property
    def render_prompt(self):
        notes = ", ".join(f"{key}: {value.strip()}" for key, value in self.direction.items() if value.strip())
        return f"{self.prompt}\n{notes}" if notes else self.prompt

    @model_validator(mode="after")
    def validate_text(self):
        if (self.operation != "new") != bool(self.source_track):
            raise ValueError("A source track is required for extending or remixing.")
        self.prompt = self.prompt.strip()
        if not self.lyrics.strip():
            self.lyrics = ""
        if not self.prompt or len(self.render_prompt) + len(self.lyrics.strip()) > 4096:
            raise ValueError(
                "Provide a description and keep the combined text within 4096 characters."
            )
        return self


def track_path(row):
    from api.routers.generation import _safe_output_path

    name = row.get("audio_path")
    path = _safe_output_path(name) if name and name.endswith(".wav") else None
    return Path(path) if path and Path(path).is_file() else None


def edit_track(track_id, field, value):
    from services.music_tags import staged_wav

    with db_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM generation_history WHERE id=? AND mode='music'", (track_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Track not found")
        row = dict(row)
        path = track_path(row)
        recipe = track_recipe(row, path)
        if field == "lyrics" and recipe.get("lyrics"):
            raise HTTPException(409, "This track already has lyrics")
        recipe[field] = value
        conn.execute(
            "UPDATE generation_history SET instruct=? WHERE id=? AND mode='music'",
            (json.dumps(recipe, ensure_ascii=False), track_id),
        )
        # Old releases served eight-digit paths as public media. Never add
        # private tags to those files. Exports still use the updated recipe.
        if path and re.fullmatch(r"music-take-[0-9a-f]{32}[.]wav", path.name):
            # Prepare the file first. Failed commits must never leave recoverable
            # lyrics in a WAV. Recheck after committing in case another writer won.
            with staged_wav(path, portable_recipe(recipe, row["text"], row["seed"])) as copy:
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute(
                    "SELECT instruct, audio_path FROM generation_history WHERE id=? AND mode='music'",
                    (track_id,),
                ).fetchone()
                if (current and current["audio_path"] == row["audio_path"]
                        and read_recipe(current["instruct"]) == recipe):
                    try:
                        copy.replace(path)
                    except OSError:
                        # The write lock and equality check above ensure we undo
                        # only this edit. A retry may then attach the lyrics.
                        conn.execute(
                            "UPDATE generation_history SET instruct=? WHERE id=?",
                            (row["instruct"], track_id),
                        )
                        conn.commit()
                        raise
    event_bus.emit("generation_history", {"action": field, "id": track_id})


@router.put("/tracks/{track_id}/credits")
def update_credits(track_id: str, credits: TrackCredits):
    """Edit library fields without changing audio or the original instructions."""
    edit_track(track_id, "credits", credits.model_dump())
    return credits


class TrackLyrics(BaseModel):
    lyrics: str = Field(min_length=1, max_length=4096)


@router.put("/tracks/{track_id}/lyrics")
def save_lyrics(track_id: str, body: TrackLyrics):
    """Attach reviewed lyrics to a track with no saved lyrics."""
    lyrics = body.lyrics.strip()
    if not lyrics:
        raise HTTPException(422, "Lyrics cannot be blank")
    edit_track(track_id, "lyrics", lyrics)
    return {"id": track_id}


def export_source(track_id):
    from api.routers.generation import recovery_path

    path = recovery_path(track_id)
    if path:
        from services.music_tags import read_wav

        data = read_wav(path)
        if data.get("model") == ace_music.ENGINE:
            return path, data
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM generation_history WHERE id=? AND mode='music'", (track_id,)
        ).fetchone()
    if row:
        row = dict(row)
        path = track_path(row)
        if path:
            return path, portable_recipe(track_recipe(row, path), row["text"], row["seed"])
    raise HTTPException(404, "Track not found")


EXPORT_FORMATS = {
    "wav": ("music.wav", "audio/wav", ()),
    "flac": ("music.flac", "audio/flac", ("flac",)),
    "mp3": ("music.mp3", "audio/mpeg", ("libmp3lame", "-q:a", "2")),
    "m4a": ("music.m4a", "audio/mp4", ("aac", "-b:a", "256k")),
}


@router.get(
    "/tracks/{track_id}/export",
    dependencies=[Depends(reject_cross_site_get), Depends(require_consumer_credential)],
    response_class=FileResponse,
    responses={200: {"content": {
        mime: {"schema": {"type": "string", "format": "binary"}} for _, mime, _ in EXPORT_FORMATS.values()
    }}},
)
async def export_track(track_id: str, format: Literal["wav", "mp3", "flac", "m4a"], strip: bool = False):
    from starlette.background import BackgroundTask
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg
    from services.music_tags import write_tags
    from mutagen.wave import WAVE
    import shutil
    import tempfile

    if format not in EXPORT_FORMATS:
        raise HTTPException(422, "Unsupported music format")
    filename, mime, codec = EXPORT_FORMATS[format]
    source, data = await asyncio.to_thread(export_source, track_id)
    folder = tempfile.TemporaryDirectory()
    dest = Path(folder.name) / filename
    try:
        if format == "wav":
            await asyncio.to_thread(shutil.copyfile, source, dest)
            if strip:
                await asyncio.to_thread(lambda: WAVE(dest).delete())
        else:
            ffmpeg = find_ffmpeg()
            if not ffmpeg:
                raise HTTPException(503, "FFmpeg is required for this format")
            code, _, _ = await run_ffmpeg([
                ffmpeg, "-nostdin", "-v", "error", "-f", "wav", "-i", str(source),
                "-map", "0:a:0", "-map_metadata", "-1", "-c:a", *codec, str(dest),
            ])
            if code:
                raise HTTPException(500, "Music export failed")
        if not strip:
            try:
                await asyncio.to_thread(write_tags, dest, data)
            except Exception:
                if format != "wav":
                    raise
                # A tag writer may have partially changed the copy. Recover
                # audio from the original and omit potentially stale metadata.
                await asyncio.to_thread(shutil.copyfile, source, dest)
                await asyncio.to_thread(lambda: WAVE(dest).delete())
        return FileResponse(
            dest, filename=dest.name, media_type=mime,
            headers={"Cache-Control": "private, no-store"},
            background=BackgroundTask(folder.cleanup),
        )
    except BaseException:
        folder.cleanup()
        raise


@router.get("/status")
def status():
    from services.sidecar_install import SPECS

    return {
        "installed": ace_music.installed(),
        "bytes": SPECS[ace_music.ENGINE].weights_bytes,
        "terms": Path(ace_music.__file__)
        .with_name("LICENSE")
        .read_text(encoding="utf-8"),
        "runtime": "MLX" if ace_music.MLX else "PyTorch",
    }


@router.post("/generate", dependencies=[Depends(require_consumer_credential)])
@consumer_generation
async def generate(song: Song, request: Request):
    """Generate stereo music locally with ACE Music https://acemusic.ai."""
    from api.routers.generation import _finalize_generation, reserve_history_takes
    from services.model_acceptance import ensure_accepted
    from services.model_manager import (
        GpuJobTimeoutError,
        GpuPoolBusyError,
        run_on_gpu_pool_guarded,
    )
    from services.watermark import mark_synthetic_async
    import soundfile as sf

    await asyncio.to_thread(ensure_accepted, [ace_music.REPO])
    if not await asyncio.to_thread(ace_music.installed):
        raise HTTPException(409, "Install ACE Music v1 Flash in Music first.")
    start = time.time()
    params = song.model_dump(include={"lyrics", "duration", "score", "seed"})
    params["lyrics"] = song.lyrics.strip()
    params["prompt"] = song.render_prompt
    if song.seed is None:
        params["seed"] = secrets.randbits(32)
    # Retention may run in another request while the model generates a new
    # section. Keep the source until its samples are part of the new waveform.
    reservation = (
        reserve_history_takes([(song.source_track, "music")])
        if song.operation == "extend" and song.source_track is not None
        else contextlib.nullcontext()
    )
    with reservation:
        source_path = None
        if song.source_track:
            path, recipe = await asyncio.to_thread(export_source, song.source_track)
            if song.operation == "extend":
                try:
                    await asyncio.to_thread(ace_music.check_source, path, song.duration)
                    source_path = path
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                except (sf.SoundFileError, OSError) as exc:
                    raise HTTPException(422, "Source track is no longer available or invalid.") from exc
            else:
                notation = recipe.get("abc_score")
                if not isinstance(notation, str) or not notation.strip():
                    raise HTTPException(422, "This track has no saved musical score.")
                params["abc_score"] = notation
                params["score"] = True
        if params["score"]:
            params["capture_score"] = True
        job = asyncio.create_task(
            run_on_gpu_pool_guarded(
                functools.partial(ace_music.render, **params),
                what="ACE Music",
                timeout=900 + 15 * song.duration,
            )
        )
        try:
            while not job.done():
                if await request.is_disconnected():
                    raise HTTPException(499, "Client disconnected")
                await asyncio.wait({job}, timeout=0.5)
            audio = job.result()
        except (GpuJobTimeoutError, GpuPoolBusyError) as exc:
            raise HTTPException(503, str(exc), headers={"Retry-After": "30"}) from exc
        except (RuntimeError, OSError, ValueError) as exc:
            raise HTTPException(
                500,
                "ACE Music generation failed. Check the installation and available memory.",
            ) from exc
        finally:
            if not job.done():
                job.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await job
        del job  # The completed task must not keep its original waveform alive.

        recipe = song.model_dump(exclude={"prompt", "seed"})
        if isinstance(audio, tuple):
            audio, notation = audio
            if notation and source_path is None:
                recipe["abc_score"] = notation

        # AudioSeal expects mono inputs. Mark the two channels independently.
        import torch

        audio = torch.cat(
            [
                await mark_synthetic_async(
                    channel, ace_music.RATE, context="music.finalize"
                )
                for channel in audio.split(1)
            ]
        )
        if source_path is not None:
            try:
                source = await asyncio.to_thread(ace_music.read_source, source_path, song.duration)
                audio = await asyncio.to_thread(ace_music.join_sections, source, audio)
                del source  # The joined waveform owns its samples.
            except (ValueError, OSError, sf.SoundFileError) as exc:
                raise HTTPException(422, "Source track is no longer available or invalid.") from exc
    _, meta = await _finalize_generation(
        audio,
        ace_music.RATE,
        text=song.prompt,
        history_mode="music",
        ref_audio_path=None,
        language=None,
        instruct=json.dumps(recipe, ensure_ascii=False),
        resolved_profile_id=None,
        used_seed=params["seed"],
        start_time=start,
        already_marked=True,
        engine_id=ace_music.ENGINE,
    )
    return {
        "id": meta["id"],
        **({"wav_only": True} if meta.get("wav_only") else {}),
        "audio_url": f"/audio/{meta['filename']}",
        "duration_s": meta["duration"],
        "seed": params["seed"],
    }
