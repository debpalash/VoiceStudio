#!/usr/bin/env python3
# Copyright    2026  Xiaomi Corp.        (authors:  Han Zhu)
#
# See ../../LICENSE for clarification regarding multiple authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Audio I/O and processing utilities.

Provides functions for loading, resampling, silence removal, chunking,
cross-fading, and format conversion. Used by ``OmniVoice.generate()`` during
inference post-processing.
"""

import logging
import math
import os
from typing import Optional

import numpy as np
import torch
import torchaudio
from pydub import AudioSegment
from pydub.silence import detect_leading_silence, detect_nonsilent, split_on_silence

logger = logging.getLogger(__name__)

# Machine-readable marker prefixed to the "reference clip has no usable audio"
# ValueError so UI layers can recognize the class and show localized guidance
# instead of the raw English detail (issue #1188). The frontend matches this
# exact string (frontend/src/utils/errorToast.jsx) — change both or neither.
CLONE_REF_UNUSABLE_MARKER = "[clone_ref_unusable]"
CLONE_REF_TOO_LONG_MARKER = "[clone_ref_too_long]"
CLONE_REF_NO_SPEECH_MARKER = "[clone_ref_no_speech]"

# Reference-length policy (#1578, #2281). A transcript is aligned against the
# whole clip, so a clip paired with one is used as-is only up to
# CLONE_REF_TEXT_MAX_SECONDS. Without a transcript, a longer clip is split into
# CLONE_REF_WINDOW_SECONDS windows (at most CLONE_REF_MAX_WINDOWS of them) and
# the passage with the most detected speech is cloned. Backends advertise the
# first value as OmniVoice's max_ref_seconds, so the UI states the real limit.
CLONE_REF_TEXT_MAX_SECONDS = 20.0
CLONE_REF_WINDOW_SECONDS = 15.0
CLONE_REF_MAX_WINDOWS = 5
# The selected passage's edges are pulled inward to a pause within this span,
# so it neither starts nor ends mid-word.
CLONE_REF_EDGE_SEARCH_SECONDS = 1.5


def trim_passage_to_pauses(
    wav: torch.Tensor,
    sample_rate: int,
    search_seconds: float = CLONE_REF_EDGE_SEARCH_SECONDS,
    frame_seconds: float = 0.05,
    pause_ratio: float = 0.05,
) -> torch.Tensor:
    """Shrink a (C, T) passage so both edges fall in a pause.

    Fixed-length windows are cut at arbitrary times, so a selected passage can
    end mid-word: its transcript then ends in a fragment the audio does not
    match, and the clone opens its output by finishing that fragment. Each
    edge moves inward to the quietest frame within ``search_seconds`` — but
    only when that frame is a real pause (energy under ``pause_ratio`` of the
    passage's median frame); otherwise the edge stays. Never lengthens.
    """
    frame = max(1, int(frame_seconds * sample_rate))
    n = wav.size(-1) // frame
    span = int(search_seconds * sample_rate) // frame
    if n < 2 * span + 2:
        return wav
    energy = wav[:, : n * frame].abs().amax(dim=0).float().square()
    frames = energy.reshape(n, frame).mean(dim=1)
    floor = float(frames.median()) * pause_ratio

    def quietest(lo: int, hi: int):
        k = lo + int(frames[lo:hi].argmin())
        return k if float(frames[k]) < floor else None

    head = quietest(0, span)
    tail = quietest(n - span, n)
    if head is None and tail is None:
        return wav
    start = head * frame + frame // 2 if head is not None else 0
    end = tail * frame + frame // 2 if tail is not None else wav.size(-1)
    return wav[:, start:end]


def format_reference_duration(duration_s: float) -> str:
    """Show sub-second differences down to one sample at supported sample rates."""
    return str(round(float(duration_s), 6))


class ExpectedInputError(ValueError):
    """A ``ValueError`` that tells the user how to fix their input.

    Behaves as a plain ``ValueError`` everywhere; automatic failure reporting
    reads the flag and does not count it as a fault.
    """

    diagnostic_expected = True


def clone_ref_transcript_too_long_message(duration_s: float) -> str:
    """The actionable error for a supplied transcript on an over-long clip."""
    return (
        f"{CLONE_REF_TOO_LONG_MARKER} Reference audio is {format_reference_duration(duration_s)} "
        f"seconds long; supplied transcripts support at most "
        f"{CLONE_REF_TEXT_MAX_SECONDS:.0f} seconds. Trim both the audio and "
        "transcript to the same 3-10 second passage, or omit the transcript "
        "so VoiceStudio can pick and transcribe the best passage automatically."
    )


# Host-RAM cost of encoding a reference with the Higgs audio tokenizer on the
# CPU (#3340). Measured fresh-process peak RSS growth, inference mode, 24 kHz:
# 5 s -> 1.06 GB, 10 s -> 1.36 GB, 20 s -> 2.17 GB, i.e. a fixed working set
# plus a per-second term. The DAC acoustic encoder runs its first blocks at the
# full sample rate, so the cost is linear in clip length.
REF_ENCODE_BASE_BYTES = 750 * 1024 ** 2
REF_ENCODE_BYTES_PER_SECOND = 72 * 1024 ** 2
# Set to 1 to skip the pre-encode memory check (e.g. a host whose memory
# probe under-reports what it can actually allocate).
REF_ENCODE_MEMORY_CHECK_ENV = "OMNIVOICE_SKIP_REF_MEMORY_CHECK"


class ReferenceEncodeMemoryError(MemoryError):
    """The reference cannot be encoded in the memory this host has free.

    A ``MemoryError`` so every layer that recognizes host-RAM exhaustion (the
    failure classifier's HOST_MEMORY_EXHAUSTED remedy, the clone-prompt cache's
    no-retry rule) treats it as exactly that.
    """


def reference_encode_bytes(duration_s: float) -> int:
    """Estimated peak host RAM needed to encode a ``duration_s`` reference."""
    return int(REF_ENCODE_BASE_BYTES + max(0.0, duration_s) * REF_ENCODE_BYTES_PER_SECOND)


def _allocatable_bytes() -> Optional[int]:
    """Free physical RAM plus free swap/page file, or None when unknown."""
    try:
        import psutil

        free = int(psutil.virtual_memory().available)
        try:
            free += int(psutil.swap_memory().free)
        except Exception:  # noqa: BLE001 — swap unknown: physical RAM alone
            pass
        return free
    except Exception:  # noqa: BLE001 — no probe: never block on a guess
        return None


def check_reference_encode_memory(duration_s: float, device_type: str, probe=_allocatable_bytes) -> None:
    """Refuse a CPU reference encode that cannot fit, before it starts (#3340).

    On a CPU-only host the encode allocates from system RAM, and running out
    there is not reliably a Python exception: on Windows the backend died with
    an access violation inside the DAC encoder's activation, taking every
    in-flight job with it. Refusing up front turns that into an actionable
    error the user can recover from.

    The budget is free RAM **plus free swap**, so the check only refuses when
    the encode cannot fit even with paging. It never refuses on a guess: no
    probe, a non-CPU device, or the opt-out env var all skip it. One garbage
    collection is tried before refusing, since the freed Python objects may be
    exactly the room the encode needs.
    """
    if device_type != "cpu" or os.environ.get(REF_ENCODE_MEMORY_CHECK_ENV) == "1":
        return
    need = reference_encode_bytes(duration_s)
    free = probe()
    if free is None or free >= need:
        return
    import gc

    gc.collect()
    free = probe()
    if free is None or free >= need:
        return
    gib = 1024 ** 3
    raise ReferenceEncodeMemoryError(
        f"Not enough free memory to prepare this {duration_s:.0f}-second voice "
        f"reference on the CPU (needs about {need / gib:.1f} GB, "
        f"{free / gib:.1f} GB free). Use a shorter reference clip (3-10 "
        "seconds) or close other memory-heavy apps, then try again."
    )


def load_audio(audio_path: str, sampling_rate: int):
    """
    Load the waveform with torchaudio and resampling if needed.

    Parameters:
        audio_path: path of the audio.
        sampling_rate: target sampling rate.

    Returns:
        Loaded prompt waveform with target sampling rate,
        PyTorch tensor of shape (1, T)
    """
    try:
        waveform, prompt_sampling_rate = torchaudio.load(
            audio_path, backend="soundfile"
        )
    except (ImportError, RuntimeError, OSError):
        # torchaudio >= 2.9 sends load() through TorchCodec, which raises
        # ImportError when the FFmpeg shared libraries are absent (and ignores
        # backend="soundfile"). read_audio decodes WAV/FLAC/OGG (including
        # 32-bit float WAV) with soundfile, so those need no FFmpeg at all;
        # only other containers go through pydub and the ffmpeg binary.
        waveform, prompt_sampling_rate = read_audio(audio_path)

    if prompt_sampling_rate != sampling_rate:
        waveform = torchaudio.functional.resample(
            waveform,
            orig_freq=prompt_sampling_rate,
            new_freq=sampling_rate,
        )
    if waveform.shape[0] > 1:
        waveform = torch.mean(waveform, dim=0, keepdim=True)

    return waveform


def read_audio(source) -> "tuple[torch.Tensor, int]":
    """Read audio as a channels-first float32 tensor, without TorchCodec.

    torchaudio >= 2.9 decodes only through TorchCodec (FFmpeg shared
    libraries), which VoiceStudio does not install. soundfile covers WAV, FLAC
    and OGG; anything else (MP3 on old libsndfile, M4A) goes through pydub and
    the ffmpeg binary.
    """
    import soundfile as sf

    try:
        samples, rate = sf.read(source, dtype="float32", always_2d=True)
        return torch.from_numpy(samples.T.copy()), int(rate)
    except RuntimeError:  # soundfile.LibsndfileError: a container libsndfile cannot decode
        if hasattr(source, "seek"):
            source.seek(0)
        aseg = AudioSegment.from_file(source)
        return audiosegment_to_tensor(aseg), aseg.frame_rate


_SAVE_SUBTYPES = {8: "PCM_U8", 16: "PCM_16", 24: "PCM_24", 32: "PCM_32"}


def save_audio(target, waveform: torch.Tensor, sample_rate: int, format: Optional[str] = None,
               bits_per_sample: Optional[int] = None) -> None:
    """Write a channels-first tensor with soundfile (no TorchCodec needed).

    Matches ``torchaudio.save`` defaults: float tensors become 32-bit float WAV
    unless ``bits_per_sample`` asks for integer PCM. ``format`` defaults to the
    file extension, or WAV for buffers.
    """
    import soundfile as sf

    data = waveform.detach().cpu()
    if data.ndim == 1:
        data = data.unsqueeze(0)
    suffix = os.path.splitext(os.fspath(target))[1].lstrip(".") if isinstance(target, (str, os.PathLike)) else ""
    fmt = (format or suffix or "wav").upper()
    if bits_per_sample in _SAVE_SUBTYPES:
        subtype = _SAVE_SUBTYPES[bits_per_sample]
    elif fmt == "WAV" and data.is_floating_point():
        subtype = "FLOAT"
    else:
        subtype = None  # soundfile's default for the container (PCM_16 FLAC, Vorbis OGG)
    if data.is_floating_point():
        data = data.float()
    sf.write(target, data.numpy().T, int(sample_rate), subtype=subtype, format=fmt)


def remove_silence(
    audio: torch.Tensor,
    sampling_rate: int,
    mid_sil: int = 300,
    lead_sil: int = 100,
    trail_sil: int = 300,
    silence_thresh: float = -50,
):
    """
    Remove middle silences longer than mid_sil ms, and edge silences longer than edge_sil ms

    Parameters:
        audio: PyTorch tensor with shape (C, T).
        sampling_rate: sampling rate of the audio.
        mid_sil: the duration of silences in the middle of audio to be removed in ms.
            if mid_sil <= 0, no middle silence will be removed.
        edge_sil: the duration of silences in the edge of audio to be removed in ms.
        trail_sil: the duration of added trailing silence in ms.
        silence_thresh: dBFS level below which a window counts as silence.
            The historical hardcoded value (-50) is the default; gentler
            (more negative) values keep quieter audio.

    Returns:
        PyTorch tensor with shape (C, T), where C is number of channels
            and T is number of audio samples
    """
    # Load audio file
    wave = tensor_to_audiosegment(audio, sampling_rate)

    if mid_sil > 0:
        # Split audio using silences longer than mid_sil
        non_silent_segs = split_on_silence(
            wave,
            min_silence_len=mid_sil,
            silence_thresh=silence_thresh,
            keep_silence=mid_sil,
            seek_step=10,
        )

        # Concatenate all non-silent segments
        wave = AudioSegment.silent(duration=0)
        for seg in non_silent_segs:
            wave += seg

    # Remove silence longer than 0.1 seconds in the begining and ending of wave
    wave = remove_silence_edges(wave, lead_sil, trail_sil, silence_thresh)

    # Convert to PyTorch tensor
    return audiosegment_to_tensor(wave)


def remove_silence_safe(
    audio: torch.Tensor,
    sampling_rate: int,
    mid_sil: int = 300,
    lead_sil: int = 100,
    trail_sil: int = 300,
    silence_threshs: tuple = (-50.0, -60.0, -70.0),
    min_keep_s: float = 0.5,
):
    """Silence removal that can never consume the whole recording (issue #1188).

    :func:`remove_silence` detects speech against a fixed dBFS threshold. A
    quiet-but-real recording — laptop mic far from the speaker, low input
    gain — can sit entirely below that threshold and be removed wholesale,
    leaving an empty clip and a dead-end error downstream ("Reference audio is
    empty after silence removal").

    Retry ladder: try the standard threshold first, then progressively gentler
    ones; accept the first result that keeps at least ``min_keep_s`` of audio
    (or the full clip, when the input is already shorter than that). If every
    rung still consumes (nearly) everything, skip trimming and return the input
    unchanged — an untrimmed real recording always beats an empty one.

    Same signature/semantics as :func:`remove_silence` otherwise; drop-in.
    """
    total = audio.size(-1)
    if total == 0:
        return audio
    floor = max(1, min(int(min_keep_s * sampling_rate), total))
    for thresh in silence_threshs:
        trimmed = remove_silence(
            audio, sampling_rate, mid_sil, lead_sil, trail_sil,
            silence_thresh=thresh,
        )
        if trimmed.size(-1) >= floor:
            if thresh != silence_threshs[0]:
                logger.info(
                    "Silence removal at %g dBFS would have removed nearly the "
                    "whole clip (quiet recording); recovered with the gentler "
                    "%g dBFS threshold.",
                    silence_threshs[0], thresh,
                )
            return trimmed
    logger.warning(
        "Silence removal would have removed (nearly) the whole clip at every "
        "threshold %s — the recording is very quiet. Skipping silence "
        "removal and using the audio as-is.",
        silence_threshs,
    )
    return audio


def validate_clone_reference(ref_wav: torch.Tensor, ref_rms: float) -> None:
    """Raise an actionable error when a voice-clone reference clip has no
    usable audio at all (issue #1188).

    Quiet-but-real clips are handled upstream by :func:`remove_silence_safe`
    (gentler thresholds, then no trimming), so the only clips that reach a
    hard failure are genuinely empty ones: zero samples, pure digital
    silence, or non-finite garbage (NaN/inf samples make the RMS non-finite).
    The message carries :data:`CLONE_REF_UNUSABLE_MARKER` so the UI can show
    localized guidance, and tells API callers the concrete fix directly.
    """
    if ref_wav.size(-1) == 0 or not math.isfinite(ref_rms) or ref_rms <= 0.0:
        raise ExpectedInputError(
            f"{CLONE_REF_UNUSABLE_MARKER} Reference audio has no usable "
            "sound — the clip is empty or completely silent, so there is no "
            "voice to clone. Record again closer to the microphone (check "
            "that the correct input device is selected and its level moves "
            "while you speak), or choose a different reference clip."
        )


def remove_silence_edges(
    audio: AudioSegment,
    lead_sil: int = 100,
    trail_sil: int = 300,
    silence_threshold: float = -50,
):
    """
    Remove edge silences longer than `keep_silence` ms.

    Parameters:
        audio: an AudioSegment object.
        keep_silence: kept silence in the edge.
        only_edge: If true, only remove edge silences.
        silence_threshold: the threshold of silence.

    Returns:
        An AudioSegment object
    """
    # Remove heading silence
    start_idx = detect_leading_silence(audio, silence_threshold=silence_threshold)
    start_idx = max(0, start_idx - lead_sil)
    audio = audio[start_idx:]

    # Remove trailing silence
    audio = audio.reverse()
    start_idx = detect_leading_silence(audio, silence_threshold=silence_threshold)
    start_idx = max(0, start_idx - trail_sil)
    audio = audio[start_idx:]
    audio = audio.reverse()

    return audio


def audiosegment_to_tensor(aseg):
    """
    Convert a pydub.AudioSegment to PyTorch audio tensor
    """
    audio_data = np.array(aseg.get_array_of_samples())

    # Convert to float32 and normalize to [-1, 1] range
    audio_data = audio_data.astype(np.float32) / aseg.max_possible_amplitude

    # Handle channels
    if aseg.channels == 1:
        # Mono channel: add channel dimension (T) -> (1, T)
        tensor_data = torch.from_numpy(audio_data).unsqueeze(0)
    else:
        # Multi-channel: reshape to (C, T)
        tensor_data = torch.from_numpy(audio_data.reshape(-1, aseg.channels).T)

    return tensor_data


def tensor_to_audiosegment(tensor, sample_rate):
    """
    Convert a PyTorch audio tensor to pydub.AudioSegment

    Parameters:
        tensor: Tensor with shape (C, T), where C is the number of channels
            and T is the time steps
        sample_rate: Audio sample rate
    """
    # Convert tensor to numpy array
    assert isinstance(tensor, torch.Tensor)
    audio_np = tensor.cpu().numpy()

    # Convert to int16 type (common format for pydub)
    # Assumes tensor values are in [-1, 1] range as floating point
    audio_np = (audio_np * 32768.0).clip(-32768, 32767).astype(np.int16)

    # Convert to byte stream
    # For multi-channel audio, pydub requires interleaved format
    # (e.g., left-right-left-right)
    if audio_np.shape[0] > 1:
        # Convert to interleaved format
        audio_np = audio_np.transpose(1, 0).flatten()
    audio_bytes = audio_np.tobytes()

    # Create AudioSegment
    audio_segment = AudioSegment(
        data=audio_bytes,
        sample_width=2,
        frame_rate=sample_rate,
        channels=tensor.shape[0],
    )

    return audio_segment


def fade_and_pad_audio(
    audio: torch.Tensor,
    pad_duration: float = 0.1,
    fade_duration: float = 0.1,
    sample_rate: int = 24000,
    fade_in_duration: float = 0.015,
) -> torch.Tensor:
    """
    Applies a smooth fade-in and fade-out to the audio, and then pads both sides
    with pure silence to prevent abrupt starts and ends (clicks/pops).

    Args:
        audio: PyTorch tensor of shape (C, T) containing audio data.
        pad_duration: Duration of pure silence to add to each end (in seconds).
        fade_duration: Duration of the fade-out curve (in seconds).
        sample_rate: Audio sampling rate.
        fade_in_duration: Duration of the fade-in curve (in seconds). Only long
            enough to avoid a click: speech can start within 30 ms of the take,
            and a longer ramp swallows its first sound (#4630).

    Returns:
        Processed sequence tensor with shape (C, T_new)
    """
    if audio.shape[-1] == 0:
        return audio

    fade_in_samples = int(fade_in_duration * sample_rate)
    fade_samples = int(fade_duration * sample_rate)
    pad_samples = int(pad_duration * sample_rate)

    processed = audio.clone()
    half = processed.shape[-1] // 2

    k = min(fade_in_samples, half)
    if k > 0:
        fade_in = torch.linspace(
            0, 1, k, device=processed.device, dtype=processed.dtype
        )[None, :]
        processed[..., :k] = processed[..., :k] * fade_in

    k = min(fade_samples, half)
    if k > 0:
        fade_out = torch.linspace(
            1, 0, k, device=processed.device, dtype=processed.dtype
        )[None, :]
        processed[..., -k:] = processed[..., -k:] * fade_out

    if pad_samples > 0:
        silence = torch.zeros(
            (processed.shape[0], pad_samples),
            dtype=processed.dtype,
            device=processed.device,
        )
        processed = torch.cat([silence, processed, silence], dim=-1)

    return processed


def trim_long_audio(
    audio: torch.Tensor,
    sampling_rate: int,
    max_duration: float = 15.0,
    min_duration: float = 3.0,
    trim_threshold: float = 20.0,
) -> torch.Tensor:
    """Trim audio to <= max_duration by splitting at the largest silence gap.

    Only trims when the audio exceeds *trim_threshold* seconds.

    Args:
        audio: Audio tensor of shape (C, T).
        sampling_rate: Audio sampling rate.
        max_duration: Maximum duration in seconds.
        min_duration: Minimum duration in seconds.
        trim_threshold: Only trim if audio is longer than this (seconds).

    Returns:
        Trimmed audio tensor.
    """
    duration = audio.size(-1) / sampling_rate
    if duration <= trim_threshold:
        return audio

    seg = tensor_to_audiosegment(audio, sampling_rate)
    nonsilent = detect_nonsilent(
        seg, min_silence_len=100, silence_thresh=-40, seek_step=10
    )
    if not nonsilent:
        return audio

    max_ms = int(max_duration * 1000)
    min_ms = int(min_duration * 1000)

    # Walk through speech regions; at each gap pick the latest split <= max_duration
    best_split = 0
    for start, end in nonsilent:
        if start > best_split and start <= max_ms:
            best_split = start
        if end > max_ms:
            break

    if best_split < min_ms:
        best_split = min(max_ms, len(seg))

    trimmed = seg[:best_split]
    return audiosegment_to_tensor(trimmed)


def cross_fade_chunks(
    chunks: list[torch.Tensor],
    sample_rate: int,
    silence_duration: float = 0.3,
) -> torch.Tensor:
    """Concatenate audio chunks with a short silence gap and fade at boundaries.

    Each boundary is structured as: fade-out tail → silence buffer → fade-in head.
    This avoids click artifacts from direct concatenation or overlapping mismatch.

    Args:
        chunks: List of audio tensors, each (C, T).
        sample_rate: Audio sample rate.
        silence_duration: Total silence gap duration in seconds.

    Returns:
        Merged audio tensor (C, T_total).
    """
    if len(chunks) == 1:
        return chunks[0]

    total_n = int(silence_duration * sample_rate)
    fade_n = total_n // 3
    silence_n = fade_n  # middle silent gap
    merged = chunks[0].clone()

    for chunk in chunks[1:]:
        dev, dt = merged.device, merged.dtype
        parts = [merged]

        # Fade out tail of current merged audio
        fout_n = min(fade_n, merged.size(-1))
        if fout_n > 0:
            w_out = torch.linspace(1, 0, fout_n, device=dev, dtype=dt)[None, :]
            parts[-1][..., -fout_n:] = parts[-1][..., -fout_n:] * w_out

        # Silent buffer between chunks
        parts.append(torch.zeros(chunks[0].shape[0], silence_n, device=dev, dtype=dt))

        # Fade in head of next chunk
        fade_in = chunk.clone()
        fin_n = min(fade_n, fade_in.size(-1))
        if fin_n > 0:
            w_in = torch.linspace(0, 1, fin_n, device=dev, dtype=dt)[None, :]
            fade_in[..., :fin_n] = fade_in[..., :fin_n] * w_in

        parts.append(fade_in)
        merged = torch.cat(parts, dim=-1)

    return merged
