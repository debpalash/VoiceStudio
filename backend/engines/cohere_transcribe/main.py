"""Cohere Transcribe 2 Nano ASR sidecar (issue #4814).

Runs CohereLabs/cohere-transcribe-2.0-nano in the engine's own venv; its
transformers>=5.27 conflicts with the app's pinned 5.15.1, so this file imports
nothing from the app. Launched as ``<engine venv python> main.py`` by
CohereTranscribeBackend (services/subprocess_asr.py).

The weights come from the normal Model Catalogue snapshot: the parent resolves
the installed snapshot directory and hands it over through
OMNIVOICE_COHERE_MODEL_PATH in the spawn env. This process never downloads.

Wire protocol: identical to the other ASR sidecars
(engines/_asr_sidecar/main.py):

    on start          → {"op":"ready","engine":"cohere-transcribe"}
    {"op":"ping"}     → {"op":"pong"}
    {"op":"transcribe","audio_path":...,"word_timestamps":bool}
                      → {"op":"segments","result":{"segments":[...],"language":...}}
    {"op":"shutdown"} → exit 0
    error             → {"op":"error","message":...}

torch/transformers import lazily inside transcribe so the ready handshake fits
the spawn timeout.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import traceback

MAX_FRAME_BYTES = 64 * 1024 * 1024  # mirrors services/subprocess_backend.py

#: Local snapshot directory of the installed weights, set by the parent at spawn.
MODEL_PATH_ENV = "OMNIVOICE_COHERE_MODEL_PATH"
#: Compute family the parent resolved with its own device choice; an explicit
#: "cpu"/"cuda"/"mps" wins, anything else lets this process probe its own host.
DEVICE_ENV = "OMNIVOICE_COHERE_DEVICE"

_LOADED: tuple | None = None


def _send(stream, obj):
    """Write one flushed JSON frame to the dedicated protocol stream."""
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack("!I", len(body)))
    stream.write(body)
    stream.flush()


def _recv(stream):
    """Read one bounded request frame or return None at clean EOF."""
    header = stream.read(4)
    if len(header) < 4:
        return None
    (n,) = struct.unpack("!I", header)
    if n > MAX_FRAME_BYTES:
        raise IOError(f"frame too large: {n}")
    body = bytearray()
    while len(body) < n:
        chunk = stream.read(n - len(body))
        if not chunk:
            raise IOError("short read")
        body.extend(chunk)
    return json.loads(bytes(body).decode("utf-8"))


def _pick_device(env_value, torch):
    """Resolve (device, dtype): CUDA/MPS take float16, CPU float32. The parent's
    env override wins; without a known family this process probes its own host.
    """
    if env_value == "cpu":
        return "cpu", torch.float32
    if env_value in ("cuda", "mps"):
        return env_value, torch.float16
    if torch.cuda.is_available():
        return "cuda", torch.float16
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps", torch.float16
    return "cpu", torch.float32


def _load():
    """Load the model once."""
    global _LOADED
    if _LOADED is not None:
        return _LOADED
    source = os.environ.get(MODEL_PATH_ENV)
    if source is None:
        # A Hub load would follow main, which the app pins away
        # (services/hf_revisions.py, #2583); only the parent-resolved
        # snapshot is allowed, so the frame fails instead.
        raise RuntimeError(
            f"{MODEL_PATH_ENV} is not set: no installed snapshot of the "
            "selected Cohere Transcribe model to load; this sidecar never "
            "downloads it from the Hub."
        )
    import torch
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

    processor = AutoProcessor.from_pretrained(source)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(source)
    device, dtype = _pick_device(os.environ.get(DEVICE_ENV), torch)
    model = model.to(device=device, dtype=dtype)
    model.eval()
    _LOADED = (processor, model)
    return _LOADED


def _transcribe(audio_path, word_timestamps, language, decode_options=None):
    """Decode one frame. ``language=None`` lets the model detect it; the API
    does not surface the detected code, so the reply names only what was asked.
    """
    processor, model = _load()
    import torch

    inputs = processor.apply_transcription_request(audio_path, language=language)
    inputs = inputs.to(model.device, dtype=model.dtype)
    # Of the frame's whisper-family decode options only beam_size maps: the
    # model card decodes greedily unless generate gets num_beams. The rest
    # (best_of, initial_prompt, temperature, task) have no Cohere counterpart;
    # transcript style would be transcript_mode, which no caller maps yet.
    beam_size = int((decode_options or {}).get("beam_size") or 1)
    gen_kwargs = {"num_beams": beam_size} if beam_size > 1 else {}
    with torch.inference_mode():
        if word_timestamps:
            outputs = model.generate(
                **inputs, return_alignment_logits=True, **gen_kwargs
            )
        else:
            outputs = model.generate(**inputs, **gen_kwargs)
        sequences = getattr(outputs, "sequences", outputs)
        # audio_chunk_index makes both calls aggregate the chunks of long
        # audio themselves: one joined text per audio, word times shifted by
        # each chunk's start (the processor's documented path).
        chunk_index = inputs["audio_chunk_index"]
        texts = processor.decode(
            sequences, skip_special_tokens=True, audio_chunk_index=chunk_index
        )
        if isinstance(texts, str):
            texts = [texts]
        if not word_timestamps:
            return {"segments": [{"text": text} for text in texts], "language": language}
        aligned = processor.align_word_timestamps(
            texts, outputs.alignment_logits, inputs["attention_mask"],
            language=language, audio_chunk_index=chunk_index,
        )
        if isinstance(aligned, dict):
            aligned = [aligned]
        segments = []
        for row in aligned:
            words = [
                {"text": word["text"], "start": word["timestamp"][0],
                 "end": word["timestamp"][1]}
                for word in (row.get("chunks") or [])
            ]
            segment = {"text": row.get("text") or ""}
            if words:
                segment["start"] = words[0]["start"]
                segment["end"] = words[-1]["end"]
                segment["words"] = words
            error = row.get("alignment_error")
            if error:
                segment["alignment_error"] = error
            segments.append(segment)
    return {"segments": segments, "language": language}


def main() -> int:
    """Serve ASR requests while keeping native stdout outside protocol frames."""
    stdin = sys.stdin.buffer
    # Frames go down a PRIVATE fd and fd 1 is pointed at stderr, as in
    # engines/_asr_sidecar/main.py: torch and transformers print freely to
    # fd 1, and interleaved log bytes would be read as a length prefix.
    _frame_fd = os.dup(1)
    os.dup2(2, 1)
    stdout = os.fdopen(_frame_fd, "wb")
    _send(stdout, {"op": "ready", "engine": "cohere-transcribe"})
    while True:
        try:
            msg = _recv(stdin)
        except Exception as exc:
            _send(stdout, {"op": "error", "stage": "recv", "message": f"{type(exc).__name__}: {exc}"})
            return 1
        if msg is None:
            return 0
        op = msg.get("op")
        try:
            if op == "ping":
                _send(stdout, {"op": "pong"})
            elif op == "transcribe":
                language = (msg.get("request_options") or {}).get("language")
                result = _transcribe(
                    msg.get("audio_path"), bool(msg.get("word_timestamps", True)),
                    language, msg.get("decode_options"),
                )
                _send(stdout, {"op": "segments", "result": result})
            elif op == "shutdown":
                return 0
            else:
                _send(stdout, {"op": "error", "stage": "dispatch", "message": f"unknown op: {op!r}"})
        except Exception as exc:
            _send(stdout, {
                "op": "error", "stage": "handler",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            })


if __name__ == "__main__":
    sys.exit(main())
