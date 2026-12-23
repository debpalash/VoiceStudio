"""Portable Music files. Keep lyrics readable independently of our JSON recipe."""
from contextlib import contextmanager
import io
import json
import shutil
import tempfile
from pathlib import Path

from mutagen import MutagenError, id3
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE

_LABEL = "VoiceStudio"
_COLORS = ("#885d96", "#ba535f", "#a87332", "#2c847a", "#4463af", "#7046ab", "#ae497d")


def read_recipe(value: str | None) -> dict:
    # Music uses the history instruction field. Older songs have no recipe.
    try:
        data = json.loads(value or "{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def track_recipe(row, path):
    recipe = read_recipe(row.get("instruct"))
    if not recipe.get("lyrics"):
        if path:
            embedded = read_wav(path)
            for key in ("credits", "direction", "lyrics", "parent", "score", "duration", "abc_score", "operation", "source_track"):
                if embedded.get(key) is not None and (key not in recipe or key == "lyrics"):
                    recipe[key] = embedded[key]
    return recipe


def portable_recipe(recipe, prompt, seed):
    from engines import ace_music

    return {**recipe, "prompt": prompt, "seed": seed, "model": ace_music.ENGINE}


def artwork(index: int) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (512, 512), _COLORS[index])
    draw = ImageDraw.Draw(image)
    draw.ellipse((60, 60, 452, 452), fill="#1c1823")
    for radius in range(84, 196, 12):
        draw.circle((256, 256), radius, outline="#463d50", width=2)
    draw.circle((256, 256), 72, fill="#ffd08a")
    draw.circle((256, 256), 10, fill="#1c1823")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def write_tags(path: Path, data: dict):
    credits = data.get("credits") or {}
    style = data.get("direction") or {}
    lyrics = data.get("lyrics", "")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    cover = artwork(credits.get("cover", 0))
    # Standard fields for players, plus a lossless copy for VoiceStudio.
    fields = [
        ("title", "TIT2", "©nam", credits.get("title")),
        ("artist", "TPE1", "©ART", credits.get("artist")),
        ("album", "TALB", "©alb", credits.get("album")),
        ("date", "TDRC", "©day", credits.get("year")),
        ("genre", "TCON", "©gen", style.get("genre")),
        ("bpm", "TBPM", "tmpo", style.get("bpm")),
        ("initialkey", "TKEY", "----:com.apple.iTunes:initialkey", style.get("key")),
        ("mood", "TMOO", "----:com.apple.iTunes:MOOD", style.get("mood")),
    ]
    if path.suffix == ".flac":
        audio = FLAC(path)
        for key, _, _, value in fields:
            if value:
                audio[key] = value
        if lyrics:
            audio["lyrics"] = lyrics
        audio[_LABEL] = payload
        picture = Picture()
        picture.type, picture.mime, picture.data = 3, "image/png", cover
        picture.width = picture.height = 512
        picture.depth = 24
        audio.add_picture(picture)
        audio.save()
    elif path.suffix == ".m4a":
        audio = MP4(path)
        for _, _, key, value in fields:
            if not value:
                continue
            if key == "tmpo":
                if value.isdecimal() and 0 < int(value) < 65536:
                    audio[key] = [int(value)]
            elif key.startswith("----"):
                audio[key] = [value.encode()]
            else:
                audio[key] = [value]
        if lyrics:
            audio["©lyr"] = [lyrics]
        audio["----:com.apple.iTunes:" + _LABEL] = [payload.encode()]
        audio["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_PNG)]
        audio.save()
    else:
        wav = WAVE(path) if path.suffix == ".wav" else None
        if wav is not None and wav.tags is None:
            wav.add_tags()
        tags = wav.tags if wav is not None else id3.ID3()
        for _, key, _, value in fields:
            tags.delall(key)
            if value:
                tags.add(id3.Frames[key](encoding=3, text=[value]))
        tags.delall("USLT")
        if lyrics:
            tags.add(id3.USLT(encoding=3, lang="und", text=lyrics))
        tags.add(id3.TXXX(encoding=3, desc=_LABEL, text=[payload]))
        tags.add(id3.APIC(encoding=3, mime="image/png", type=3, data=cover))
        if wav is not None:
            wav.save()
        else:
            tags.save(path)


def read_wav(path: Path) -> dict:
    try:
        tags = WAVE(path).tags
        if not tags:
            return {}
        frame = tags.get("TXXX:" + _LABEL)
        data = json.loads(str(frame)) if frame else {}
        if not isinstance(data, dict):
            return {}
        lyrics = tags.getall("USLT")
        if lyrics and not data.get("lyrics"):
            data["lyrics"] = lyrics[0].text
        return data
    except (MutagenError, ValueError, OSError, RecursionError):
        return {}


@contextmanager
def staged_wav(path: Path, data: dict):
    # Publish edits only once the entire copy is tagged.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        copy = Path(folder) / "track.wav"
        shutil.copy(path, copy)
        write_tags(copy, data)
        yield copy
