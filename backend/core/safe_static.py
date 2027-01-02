"""Static file mounts for user content that can never run as a page.

``/audio``, ``/voice_audio`` and ``/demo_audio`` serve files whose bytes came
from people (uploads, imported bundles) or from the engines. They are served
from the backend's own origin, which the backend trusts on loopback, so a file
the browser rendered as HTML or SVG could script the whole API. Every response
from these mounts therefore carries:

* ``X-Content-Type-Options: nosniff``, so the declared type is final;
* ``Content-Security-Policy: default-src 'none'; sandbox``, so even a document
  that is rendered can run no script and load nothing;
* a declared type that is audio, video or a raster image, and otherwise
  ``application/octet-stream`` with ``Content-Disposition: attachment``.

``<audio>``/``<video>``/``<img>`` elements and ``fetch()`` are unaffected by
these headers, so in-app playback and downloads keep working.
"""
from __future__ import annotations

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

_INLINE_PREFIXES = ("audio/", "video/")
_INLINE_IMAGES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_CSP = "default-src 'none'; sandbox"


def _reject_stream_names(name: str) -> None:
    """Refuse a path component that carries a Windows NTFS stream suffix.

    ``song.wav::$DATA`` (or ``:Zone.Identifier``, ``:$DATA``) names an alternate
    stream of ``song.wav`` on Windows: the gate below inspects a name that still
    ends in the suffix, while the lookup opens and serves the base file's bytes.
    No served output is meant to be read through a stream, and a POSIX host
    would find no such file anyway, so the 404 is host-independent.
    """
    if ":" in name:
        raise HTTPException(404)


def _inline(content_type: str) -> bool:
    base = content_type.split(";", 1)[0].strip().lower()
    return base.startswith(_INLINE_PREFIXES) or base in _INLINE_IMAGES


class SafeMediaFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers["Content-Security-Policy"] = _CSP
        content_type = headers.get("content-type", "")
        if 200 <= response.status_code < 300 and not _inline(content_type):
            headers["content-type"] = "application/octet-stream"
            headers["content-disposition"] = "attachment"
        return response


class OutputMediaFiles(SafeMediaFiles):
    """Protect tagged song originals without intercepting unrelated renders."""

    async def get_response(self, path: str, scope: Scope):
        import re
        from pathlib import Path
        from starlette.requests import Request
        from api.dependencies import require_consumer_credential

        _reject_stream_names(path)
        name = Path(path).name.rstrip(" .").lower()
        if name == "track.wav" and len(Path(path).parts) > 1:
            # Private, proposed metadata must never be published from staging.
            from starlette.exceptions import HTTPException
            raise HTTPException(404)
        if re.fullmatch(r"music-(?:take|recovery)-[0-9a-f]{32}[.]wav", name):
            await require_consumer_credential(Request(scope))
        return await super().get_response(path, scope)
