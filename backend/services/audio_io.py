"""Single audited audio-write path for VoiceStudio — closes BUG-01 / issue #48.

All in-tree audio-write call sites in ``backend/api/routers/`` converge on
the helpers in this module:

* ``_safe_torchaudio_save`` — wraps ``torchaudio.save``. Defends against the
  four documented failure modes that produce silently-corrupt WAVs:

      1. CUDA / MPS tensor handed to a backend that can only serialize CPU
         tensors → header looks valid, data chunk is empty.
      2. Non-contiguous tensor (after ``torch.cat`` of sliced segments) →
         the soundfile backend reads bytes in stride order, the file ends
         up containing interleaved garbage that decodes as noise.
      3. Out-of-range float values (``apply_mastering`` produces transient
         peaks > 1.0 on dynamic input) → TorchCodec 2.9+ clamps to int16
         silently, low-volume tracks become silence after clipping.
      4. Non-float32 dtype (float64 from numpy round-trips, int16 from a
         previous decode) → TorchCodec 2.9+ requires float32-in-[-1, 1]
         and the soundfile backend's dtype handling differs from sox's,
         producing inaudible output on some platforms.

  We also pass ``encoding`` and ``bits_per_sample`` *explicitly* so that
  torchaudio's backend auto-selection (sox → soundfile → TorchCodec in
  2.9+) cannot silently change the on-disk format between versions.

* ``_safe_soundfile_write`` — sibling helper for the one in-tree
  ``sf.write`` site (``dub_core.py``). soundfile's API surface differs
  from torchaudio's (numpy array, ``subtype`` instead of ``encoding`` +
  ``bits_per_sample``) so it gets its own entry point with the same
  sanity checks (dtype / contiguity / shape / range).

* ``atomic_save_wav`` — pre-existing P0 helper (commit fb52140). Writes
  to a sibling temp file in the same directory and ``os.replace()`` into
  place so the target either holds a complete WAV or its previous
  contents — never a truncated one. ``atomic_save_wav`` now delegates
  the actual encode to ``_safe_torchaudio_save`` so the atomicity and
  correctness guarantees compose: every byte that ever lands at the
  target path was produced by the audited helper.

A regression-grep gate in ``tests/backend/test_dub_pipeline_wav.py``
asserts that ``backend/api/routers/`` contains zero direct
``torchaudio.save`` / ``soundfile.write`` / ``sf.write`` calls. Future
code that adds an audio write must go through one of the helpers in
this module.

Closes #48 / BUG-01.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass

from core.render_trace import timed as _render_timed
import os
import shutil
import subprocess
import tempfile
from typing import Any, BinaryIO, Union

import numpy as np
import torch

# torchaudio can fail to import outright (missing TorchCodec shared libraries,
# a broken wheel on arm64 CUDA hosts). An unguarded module-level import here
# turns that into a full startup crash, because api.routers.* import this
# module during the ml_imports phase and _deferred_startup treats any failure
# there as fatal (#3150 review). Degrade instead: every call site below falls
# back to soundfile/ffmpeg when the module is None.
try:
    import torchaudio
except Exception:  # noqa: BLE001
    torchaudio = None  # type: ignore[assignment]

logger = logging.getLogger("omnivoice.audio_io")

# A WAV destination is either a filesystem path or a binary stream
# (``io.BytesIO`` for in-memory responses). ``torchaudio.save`` accepts
# both; we forward whichever the caller hands us.
PathOrBuf = Union[str, "os.PathLike[str]", BinaryIO, io.IOBase]
MAX_DECODED_AUDIO_BYTES = 512 * 1024 ** 2
MAX_COMPRESSED_AUDIO_BYTES = 512 * 1024 ** 2
_DECODE_DISK_RESERVE = 64 * 1024 ** 2


def pcm16_mono(wav_tensor: torch.Tensor) -> torch.Tensor:
    """Float audio → mono int16 for the streaming wire (``pcm16`` frames).

    Takes channel 0 of an N-D tensor. Audio that overshoots full scale is
    scaled down to fit instead of hard-clipped: streamed chunks are
    provenance-marked before they are encoded (#1169), and clipping a marked
    chunk can erase the mark, while a uniform gain change cannot. Ordinary
    output is normalized below full scale, so this is normally a plain cast.
    """
    wav = wav_tensor.detach().float().cpu()
    while wav.ndim > 1:
        wav = wav[0]
    peak = float(wav.abs().max()) if wav.numel() else 0.0
    if peak > 1.0:
        wav = wav / peak
    return (wav * 32767).round().clamp(-32768, 32767).to(torch.int16)


def _is_resource_failure(exc: BaseException) -> bool:
    """Out-of-memory is not a format problem; decoding again elsewhere would repeat it."""
    oom = getattr(torch, "OutOfMemoryError", None)
    return (oom is not None and isinstance(exc, oom)) or "out of memory" in str(exc).lower()


def load_audio(source: PathOrBuf) -> tuple[torch.Tensor, int]:
    """Read normalized channel-first audio even when TorchCodec is unavailable.

    torchaudio is tried first. When it cannot decode the input (no TorchCodec,
    or a container its backends do not read, such as M4A/AAC without FFmpeg
    shared libraries), soundfile and then the ffmpeg CLI are tried. If every
    decoder fails, torchaudio's own error is raised with the fallback's chained,
    so corrupt input still reports the primary decoder's message (#3689).
    Out-of-memory and size-limit failures (ValueError) are never retried.
    """
    position = source.tell() if hasattr(source, "tell") and getattr(source, "seekable", lambda: False)() else None
    primary_error: RuntimeError | None = None
    if torchaudio is not None:
        try:
            return torchaudio.load(source)
        except (ImportError, RuntimeError) as exc:
            if _is_resource_failure(exc):
                raise
            if isinstance(exc, RuntimeError) and "could not load libtorchcodec" not in str(exc).lower():
                primary_error = exc
            if position is not None:
                source.seek(position)
    try:
        samples, sample_rate = _load_audio_fallback(source, position)
    except RuntimeError as fallback_error:
        if primary_error is None:
            raise
        raise primary_error from fallback_error
    return torch.from_numpy(samples.T), sample_rate


class AudioDecoderUnavailable(RuntimeError):
    """No installed decoder reads this format; the message says how to fix it."""


def _load_audio_fallback(source: PathOrBuf, position: int | None) -> tuple[np.ndarray, int]:
    """Decode with soundfile, then the ffmpeg CLI. Returns (frames x channels, rate)."""
    import soundfile as sf
    try:
        samples, sample_rate = sf.read(source, dtype="float32", always_2d=True)
    except RuntimeError as unsupported:
        # libsndfile does not support every accepted upload container (AAC,
        # M4A in particular). Decode with the already-installed ffmpeg.
        from services.ffmpeg_utils import find_ffmpeg, local_inputs_only

        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise AudioDecoderUnavailable(
                "Decoding this audio format requires ffmpeg. Install it (Settings → Audio tools) "
                "or convert the file to WAV."
            ) from unsupported
        temporary = None
        try:
            if hasattr(source, "read"):
                if position is not None:
                    source.seek(position)
                fd, temporary = tempfile.mkstemp(suffix=".audio")
                with os.fdopen(fd, "wb") as target:
                    copied = 0
                    while True:
                        remaining = min(
                            MAX_COMPRESSED_AUDIO_BYTES - copied,
                            shutil.disk_usage(tempfile.gettempdir()).free - _DECODE_DISK_RESERVE,
                        )
                        if remaining < 0:
                            raise ValueError("Audio exceeds the input size limit; free temporary storage or use a shorter clip.")
                        chunk = source.read(min(1024 ** 2, remaining + 1))
                        if not chunk:
                            break
                        if len(chunk) > remaining:
                            raise ValueError("Audio exceeds the input size limit; free temporary storage or use a shorter clip.")
                        target.write(chunk)
                        copied += len(chunk)
                filename = temporary
            else:
                filename = os.fspath(source)
            # Keep decoded transport on disk, not as another full WAV in
            # memory alongside the sample tensor. Close/unlink on all exits.
            with tempfile.TemporaryFile() as decoded:
                limit = min(MAX_DECODED_AUDIO_BYTES,
                            shutil.disk_usage(tempfile.gettempdir()).free - _DECODE_DISK_RESERVE)
                if limit <= 0:
                    raise ValueError("Audio exceeds the decoding size limit; free temporary storage or use a shorter clip.")
                try:
                    subprocess.run(
                        local_inputs_only(
                            [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                             "-i", filename,
                             "-map", "0:a:0", "-f", "wav", "-c:a", "pcm_f32le",
                             "-fs", str(limit), "pipe:1"],
                            tool="ffmpeg",
                        ),
                        stdout=decoded, stderr=subprocess.PIPE, check=True, timeout=120,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except subprocess.CalledProcessError as failed:
                    from core.failure import strip_ffmpeg_banner

                    detail = strip_ffmpeg_banner((failed.stderr or b"").decode("utf-8", "replace")).strip()[-300:]
                    raise RuntimeError(
                        f"ffmpeg could not decode the audio: {detail or f'exit {failed.returncode}'}"
                    ) from failed
                except subprocess.TimeoutExpired as slow:
                    raise RuntimeError("ffmpeg took too long to decode the audio; use a shorter clip.") from slow
                # ffmpeg exits successfully at -fs; never return truncated audio.
                if decoded.seek(0, os.SEEK_END) >= limit:
                    raise ValueError("Audio exceeds the decoding size limit; use a shorter clip.")
                decoded.seek(0)
                samples, sample_rate = sf.read(decoded, dtype="float32", always_2d=True)
        finally:
            if temporary is not None:
                os.unlink(temporary)
    return samples, sample_rate

@dataclass(frozen=True)
class AudioInfo:
    """Header facts about an audio file; field names mirror ``torchaudio.info``."""

    sample_rate: int
    num_frames: int
    num_channels: int
    bits_per_sample: int  # 0 when the format has no fixed width (compressed)


_SUBTYPE_BITS = {
    "PCM_S8": 8, "PCM_U8": 8, "PCM_16": 16, "PCM_24": 24, "PCM_32": 32,
    "FLOAT": 32, "DOUBLE": 64,
}


def _riff_wav_header(source: PathOrBuf) -> "AudioInfo | None":
    """Header-DECLARED facts of a fixed-width RIFF/WAVE file, or None.

    Handles integer PCM, IEEE float and WAVE_FORMAT_EXTENSIBLE. Reports what the
    ``data`` chunk header claims, as ``torchaudio.info`` did: libsndfile clamps
    the frame count to the bytes actually present, which would hide a truncated
    cache from the dub fast-path integrity check (``_cached_payload_intact``)
    that compares the two. Leaves a seekable stream where it found it.
    """
    import struct

    handle = source if hasattr(source, "read") else open(os.fspath(source), "rb")
    start = handle.tell() if hasattr(handle, "tell") else 0
    try:
        head = handle.read(12)
        if len(head) != 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None
        fmt = None
        while True:
            chunk = handle.read(8)
            if len(chunk) != 8:
                return None
            cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if cid == b"fmt ":
                body = handle.read(size)
                if len(body) < 16:
                    return None
                tag, channels, rate, _brate, _align, bits = struct.unpack("<HHIIHH", body[:16])
                if tag not in (1, 3, 0xFFFE) or channels < 1 or bits < 8 or bits % 8:
                    return None
                fmt = (channels, rate, bits)
                if size % 2:
                    handle.read(1)
            elif cid == b"data":
                if fmt is None:
                    return None
                channels, rate, bits = fmt
                return AudioInfo(rate, size // (channels * bits // 8), channels, bits)
            else:
                handle.seek(size + (size % 2), os.SEEK_CUR)
    finally:
        if handle is source:
            try:
                handle.seek(start)
            except (OSError, ValueError):
                pass
        else:
            handle.close()


def audio_info(source: PathOrBuf) -> AudioInfo:
    """Read an audio header without ``torchaudio.info``.

    torchaudio 2.9 removed ``info`` (and routes ``load`` through TorchCodec), so
    every caller of it died with ``AttributeError`` — which the dub cache checks
    swallow, silently treating each cached segment as missing and re-rendering
    the whole job (#2378). Fixed-width WAV reports its declared header values;
    libsndfile reads the other formats the app writes; anything else falls back
    to a full :func:`load_audio` decode. Raises whatever the underlying reader
    raises for an unreadable file.
    """
    import soundfile as sf

    position = source.tell() if hasattr(source, "tell") and getattr(source, "seekable", lambda: False)() else None
    declared = _riff_wav_header(source)
    if declared is not None:
        return declared
    if position is not None:
        source.seek(position)
    try:
        meta = sf.info(source)
    except RuntimeError:  # LibsndfileError subclasses it
        # sf.info may have consumed header bytes; the decoder needs them all.
        if position is not None:
            source.seek(position)
        wav, rate = load_audio(source)
        return AudioInfo(int(rate), int(wav.shape[-1]), int(wav.shape[0]), 0)
    if position is not None:
        source.seek(position)
    return AudioInfo(
        int(meta.samplerate), int(meta.frames), int(meta.channels),
        _SUBTYPE_BITS.get(meta.subtype, 0),
    )


# Opus is carried in Ogg for both .opus and .ogg filenames.
OPUS_CODEC_ARGS = ["-c:a", "libopus", "-b:a", "64k"]
OPUS_SAMPLE_RATE = 48000
# VBR ~190 kbps, the same quality the dub exporter uses for MP3.
MP3_CODEC_ARGS = ["-c:a", "libmp3lame", "-q:a", "2"]


async def encode_ogg_opus(wav: bytes | str | os.PathLike[str]) -> bytes:
    """Transcode a WAV render or saved WAV to Ogg/Opus; never return WAV on error."""
    return await _encode_with_ffmpeg(
        wav, "Ogg/Opus", ["-ar", str(OPUS_SAMPLE_RATE), *OPUS_CODEC_ARGS, "-f", "ogg"],
    )


async def encode_mp3(wav: bytes | str | os.PathLike[str]) -> bytes:
    """Transcode a WAV render or saved WAV to MP3; never return WAV on error."""
    return await _encode_with_ffmpeg(wav, "MP3", [*MP3_CODEC_ARGS, "-f", "mp3"])


PEAKS_SAMPLE_RATE = 1000


async def audio_peaks(path: str | os.PathLike[str], buckets: int) -> dict:
    """Loudness outline of a saved render, for drawing its waveform.

    ffmpeg decodes any format the app saves to a 1 kHz mono loudness
    envelope (about 5 MB for an hour), so a long render costs neither the
    browser's memory nor a full-rate decode. The signal is rectified before
    that last resample: 1 kHz audio keeps nothing above 500 Hz, so resampling
    the waveform itself would draw speech's higher frequencies as silence.
    Rectifying at 8 kHz keeps the speech band at a fraction of a full-rate
    pass. Returns the duration in seconds and ``buckets`` peaks scaled 0-100
    to the loudest one.
    """
    pcm = await _encode_with_ffmpeg(
        path, "Waveform",
        [
            "-vn", "-ac", "1",
            "-af", f"aresample=8000,aeval=abs(val(0)),aresample={PEAKS_SAMPLE_RATE}",
            "-acodec", "pcm_s16le", "-f", "s16le",
        ],
    )
    import asyncio

    # Scanning an hours-long envelope is pure Python: keep it off the event loop.
    return await asyncio.to_thread(peaks_from_pcm, pcm, buckets)


def peaks_from_pcm(pcm: bytes, buckets: int) -> dict:
    """Split 16-bit little-endian mono PCM at PEAKS_SAMPLE_RATE into peaks."""
    import array
    import sys

    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    total = len(samples)
    count = max(1, min(int(buckets), total)) if total else 0
    raw = []
    for index in range(count):
        chunk = samples[index * total // count:(index + 1) * total // count]
        raw.append(max(-min(chunk), max(chunk)) if chunk else 0)
    loudest = max(raw, default=0) or 1
    return {
        "duration": total / PEAKS_SAMPLE_RATE,
        "peaks": [round(value * 100 / loudest) for value in raw],
    }


async def _encode_with_ffmpeg(
    wav: bytes | str | os.PathLike[str], label: str, output_args: list[str],
) -> bytes:
    """Run ffmpeg from a WAV to stdout with ``output_args``.

    Failures raise RuntimeError whose message is safe to log and return to
    the client: the input path is reduced to its file name and home paths
    and secrets are scrubbed from ffmpeg's stderr.
    """
    import asyncio
    from core.failure import strip_ffmpeg_banner
    from core.scrub import scrub_text
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg

    ffmpeg = await asyncio.to_thread(find_ffmpeg)
    if not ffmpeg:
        raise RuntimeError(
            f"{label} output requires ffmpeg. Install it (Settings → Audio tools) "
            "or set FFMPEG_PATH."
        )
    temporary = None
    try:
        if isinstance(wav, bytes):
            fd, temporary = tempfile.mkstemp(suffix=".wav")
            with os.fdopen(fd, "wb") as handle:
                handle.write(wav)
            src = temporary
        else:
            src = os.fspath(wav)
        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", src, *output_args, "pipe:1",
        ]
        rc, out, err = await run_ffmpeg(cmd, timeout=300.0)
    finally:
        if temporary is not None:
            os.unlink(temporary)
    if rc != 0 or not out:
        detail = strip_ffmpeg_banner((err or b"").decode("utf-8", "replace"))
        detail = scrub_text(detail.replace(src, os.path.basename(src))).strip()[-300:]
        raise RuntimeError(f"{label} encoding failed: {detail or f'ffmpeg exit {rc}'}")
    return out


def _ensure_audio_parent(path_or_buf: PathOrBuf) -> None:
    """Recover app output folders removed after backend initialization."""
    if isinstance(path_or_buf, (str, os.PathLike)):
        os.makedirs(os.path.dirname(os.path.abspath(path_or_buf)), exist_ok=True)


@_render_timed('save')
def _safe_torchaudio_save(
    path_or_buf: PathOrBuf,
    tensor: torch.Tensor,
    sample_rate: int,
    *,
    format: str = "wav",
    bits_per_sample: int = 16,
) -> None:
    """Single audited torchaudio.save wrapper. Closes BUG-01 / issue #48.

    The caller hands us a tensor that may have come from a GPU model, may
    have been concatenated from non-contiguous slices, may carry transient
    peaks above 1.0 from upstream mastering, and may not even be float32.
    We normalize all of those before delegating to ``torchaudio.save`` so
    the on-disk WAV always has a valid header and audible samples.

    Args:
        path_or_buf: Filesystem path or binary stream. ``io.BytesIO``
            works for in-memory response bodies.
        tensor: Audio. Accepts ``(samples,)`` (1D, mono) or
            ``(channels, samples)`` (2D). Any device, any dtype.
        sample_rate: WAV sample rate in Hz.
        format: Container format. ``"wav"`` (default), ``"flac"``,
            ``"mp3"``, or ``"ogg"`` (passed through to torchaudio).
        bits_per_sample: 16 (default, ``PCM_S``) or 32 (``PCM_F``).
            Ignored for non-WAV formats where the codec controls the
            sample width.

    Raises:
        ValueError: if the tensor is empty (``numel() == 0``). A
            zero-length WAV would decode silently as "no error, no
            audio" — exactly the failure mode #48 was about, so we
            refuse to produce it.
    """
    if not torch.is_tensor(tensor):
        raise TypeError(
            f"_safe_torchaudio_save expects a torch.Tensor, got {type(tensor).__name__}"
        )
    if tensor.numel() == 0:
        raise ValueError(
            "_safe_torchaudio_save refuses to write an empty audio tensor — "
            "a zero-length WAV decodes silently as 'valid but empty', which "
            "is the silent-corruption mode #48 was about."
        )

    # ── Failure mode 1: CUDA / MPS tensor. The soundfile backend cannot
    # serialize a non-CPU tensor; older torchaudio versions raised, newer
    # ones silently fall back to a zero-filled CPU copy.
    if tensor.device.type != "cpu":
        tensor = tensor.cpu()

    # Integer PCM is full-scale, not normalized: casting int16 without
    # scaling clips nearly every sample and libvorbis rejects s16 input.
    if tensor.dtype in (torch.int16, torch.int32):
        scale = 32768.0 if tensor.dtype == torch.int16 else 2147483648.0
        tensor = tensor.to(torch.float32).div_(scale)
    elif tensor.dtype != torch.float32:
        tensor = tensor.to(torch.float32)

    # ── Failure mode 3: out-of-range values. apply_mastering produces
    # transient peaks > 1.0 on dynamic input; the soundfile backend
    # wraps these around (int16 overflow) on some platforms instead of
    # clipping, producing audible pops.
    tensor = tensor.clamp(-1.0, 1.0)

    # Normalize shape to (channels, samples). torchaudio.save accepts
    # both 1D and 2D but the soundfile backend complains on 1D.
    if tensor.ndim == 1:
        tensor = tensor.unsqueeze(0)
    elif tensor.ndim != 2:
        raise ValueError(
            f"_safe_torchaudio_save expects 1D or 2D tensor, got shape {tuple(tensor.shape)}"
        )

    # ── Failure mode 2: non-contiguous. After torch.cat() of sliced
    # segments (the dub_generate.py:390 / batch.py:341 pattern) the
    # result is often non-contiguous; the soundfile backend reads bytes
    # in stride order and writes garbage.
    if not tensor.is_contiguous():
        tensor = tensor.contiguous()

    # Explicit encoding + bits_per_sample defends against torchaudio
    # backend drift. As of 2.9 the default backend selection went
    # sox → soundfile → TorchCodec; with no encoding kwarg the on-disk
    # format depends on which backend was picked at import time. Pass
    # explicit values so the file is bit-identical across versions.
    encoding = "PCM_F" if bits_per_sample == 32 else "PCM_S"

    fmt = (format or "wav").lower()
    if torchaudio is None:
        # torchaudio never loaded (missing TorchCodec libraries or a broken
        # wheel). The tensor is already normalised above, so hand it straight
        # to libsndfile.
        if fmt == "wav":
            subtype = "FLOAT" if bits_per_sample == 32 else ("PCM_24" if bits_per_sample == 24 else "PCM_16")
        elif fmt == "flac":
            subtype = "PCM_24" if bits_per_sample == 24 else "PCM_16"
        elif fmt == "ogg":
            subtype = "VORBIS"
        elif fmt == "mp3":
            subtype = "MPEG_LAYER_III"
        else:
            subtype = "PCM_16"
        try:
            _safe_soundfile_write(
                path_or_buf, tensor.t().contiguous().numpy(), sample_rate,
                subtype=subtype, format=fmt.upper(),
            )
        except Exception as e:
            raise _describe_write_failure(e, path_or_buf) from e
        return
    try:
        _ensure_audio_parent(path_or_buf)
        if fmt == "wav":
            torchaudio.save(
                path_or_buf,
                tensor,
                sample_rate,
                format=fmt,
                encoding=encoding,
                bits_per_sample=bits_per_sample,
            )
        elif fmt == "ogg":
            # libvorbis only accepts float planar samples, not PCM_S (s16).
            torchaudio.save(path_or_buf, tensor, sample_rate, format=fmt)
        else:
            # FLAC accepts encoding + bits_per_sample; mp3 ignores
            # them on newer torchaudio but older versions raise. Try
            # with kwargs first, then without them for compatibility.
            try:
                torchaudio.save(
                    path_or_buf,
                    tensor,
                    sample_rate,
                    format=fmt,
                    encoding=encoding,
                    bits_per_sample=bits_per_sample,
                )
            except (TypeError, RuntimeError, ValueError) as e:
                # If the buffer was partially written before the error,
                # rewind it so the retry starts at byte 0. (Path inputs
                # are overwritten by torchaudio.save.)
                if hasattr(path_or_buf, "seek") and hasattr(path_or_buf, "truncate"):
                    try:
                        path_or_buf.seek(0)
                        path_or_buf.truncate(0)
                    except (OSError, io.UnsupportedOperation):
                        pass
                logger.debug(
                    "torchaudio.save(format=%s) rejected encoding kwargs (%s), "
                    "retrying without explicit encoding",
                    fmt, e,
                )
                torchaudio.save(path_or_buf, tensor, sample_rate, format=fmt)
    except (ImportError, RuntimeError) as e:
        # Only a TorchCodec loading problem is worth a second route; any other
        # RuntimeError is a genuine write failure.
        if isinstance(e, RuntimeError) and "could not load libtorchcodec" not in str(e).lower():
            raise _describe_write_failure(e, path_or_buf) from e
        # torchaudio >= 2.9 sends save() through TorchCodec, which needs the
        # FFmpeg shared libraries (unavoidable on arm64 CUDA hosts). libsndfile
        # can write the same containers without them.
        logger.warning(
            "torchaudio.save needs TorchCodec / FFmpeg shared libraries (%s); "
            "writing through soundfile instead", e,
        )
        if hasattr(path_or_buf, "seek") and hasattr(path_or_buf, "truncate"):
            try:
                path_or_buf.seek(0)
                path_or_buf.truncate(0)
            except (OSError, io.UnsupportedOperation):
                pass  # best effort: a half-written buffer would corrupt the output
        if fmt == "wav":
            subtype = "FLOAT" if bits_per_sample == 32 else "PCM_16"
        elif fmt == "ogg":
            subtype = "VORBIS"
        elif fmt == "mp3":
            subtype = "MPEG_LAYER_III"
        else:
            subtype = "PCM_16"
        try:
            _safe_soundfile_write(
                path_or_buf, tensor.t().contiguous().numpy(), sample_rate,
                subtype=subtype, format=fmt.upper(),
            )
        except Exception as e2:
            raise _describe_write_failure(e2, path_or_buf) from e2
    except Exception as e:
        # #1221: libsndfile reports OS-level write failures as a bare
        # "LibsndfileError: System error." — no path, no errno, nothing the
        # user can act on, and it fell through generation.py's classifier to
        # "an error VoiceStudio doesn't recognize". Name the target and what we
        # can observe about it (exists / writable / free space) so the message
        # points at the actual problem: a full disk, a read-only or
        # antivirus-locked output folder, or a removed drive.
        raise _describe_write_failure(e, path_or_buf) from e


#: Stable, language-independent marker prefixed onto every enriched audio-write
#: failure. ``core.failure.classify`` matches on THIS rather than on generic
#: wording like "error opening", which also appears when a model, archive or
#: config file fails to open and would hand those failures the audio remedy.
AUDIO_WRITE_FAILED_MARKER = "Writing the audio file failed"


def _describe_write_failure(e: Exception, path_or_buf: PathOrBuf) -> Exception:
    """``e`` re-raised as a RuntimeError that names the write target, or ``e``
    itself when there is nothing to add.

    The type is deliberately NOT preserved: ``LibsndfileError.__init__`` takes
    an integer libsndfile code, so ``type(e)(message)`` builds an exception
    whose ``str()`` raises. Every caller of ``_safe_torchaudio_save`` catches
    broadly, and the original stays reachable as ``__cause__``.

    Best-effort — a failure to diagnose must never replace the real error."""
    try:
        if not isinstance(path_or_buf, (str, os.PathLike)):
            return e  # in-memory buffer: nothing to inspect
        path = os.fspath(path_or_buf)
        if getattr(e, "filename", None) or path in str(e):
            return e  # already self-describing
        directory = os.path.dirname(os.path.abspath(path)) or "."
        facts = []
        if not os.path.isdir(directory):
            facts.append("the folder does not exist")
        else:
            if not os.access(directory, os.W_OK):
                facts.append("the folder is not writable")
            try:
                free_mb = shutil.disk_usage(directory).free / (1024 ** 2)
                facts.append(f"{free_mb:,.0f} MB free on its drive")
            except OSError:
                facts.append("free space could not be read")
        return RuntimeError(
            f"{AUDIO_WRITE_FAILED_MARKER}: {type(e).__name__}: {e} — target "
            f"{path} ({'; '.join(facts)}). An audio write failing at the OS "
            f"level is usually a full drive, a read-only or removed folder, or "
            f"antivirus/OneDrive locking the file; add a VoiceStudio exclusion "
            f"if you use one."
        )
    except Exception:
        return e


def _safe_soundfile_write(
    path: PathOrBuf,
    samples: Any,
    sample_rate: int,
    *,
    subtype: str = "PCM_16",
    format: str | None = None,
) -> None:
    """Audited ``soundfile.write``: refuses empty input, sanitises dtype and range.

    ``samples`` is soundfile-shaped: ``(samples,)`` or ``(samples, channels)``
    (the transpose of torchaudio's layout). ``format`` names the container
    (``"WAV"``, ``"FLAC"``, ``"OGG"``, ``"MP3"``); ``None`` infers it from the
    file extension, which only works for paths, so buffers must pass it.
    """
    import soundfile as sf

    if not isinstance(samples, np.ndarray):
        samples = np.asarray(samples)
    if samples.size == 0:
        raise ValueError(
            "_safe_soundfile_write refuses to write an empty array — a "
            "zero-length file is the silent-corruption mode of #48."
        )
    if samples.dtype not in (np.float32, np.float64, np.int16, np.int32):
        samples = samples.astype(np.float32)
    samples = np.ascontiguousarray(samples)
    if not samples.flags.writeable:
        samples = samples.copy()
    if samples.dtype.kind == "f":
        np.clip(samples, -1.0, 1.0, out=samples)
    _ensure_audio_parent(path)
    sf.write(path, samples, sample_rate, subtype=subtype, format=format)


def atomic_save_wav(
    target_path: str,
    audio: torch.Tensor,
    sample_rate: int,
    *,
    durable: bool = False,
    **kwargs: Any,
) -> None:
    """Write a WAV to ``target_path`` atomically.

    Implementation: write to a sibling temp file in the same directory, then
    ``os.replace()`` into place. Cross-filesystem renames are *not* atomic
    on POSIX, so the temp file must live next to the target — that is why
    we use ``dir=target_dir`` instead of the system temp dir.

    The actual encode delegates to ``_safe_torchaudio_save`` so the file
    that ends up at ``target_path`` carries both guarantees: atomic
    publication AND audited tensor normalization.

    Args:
        target_path: Final destination. Missing parent directories are recreated.
        audio: ``(channels, samples)`` or ``(samples,)`` tensor.
        sample_rate: WAV sample rate in Hz.
        durable: Also survive a power loss — flush the data before the rename
            and the directory entry after it (``core.durable_io``). Costs a
            disk flush per file, so it is for files that are expensive to
            recreate (longform chapter/segment cache, #2279), not every write.
        **kwargs: Forwarded to ``_safe_torchaudio_save`` (``format``,
            ``bits_per_sample``). Legacy callers that pass other kwargs
            are tolerated for back-compat.

    Raises:
        Whatever ``_safe_torchaudio_save`` raises. The temp file is
        unlinked on failure so we do not leak ``.tmp`` files in
        ``DUB_DIR``.
    """
    _ensure_audio_parent(target_path)
    target_dir = os.path.dirname(target_path) or "."
    target_base = os.path.basename(target_path)
    # The temp file must end in ``.wav`` even though it is conceptually a
    # ``.tmp`` file. torchaudio.save infers the output format from the path
    # suffix and *ignores* the ``format=`` kwarg with the soundfile backend
    # — a ``.tmp`` suffix raises ``ValueError: Unsupported format: tmp``.
    # The leading dot + ``target_base`` prefix still marks the file as
    # transient and groups it next to its target in directory listings.
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{target_base}.",
        suffix=".wav",
        dir=target_dir,
    )
    os.close(fd)  # torchaudio reopens by path; we just needed a unique name.
    try:
        # Filter to kwargs _safe_torchaudio_save accepts; drop anything
        # legacy callers might have passed (e.g. ``encoding=``) so we
        # don't double-pass.
        safe_kwargs: dict[str, Any] = {}
        if "format" in kwargs:
            safe_kwargs["format"] = kwargs["format"]
        if "bits_per_sample" in kwargs:
            safe_kwargs["bits_per_sample"] = kwargs["bits_per_sample"]
        _safe_torchaudio_save(tmp_path, audio, sample_rate, **safe_kwargs)
        if durable:
            from core.durable_io import flush_file
            flush_file(tmp_path)
        os.replace(tmp_path, target_path)
        if durable:
            from core.durable_io import flush_dir
            flush_dir(target_dir)
    except BaseException:
        # BaseException so we clean up on KeyboardInterrupt + SystemExit too.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
