"""Cohere Transcribe 2 Nano ASR sidecar (issue #4814).

Runs CohereLabs/cohere-transcribe-2.0-nano in the engine's own venv; its
the engine pins its own transformers build, apart from the app's, so this file imports
nothing from the app. Launched as ``<engine venv python> main.py`` by
CohereTranscribeBackend (services/subprocess_asr.py).

The weights come from the normal Model Catalogue snapshot: the parent resolves
the installed snapshot directory and hands it over through
OMNIVOICE_COHERE_MODEL_PATH in the spawn env. This process never downloads.
The parent also decodes the media with its own FFmpeg, so ``audio_path`` is
always a 16 kHz mono PCM WAV and no decoder library is needed here.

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

#: The model commit this adapter was written and reviewed against. Equal to the
#: registry's runtime_revision (backend/config/model_licenses.json), which pins
#: the download; this file cannot import the app to read it.
MODEL_REVISION = "bb5db01cc62986c11ea68c7e141ca95a262cc35b"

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
    env override names a family from the PARENT's host; this venv's torch may
    not be built for it (CPU-only on Windows AMD), so "cuda"/"mps" are honoured
    only when torch confirms them here and otherwise fall through to the probe.
    An explicit "cpu" is unconditional.
    """
    if env_value == "cpu":
        return "cpu", torch.float32
    if env_value == "cuda" and torch.cuda.is_available():
        return "cuda", torch.float16
    if env_value == "mps" and getattr(
        torch.backends, "mps", None
    ) and torch.backends.mps.is_available():
        return "mps", torch.float16
    if torch.cuda.is_available():
        return "cuda", torch.float16
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps", torch.float16
    return "cpu", torch.float32


# Punctuation that ends a cue; 0.8 s of silence between words does too, and no
# cue runs longer than _MAX_SEGMENT_SECONDS.
_CJK_TERMINALS = "。，！？、…"
_LATIN_TERMINALS = ".,!?:;"
_GAP_SPLIT_SECONDS = 0.8
_MAX_SEGMENT_SECONDS = 10.0


def _is_cjk(char):
    """Han, kana and their punctuation: written without spaces. Hangul is not."""
    return any(low <= char <= high for low, high in (
        ("\u3000", "\u30ff"), ("\u3400", "\u4dbf"), ("\u4e00", "\u9fff"),
        ("\uf900", "\ufaff"), ("\uff00", "\uffef"),
    ))


def _join_words(texts):
    """CJK-aware join, for when the words cannot be located in the transcript."""
    out = ""
    for text in texts:
        if out and text and not (_is_cjk(out[-1]) and _is_cjk(text[0])):
            out += " "
        out += text
    return out


def _locate(words, transcript):
    """Each word's offset in the transcript, or None when any cannot be found."""
    offsets, cursor = [], 0
    for word in words:
        text = word["text"].strip()
        found = transcript.find(text, cursor) if text else -1
        if found < 0:
            return None
        offsets.append(found)
        cursor = found + len(text)
    return offsets


def _spoken_tokens(words, transcript):
    """Words as the transcript writes them, plus each one's offset in it.

    Consumers rebuild text by joining the per-word list with spaces, but the
    aligner's words carry no punctuation and split what is written as one
    ("3.5" comes back as "3" and "5"). Words with no space between them become
    one, except in scripts written without spaces, and each takes the
    punctuation touching it. ``(words, None)`` when they cannot be located.
    """
    offsets = _locate(words, transcript)
    if not offsets:
        return words, offsets
    starts, members = [0], [[words[0]]]
    for i in range(1, len(words)):
        begin, previous = offsets[i], words[i - 1]["text"].strip()
        gap = transcript[offsets[i - 1] + len(previous):begin]
        if any(char.isspace() for char in gap):
            while not transcript[begin - 1].isspace():  # opening quotes and the like
                begin -= 1
        elif not (_is_cjk(previous[-1]) or _is_cjk(transcript[begin])):
            members[-1].append(words[i])
            continue
        starts.append(begin)
        members.append([words[i]])
    tokens = []
    for n, group in enumerate(members):
        end = starts[n + 1] if n + 1 < len(starts) else len(transcript)
        token = {"text": transcript[starts[n]:end].strip()}
        timed = [w for w in group if "start" in w]
        if timed:
            token["start"], token["end"] = timed[0]["start"], timed[-1]["end"]
        tokens.append(token)
    return tokens, starts


def _ends_sentence(piece, following):
    """Whether ``piece`` (a word plus what follows it in the transcript) ends a
    cue. Latin punctuation inside a number ("3.5") does not."""
    stripped = piece.rstrip().rstrip("\"')]»”’」』）")
    if not stripped:
        return False
    if stripped[-1] in _CJK_TERMINALS:
        return True
    if stripped[-1] not in _LATIN_TERMINALS:
        return False
    return piece != piece.rstrip() or not following or _is_cjk(following[0])


def _merge_unaligned(chunks, unaligned):
    """Interleave unaligned words back at their original position.

    ``unaligned_words[*]["index"]`` is the position among chunks and
    unaligned words together (the processor docstring), so walking the
    combined order keeps the transcript in speaking order instead of
    gluing untimed words onto the end. The pinned processor emits
    unaligned words as a trailing suffix, so middle positions are
    contract-defensive; an index that is missing, None, out of range or
    colliding with another (a future 5.x indexing change the >=5.27,<6
    pin permits) rides at the end rather than failing the frame, in
    emission order. Untimed words carry text only here;
    _split_words_into_segments interpolates their bounds.
    """
    def _effective_index(word):
        idx = word.get("index")
        # Anything that is not a non-negative int rides at the tail.
        if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0:
            return float("inf")
        return idx

    pending = sorted(
        enumerate(unaligned or []),
        key=lambda entry: (_effective_index(entry[1]), entry[0]),
    )
    merged = []
    chunk_i = 0
    position = 0
    while chunk_i < len(chunks) or pending:
        due = _effective_index(pending[0][1]) if pending else None
        if (due is not None and due <= position) or chunk_i >= len(chunks):
            # A due index interleaves here (a collided one at position+1,
            # displacing later chunks by one slot); only indices beyond the
            # combined length arrive once the chunks are exhausted.
            merged.append({"text": pending.pop(0)[1]["text"]})
        else:
            merged.append(chunks[chunk_i])
            chunk_i += 1
        position += 1
    return merged


def _interpolate_unaligned(group):
    """Bounds for every untimed word in one speaking-order word group.

    The Whisper contract drops untimed entries, and consumers rebuild the
    transcript from the per-word list (services.segmentation), so an
    unaligned word without bounds vanishes from the rebuilt text even
    though the segment text keeps it. Each untimed word gets a zero-width
    bound at the midpoint between the previous timed word's end and the
    next timed word's start, or at the next timed word's start when no
    timed word precedes it. A word trailing the last timed word lands
    at the last timed end itself. Midpoints of non-negative times are
    never negative and never exceed the neighbouring anchors, so no
    interpolated bound is invented beyond the group's own timing.
    """
    next_start = [None] * len(group)
    upcoming = None
    for i in range(len(group) - 1, -1, -1):
        next_start[i] = upcoming
        if "start" in group[i]:
            upcoming = group[i]["start"]

    words = []
    prev_end = None
    for word, following in zip(group, next_start):
        if "start" in word:
            prev_end = word["end"]
            words.append(word)
            continue
        if following is not None:
            point = following if prev_end is None else (prev_end + following) / 2
        elif prev_end is not None:
            point = prev_end
        else:
            # No timed anchor on either side: the word stays untimed rather
            # than carrying an invented bound (an all-untimed group, which
            # _transcribe never produces for a non-empty chunks list).
            words.append(word)
            continue
        words.append({"text": word["text"], "start": point, "end": point})
    return words


def _split_words_into_segments(words, transcript=""):
    """Split one flat word list into cue-sized segments.

    Dub QC matches cues against segments, so one spanning segment scores every
    cue at full drift. Segment text is the matching slice of ``transcript``, so
    spacing and punctuation stay as the model wrote them (no spaces between
    Chinese or Japanese tokens, and punctuation the aligner leaves untimed is
    kept). Words without timestamps (unaligned) join the group they sit in and
    never trigger a gap split; a group left with no timed words folds into the
    adjacent bounded group, so every emitted segment keeps Whisper-contract
    bounds. Untimed words get interpolated bounds in the per-word list (see
    _interpolate_unaligned): consumers rebuild the transcript from that list.
    """
    words, offsets = _spoken_tokens(words, transcript)
    groups = []  # lists of word indices
    current = []
    first_start = last_timed_end = None
    pending_terminal = False
    for i, word in enumerate(words):
        timed = "start" in word
        if current and (
            pending_terminal
            or (timed and last_timed_end is not None
                and word["start"] - last_timed_end > _GAP_SPLIT_SECONDS)
            or (timed and first_start is not None
                and word["end"] - first_start > _MAX_SEGMENT_SECONDS)
        ):
            groups.append(current)
            current = []
            first_start = None
        current.append(i)
        if offsets is None:
            piece, following = word["text"], words[i + 1]["text"] if i + 1 < len(words) else ""
            piece += " " if following and not _is_cjk(following[0]) else ""
        else:
            end = offsets[i + 1] if i + 1 < len(words) else len(transcript)
            piece, following = transcript[offsets[i]:end], transcript[end:]
        pending_terminal = _ends_sentence(piece, following)
        if timed:
            first_start = word["start"] if first_start is None else first_start
            last_timed_end = word["end"]
    if current:
        groups.append(current)
    # A group with no timed words would ship unbounded and flip the whole
    # transcript to text-only timing in has_recognition_timestamps.
    folded = []
    for group in groups:
        if any("start" in words[i] for i in group) or not folded:
            folded.append(group)
        else:
            folded[-1].extend(group)
    if len(folded) > 1 and not any("start" in words[i] for i in folded[0]):
        head = folded.pop(0)
        folded[0][:0] = head
    segments = []
    for n, group in enumerate(folded):
        members = [words[i] for i in group]
        if offsets is None:
            text = _join_words([w["text"] for w in members])
        else:
            begin = 0 if n == 0 else offsets[group[0]]
            end = offsets[folded[n + 1][0]] if n + 1 < len(folded) else len(transcript)
            text = transcript[begin:end].strip()
        segment = {"text": text}
        timed = [w for w in members if "start" in w]
        if timed:
            segment["start"] = timed[0]["start"]
            segment["end"] = timed[-1]["end"]
            segment["words"] = _interpolate_unaligned(members)
        else:
            segment["words"] = []
        segments.append(segment)
    return segments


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

    # ``source`` is a local snapshot; the pin and local_files_only keep any
    # other value from ever following the Hub's main branch.
    processor = AutoProcessor.from_pretrained(
        source, revision=MODEL_REVISION, local_files_only=True)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        source, revision=MODEL_REVISION, local_files_only=True)
    device, dtype = _pick_device(os.environ.get(DEVICE_ENV), torch)
    model = model.to(device=device, dtype=dtype)
    model.eval()
    _LOADED = (processor, model)
    return _LOADED


def _read_wav(path):
    """The parent's 16 kHz mono 16-bit WAV as a float32 array."""
    import wave

    import numpy as np

    with wave.open(path, "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("expected 16 kHz mono 16-bit PCM from the app")
        frames = wav.readframes(wav.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


def _language_code(language):
    """"zh-CN" and "IT" become the model's codes; Auto becomes None."""
    code = str(language or "").strip().lower().replace("_", "-").split("-")[0]
    return None if code in ("", "auto") else code


def _transcribe(audio_path, word_timestamps, language, decode_options=None):
    """Decode one frame. ``language=None`` lets the model detect it; the API
    does not surface the detected code, so the reply names only what was asked.
    Every aligned segment carries start/end bounds: the alignment path always runs so
    SRT/VTT export and Dub QC keep their timing; per-word "words" lists are
    included only when the caller asked for word timestamps.
    """
    processor, model = _load()
    import torch

    language = _language_code(language)
    inputs = processor.apply_transcription_request(_read_wav(audio_path), language=language)
    inputs = inputs.to(model.device, dtype=model.dtype)
    # Beam widths are unsupported in this engine by design: the model card
    # requires greedy decoding wherever word timestamps come from alignment
    # logits (Transformers 5.27 rejects return_alignment_logits=True with
    # num_beams>1), so decode_options (beam_size, best_of, ...) map to nothing
    # and segment bounds always exist.
    with torch.inference_mode():
        outputs = model.generate(**inputs, return_alignment_logits=True)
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
            error = row.get("alignment_error")
            if words:
                # unaligned_words are the words the aligner could not time:
                # interleaved back at their index so the transcript keeps
                # speaking order (see _merge_unaligned).
                merged = _merge_unaligned(words, row.get("unaligned_words"))
                audio_segments = _split_words_into_segments(merged, row.get("text") or "")
                if error:
                    for segment in audio_segments:
                        segment["alignment_error"] = error
                if not word_timestamps:
                    for segment in audio_segments:
                        del segment["words"]
                segments.extend(audio_segments)
            elif (row.get("text") or "").strip():
                segment = {"text": row["text"].strip()}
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
