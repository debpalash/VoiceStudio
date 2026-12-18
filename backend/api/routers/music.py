"""Opt-in music generation for the Music workspace. ACE Music https://acemusic.ai"""

import asyncio
import contextlib
import functools
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from api.dependencies import consumer_generation, require_consumer_reads_admin_writes
from engines import ace_music

router = APIRouter(
    prefix="/api/music", dependencies=[Depends(require_consumer_reads_admin_writes)]
)


class Song(BaseModel):
    prompt: str = Field(min_length=1, max_length=4096)
    lyrics: str = Field("", max_length=4096)
    duration: int = Field(30, ge=1, le=600)
    seed: int | None = Field(None, ge=0, le=2**32 - 1)
    score: bool = False

    @model_validator(mode="after")
    def validate_text(self):
        self.prompt = self.prompt.strip()
        self.lyrics = self.lyrics.strip()
        if not self.prompt or len(self.prompt) + len(self.lyrics) > 4096:
            raise ValueError(
                "Provide a description and keep the combined text within 4096 characters."
            )
        return self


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


@router.post("/generate")
@consumer_generation
async def generate(song: Song, request: Request):
    """Generate stereo music locally with ACE Music https://acemusic.ai."""
    from api.routers.generation import _finalize_generation
    from services.model_acceptance import ensure_accepted
    from services.model_manager import (
        GpuJobTimeoutError,
        GpuPoolBusyError,
        run_on_gpu_pool_guarded,
    )
    from services.watermark import mark_synthetic_async

    await asyncio.to_thread(ensure_accepted, [ace_music.REPO])
    if not await asyncio.to_thread(ace_music.installed):
        raise HTTPException(409, "Install ACE Music v1 Flash in Music first.")
    start = time.time()
    params = song.model_dump()
    if song.seed is None:
        params["seed"] = secrets.randbits(32)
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
    _, meta = await _finalize_generation(
        audio,
        ace_music.RATE,
        text=song.prompt,
        history_mode="music",
        ref_audio_path=None,
        language=None,
        instruct=None,
        resolved_profile_id=None,
        used_seed=params["seed"],
        start_time=start,
        already_marked=True,
        engine_id=ace_music.ENGINE,
    )
    return {
        "id": meta["id"],
        "audio_url": f"/audio/{meta['filename']}",
        "duration_s": meta["duration"],
        "seed": params["seed"],
    }
