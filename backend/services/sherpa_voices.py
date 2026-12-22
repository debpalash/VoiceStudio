"""The voices of the Sherpa-ONNX TTS engine, read from model files alone.

``OMNIVOICE_SHERPA_MODEL`` names one model directory, or a folder of them
(scanned one level deep). Each model is a voice; a multi-speaker model is one
voice per speaker. Listing them never loads a model and never imports
``sherpa_onnx``: speaker counts and names come from the ONNX file's metadata
and from a Piper ``*.onnx.json``.

Voice ids are built from folder and speaker names, never from a full path, so
they stay the same when the folder moves.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

#: Speakers listed per model (LibriTTS has 900+) and voices listed in total.
#: ``speaker_id`` still reaches any speaker of the default model.
MAX_SPEAKERS_PER_MODEL = 256
MAX_VOICES = 1000
_MAX_FOLDER_ENTRIES = 500
_MAX_JSON_BYTES = 4 * 1024 * 1024
_MAX_METADATA_ENTRY_BYTES = 256 * 1024

# Kokoro's published voice naming: language letter, gender letter, name.
_KOKORO_NAME = re.compile(r"([abefhijpz])[fm]_")
_KOKORO_PREFIX_LANG = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
    "i": "it", "j": "ja", "p": "pt-br", "z": "cmn",
}
# Request language (ISO 639-1) to the espeak-ng voice Kokoro phonemizes with.
_ESPEAK_LANG = {
    "en": "en-us", "es": "es", "fr": "fr-fr", "hi": "hi", "it": "it",
    "ja": "ja", "pt": "pt-br", "zh": "cmn",
}


def model_file(model_dir: str) -> Optional[str]:
    """Locate the ONNX graph inside a sherpa-onnx voice directory.

    ``model.onnx`` wins when present. Otherwise a directory holding exactly
    one ``*.onnx`` file (how Piper voices are packaged, named after the voice)
    uses that file. Nothing found, or several candidates, gives ``None``
    rather than a guess.
    """
    if not model_dir or not os.path.isdir(model_dir):
        return None
    preferred = os.path.join(model_dir, "model.onnx")
    if os.path.isfile(preferred):
        return preferred
    candidates = [
        os.path.join(model_dir, name)
        for name in sorted(os.listdir(model_dir))
        if name.lower().endswith(".onnx") and os.path.isfile(os.path.join(model_dir, name))
    ]
    return candidates[0] if len(candidates) == 1 else None


def _varint(stream) -> int:
    value = shift = 0
    while True:
        byte = stream.read(1)
        if not byte or shift > 63:
            raise ValueError("truncated varint")
        value |= (byte[0] & 0x7F) << shift
        if byte[0] < 0x80:
            return value
        shift += 7


def _string_entry(raw: bytes) -> tuple[str, str]:
    """One protobuf ``StringStringEntryProto`` (field 1 key, field 2 value)."""
    import io

    fields = {1: "", 2: ""}
    stream = io.BytesIO(raw)
    while stream.tell() < len(raw):
        tag = _varint(stream)
        if tag & 7 != 2:
            raise ValueError("unexpected metadata field")
        fields[tag >> 3] = stream.read(_varint(stream)).decode("utf-8", "replace")
    return fields[1], fields[2]


@lru_cache(maxsize=128)
def _onnx_metadata_cached(path: str, size: int, mtime_ns: int) -> tuple:
    """``metadata_props`` of an ONNX file, seeking past the graph and weights."""
    found: list[tuple[str, str]] = []
    try:
        with open(path, "rb") as stream:
            while stream.tell() < size:
                tag = _varint(stream)
                wire = tag & 7
                if wire == 0:
                    _varint(stream)
                elif wire == 2:
                    length = _varint(stream)
                    if tag >> 3 == 14 and length <= _MAX_METADATA_ENTRY_BYTES:
                        found.append(_string_entry(stream.read(length)))
                    else:
                        stream.seek(length, os.SEEK_CUR)
                elif wire in (1, 5):
                    stream.seek(8 if wire == 1 else 4, os.SEEK_CUR)
                else:
                    break
    except (OSError, ValueError):
        pass  # an unreadable header only costs names, never the voice
    return tuple(found)


def _onnx_metadata(path: str) -> dict[str, str]:
    try:
        stat = os.stat(path)
    except OSError:
        return {}
    return dict(_onnx_metadata_cached(path, stat.st_size, stat.st_mtime_ns))


def _piper_config(onnx: str) -> dict:
    try:
        with open(onnx + ".json", "rb") as stream:
            raw = stream.read(_MAX_JSON_BYTES + 1)
        value = json.loads(raw.decode("utf-8")) if len(raw) <= _MAX_JSON_BYTES else {}
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _positive_int(*values: object) -> Optional[int]:
    for value in values:
        try:
            number = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError, OverflowError):  # 1e400 parses as infinity
            continue
        if number > 0:
            return number
    return None


#: Voice names every speech endpoint reads as "the engine's own default".
RESERVED_NAMES = frozenset((
    "default", "alloy", "ash", "ballad", "cedar", "coral", "echo", "fable", "marin",
    "nova", "onyx", "sage", "shimmer", "verse",
))


def _clean_name(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    name = value.strip()
    return name if 0 < len(name) <= 64 and name.isprintable() else None


@dataclass(frozen=True)
class Model:
    key: str  # the folder's own name
    path: str
    onnx: str
    kind: str  # "vits", "kokoro" or "unsupported"
    speakers: int
    names: tuple[tuple[int, str], ...]
    sample_rate: Optional[int]

    def speaker_label(self, sid: int) -> str:
        names = dict(self.names)
        if sid in names:
            return names[sid]
        label = f"Speaker {sid}"
        # Another speaker may really be called that; both must stay selectable.
        return f"{label} (#{sid})" if label in names.values() else label

    def voices(self) -> list[tuple[str, int]]:
        # A folder called "default" or "alloy" would be read as the default voice.
        if self.speakers == 1 and " ".join(self.key.split()).casefold() not in RESERVED_NAMES:
            return [(self.key, 0)]
        return [
            (f"{self.key} · {self.speaker_label(sid)}", sid)
            for sid in range(min(self.speakers, MAX_SPEAKERS_PER_MODEL))
        ]


def describe(model_dir: str) -> Optional[Model]:
    """The model in ``model_dir``, or None when there is no single ONNX graph."""
    onnx = model_file(model_dir)
    if onnx is None:
        return None
    metadata = _onnx_metadata(onnx)
    config = _piper_config(onnx)
    kind = "vits"
    # voices.bin is the style table of Kokoro, and of Kitten, which this engine
    # cannot configure: the graph's own model_type tells them apart.
    if os.path.isfile(os.path.join(model_dir, "voices.bin")):
        kind = "unsupported" if "kitten" in metadata.get("model_type", "").lower() else "kokoro"
    speakers = _positive_int(metadata.get("n_speakers"), config.get("num_speakers")) or 1
    names: dict[int, str] = {}
    speaker_map = config.get("speaker_id_map")
    if isinstance(speaker_map, dict):
        for raw_name, sid in speaker_map.items():
            name = _clean_name(raw_name)
            if name and isinstance(sid, int) and 0 <= sid < speakers:
                names[sid] = name
    if not names and metadata.get("speaker_names"):
        listed = [_clean_name(n) for n in metadata["speaker_names"].split(",")]
        if len(listed) == speakers and all(listed):
            names = {sid: name for sid, name in enumerate(listed) if name}
    if len(set(names.values())) != len(names):
        names = {}  # duplicate names cannot tell speakers apart
    audio = config.get("audio")
    rate = _positive_int(
        metadata.get("sample_rate"),
        audio.get("sample_rate") if isinstance(audio, dict) else None,
    )
    return Model(
        key=os.path.basename(os.path.normpath(model_dir)), path=model_dir, onnx=onnx,
        kind=kind, speakers=speakers, names=tuple(sorted(names.items())), sample_rate=rate,
    )


def _inside(path: str, root: str) -> bool:
    real = os.path.realpath(path)
    return os.path.normcase(real).startswith(os.path.normcase(os.path.join(root, "")))


def _folder_models(root: str) -> list[Model]:
    real_root = os.path.realpath(root)
    try:
        names = sorted(os.listdir(root), key=lambda n: (n.casefold(), n))
    except OSError:
        return []
    models = []
    for name in names[:_MAX_FOLDER_ENTRIES]:
        child = os.path.join(root, name)
        try:
            if not os.path.isdir(child) or not _inside(child, real_root):
                continue
            model = describe(child)
            tokens = os.path.join(child, "tokens.txt")
            if (model is None or model.kind == "unsupported" or not os.path.isfile(tokens)
                    or not _inside(model.onnx, real_root) or not _inside(tokens, real_root)):
                continue
            if model.kind == "kokoro" and not os.path.isdir(os.path.join(child, "espeak-ng-data")):
                continue
        except OSError:
            continue
        models.append(model)
    return models


@dataclass(frozen=True)
class Catalogue:
    #: True when the configured path is a folder of models, not one model.
    folder: bool
    models: tuple[Model, ...]

    def voices(self) -> dict[str, tuple[Model, int]]:
        listed = [
            (voice, (model, sid))
            for model in self.models for voice, sid in model.voices()
        ]
        # Callers strip the voice they send, so an ID never starts or ends with
        # whitespace (a folder can). The suffix comes from the exact name alone:
        # installing another folder must never move a saved ID to another model.
        literal = {voice for voice, _ in listed if voice == voice.strip()}
        voices: dict[str, tuple[Model, int]] = {}
        for voice, target in listed:
            if len(voices) >= MAX_VOICES:
                break
            if voice != voice.strip():
                digest = hashlib.sha256(voice.encode("utf-8", "surrogatepass")).hexdigest()
                base = voice.strip() or "Voice"
                # A folder really called that keeps its ID.
                while (voice := f"{base} ({digest[:8]})") in literal:
                    digest = hashlib.sha256(digest.encode()).hexdigest()
            voices.setdefault(voice, target)
        return voices


def catalogue(root: str) -> Catalogue:
    root = (root or "").strip()
    if not root:
        return Catalogue(False, ())
    # A directory with its own model graph is one model, as it always was.
    try:
        single = describe(root)
    except OSError:  # unreadable folder: no voices, never a failed engine list
        return Catalogue(False, ())
    if single is not None:
        return Catalogue(False, (single,))
    return Catalogue(True, tuple(_folder_models(root)))


def espeak_lang(voice_name: Optional[str], language_code: Optional[str]) -> str:
    """The espeak-ng voice for a Kokoro render; "" keeps the model's default.

    The requested language wins; the voice's own accent applies when it speaks
    that language, or when the language is Auto.
    """
    match = _KOKORO_NAME.match(voice_name or "")
    own = _KOKORO_PREFIX_LANG[match.group(1)] if match else ""
    wanted = _ESPEAK_LANG.get(language_code or "", "")
    if not wanted:
        return own
    if own and (own == wanted or own.split("-")[0] == wanted.split("-")[0]):
        return own
    return wanted


def kokoro_lexicons(model_dir: str, lang: str) -> str:
    """The package's ``lexicon*.txt`` files, with one English accent."""
    names = sorted(
        n for n in os.listdir(model_dir) if n.startswith("lexicon") and n.endswith(".txt")
    )
    if "lexicon-us-en.txt" in names and "lexicon-gb-en.txt" in names:
        names.remove("lexicon-us-en.txt" if lang == "en-gb" else "lexicon-gb-en.txt")
    return ",".join(os.path.join(model_dir, n) for n in names)
