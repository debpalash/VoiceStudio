"""Shared pipeline-failure helper (plan-04 / #131).

Single source of truth for "what a failure looks like" so every emit site —
the TaskManager worker, the dub ingest pipeline, the dub/batch routers — produces
the same structured, **non-empty**, sanitized failure event instead of its own
ad-hoc ``str(e)`` (which is empty or cryptic for many exception types, and was
the root of the "extract: unknown error" reports in #122/#63).

Guarantees:
  - ``reason`` is ALWAYS non-empty (falls back to the exception class name).
  - ``detail`` / ``diagnostic`` are sanitized: HF tokens, ``*TOKEN*/*KEY*/*SECRET*``
    env values, and absolute home paths never leak (Constitution I).
  - the 5-class docs taxonomy is reused from ``core.error_docs_map`` (not
    duplicated) so the deeplink contract stays single-sourced.
"""
from __future__ import annotations

import errno
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from core import error_docs_map
from core.logging_filter import REDACTED, _HF_TOKEN_RE

# Env vars whose *name* implies a credential — their values are redacted.
_SECRET_NAME_RE = re.compile(r"(TOKEN|KEY|SECRET)", re.IGNORECASE)

#: An HTTP 401, not any number or identifier that contains 401.
#:
#: Digit-only boundaries are not enough: they reject `4012` and `1401` but
#: still accept `pytest-401`, `x401y` and `401.0`, so an error that mentions
#: Hugging Face anywhere and carries one of those elsewhere still classified
#: as an auth failure (CodeRabbit, #1427).
#:
#: The three guards, each for a family the others let through:
#:   `(?<![\w.-])`  identifier / path / dotted-version prefixes — `x401y`,
#:                  `pytest-401`, `v1.401`
#:   `(?![\w-])`    identifier and hyphen suffixes — `401k`, `401-retry`
#:   `(?!\.\d)`     dotted numerics — `401.0`, `401.25` (a trailing sentence
#:                  full stop is still fine: `status 401.`)
#:
#: Matches what a real status code looks like: `401`, `(401)`, `status 401:`,
#: `HTTP/1.1 401`.
_HTTP_401 = re.compile(r"(?<![\w.-])401(?![\w-])(?!\.\d)")
_REDACTED_VALUE = "***REDACTED***"

#: VoiceStudio-owned sentence for a media file with no audio stream. Every
#: audio-extract site raises :class:`NoAudioTrackError` with it (probed with
#: ffprobe first, recognized from ffmpeg's stderr as a fallback), so the user
#: sees this instead of ffmpeg's exit-234 dump, and ``classify`` names the
#: class from it on every surface.
NO_AUDIO_TRACK_MESSAGE = (
    "This file has no audio track, so there is no speech to transcribe, dub "
    "or clone. Choose a video or audio file that contains sound."
)


class NoAudioTrackError(ValueError):
    """The input media has no audio stream — nothing to extract, transcribe or clone."""

    diagnostic_expected = True
    code = "no_audio_track"
    docs_topic = "NO_AUDIO_TRACK"

    def __init__(self, message: str = NO_AUDIO_TRACK_MESSAGE):
        super().__init__(message)


INVALID_MEDIA_FILE_MESSAGE = (
    "The selected media file is damaged or incomplete, so its audio cannot be read. "
    "Choose a finished, playable file or download a fresh copy."
)


class InvalidMediaFileError(ValueError):
    """The source container is incomplete or unreadable before any dub work."""

    diagnostic_expected = True
    code = "invalid_media_file"
    docs_topic = "INVALID_MEDIA_FILE"

    def __init__(self, message: str = INVALID_MEDIA_FILE_MESSAGE):
        super().__init__(message)


SOURCE_LANGUAGE_REQUIRED_MESSAGE = (
    "Speech recognition did not report which language this video is spoken in, "
    "so batch dubbing cannot translate it. Open the video in Dubbing and choose "
    "its source language, or select a speech recognition model that detects the "
    "language, then try again."
)


class SourceLanguageRequiredError(ValueError):
    """ASR reported no language and nobody chose one, so there is nothing to translate from."""

    diagnostic_expected = True
    code = "source_language_required"
    docs_topic = "SOURCE_LANGUAGE_REQUIRED"

    def __init__(self, message: str = SOURCE_LANGUAGE_REQUIRED_MESSAGE):
        super().__init__(message)


REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE = (
    "This engine needs the words spoken in a voice-clone reference to clone it: "
    "add a transcript to the voice profile, or pick an ASR model in Model "
    "Catalogue so the clip can be transcribed automatically."
)

# The compile thread is still running a generate whose caller gave up on it
# (#4705). VoiceStudio-owned text, shared by the exception, the streamed error
# frame and the classic 503, so no surface has to copy an exception message.
COMPILED_INFERENCE_ABANDONED_MESSAGE = (
    "An earlier generation ran past its time limit and could not be "
    "stopped, so it is still running on the model and nothing else can "
    "use the model until it finishes. Wait for it to finish, or restart "
    "the backend (Settings → Logs → Restart backend), then try again."
)


def is_compiled_inference_abandoned(error: object) -> bool:
    """True when ``error`` (or its cause chain) is ``CompiledInferenceAbandoned``.

    Matched by class name: ``services.model_manager`` can be imported under two
    module names, which makes two distinct class objects (see main.py's
    shutdown handler). Never raises.
    """
    seen: set[int] = set()
    while isinstance(error, BaseException) and id(error) not in seen:
        seen.add(id(error))
        if type(error).__name__ == "CompiledInferenceAbandoned":
            return True
        error = error.__cause__ or error.__context__
    return False


class ReferenceTranscriptRequiredError(ValueError):
    """The selected engine cannot clone from a reference clip without its transcript.

    Raised by engines whose runtime hard-requires a transcript (the OmniVoice
    GGUF CLI exits 1 on "--ref-wav requires --ref-text") when the route's
    best-effort auto-transcribe could not fill one in. Routers translate it to
    an owned message; the raw engine text never reaches the stream frame.
    """

    diagnostic_expected = True
    code = "reference_transcript_required"
    docs_topic = "REFERENCE_TRANSCRIPT_REQUIRED"

    def __init__(self, message: str = REFERENCE_TRANSCRIPT_REQUIRED_MESSAGE):
        super().__init__(message)


def is_no_audio_stream_stderr(text: "str | bytes | None") -> bool:
    """True when ffmpeg's stderr says the input had no audio stream to extract.

    ``-vn`` extraction prints "Output file does not contain any stream" (older
    builds: "Output file #0 does not contain any stream"); an explicit audio
    map prints "Stream map '0:a:0' matches no streams".
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    low = (text or "").lower()
    return "does not contain any stream" in low or (
        "stream map '0:a" in low and "matches no streams" in low
    )


def no_audio_track_detail() -> dict[str, str]:
    """Structured HTTP ``detail`` for a no-audio upload (the client localizes it)."""
    return {
        "code": NoAudioTrackError.code,
        "docs_topic": NoAudioTrackError.docs_topic,
        "message": NO_AUDIO_TRACK_MESSAGE,
        "hint": _HINTS["NO_AUDIO_TRACK"],
    }

def invalid_media_file_detail() -> dict[str, str]:
    """Structured HTTP ``detail`` for an unreadable or non-media upload."""
    return {
        "code": InvalidMediaFileError.code,
        "docs_topic": InvalidMediaFileError.docs_topic,
        "message": INVALID_MEDIA_FILE_MESSAGE,
        "hint": _HINTS["INVALID_MEDIA_FILE"],
    }

def media_error_detail(exc: BaseException) -> dict[str, str] | None:
    """The HTTP ``detail`` of an upload that holds no usable media, or None."""
    if isinstance(exc, NoAudioTrackError):
        return no_audio_track_detail()
    if isinstance(exc, InvalidMediaFileError):
        return invalid_media_file_detail()
    return None

# One-line "what to do" per docs-taxonomy key. Keys mirror error_docs_map's
# taxonomy; the docs URL itself stays owned by error_docs_map.
_HINTS: dict[str, str] = {
    "GPU_OOM": "Close other GPU-heavy apps or unload models, then retry. If another program is holding most of the GPU, or this computer has a second GPU, pick a different one in Settings → Performance & Device. You can also choose CPU there or select a smaller TTS engine.",
    "GPU_ARCH_UNSUPPORTED": "This PyTorch build does not support your GPU. Choose CPU in Settings → Performance & Device, or install a compatible PyTorch build.",
    # #2462: the HOST ran out of RAM, not a GPU. On a CPU-only machine there is
    # no device to spill to, so *every* out-of-memory failure there is this
    # class — and GPU_OOM's "close other GPU-heavy apps … or choose CPU" is
    # nonsense on a machine already running on CPU, which is why the reporter
    # was told to go and check their engine instead. A separate class (not a
    # wider GPU_OOM) because the remedy differs: free system RAM, not VRAM.
    "HOST_MEMORY_EXHAUSTED": "The machine ran out of memory during generation. Close other memory-heavy apps and browser tabs, unload models you are not using with Flush models, render a shorter passage, or select a lighter TTS engine. On Windows, enlarging the page file also gives a large engine room to load.",
    # ENOSPC/EDQUOT, Windows ERROR_DISK_FULL/ERROR_HANDLE_DISK_FULL: a write
    # failed because the volume holding VoiceStudio's data, model cache or temp
    # folder is full. Retrying the same request fails identically until space
    # is freed, and no engine or device change helps.
    "DISK_FULL": "The disk is full, so VoiceStudio could not write a file. Free space on the drive that holds VoiceStudio's data, model cache or temp folder (Settings → Storage shows disk usage, clears temporary files and lists the largest models), then try again.",
    "PKG_RESOURCES_MISSING": "Run `uv pip install --reinstall 'setuptools>=75,<80'` in the backend venv (a plain install is skipped when setuptools' metadata is present but its pkg_resources files were removed by antivirus). Restart after.",
    "GATEKEEPER_QUARANTINE": "Clear the macOS quarantine flag (xattr -cr the app), then reopen.",
    "APPIMAGE_WEBKIT_WHITESCREEN": "Launch with WEBKIT_DISABLE_DMABUF_RENDERER=1 set.",
    "HF_AUTH_FAILED": "Set a valid HF_TOKEN in Settings → Hugging Face and retry. If the model is gated, open its Hugging Face page and accept its access terms first.",
    "DIARIZATION_MODEL_MISSING": "Install or repair the selected diarisation model in Settings > Models > Diarisation, then retry transcription.",
    "DIARIZATION_LOAD_FAILED": "Open Settings > Logs > Backend for the model load error, then retry transcription after correcting it.",
    "PYANNOTE_LICENSE_REQUIRED": "Accept the pyannote model licenses on Hugging Face, then retry.",
    # Set by the model install when a gated model fails on a mirror the user
    # chose: mirrors never receive the token, so no token change can help.
    "HF_MIRROR_GATED": "This model is gated, and mirrors never receive your Hugging Face token. Switch to Hugging Face (official) in Settings → Models → Hugging Face mirror, then retry.",
    "POCKETTTS_GATED_WEIGHTS": "PocketTTS weights are gated on HuggingFace. Accept the access agreement at huggingface.co/kyutai/pocket-tts, then set HF_TOKEN in Settings → Hugging Face and retry.",
    "COMPUTE_TYPE_UNSUPPORTED": "Your GPU doesn't support float16 — VoiceStudio retried on int8. If transcription still fails, set OMNIVOICE/ASR_COMPUTE_TYPE=int8 or use CPU.",
    # Literal versions, not `--constraint deploy/torch-constraints.txt`:
    # desktop installs don't ship deploy/ (tauri.conf.json bundles only
    # pyproject/uv.lock/backend/omnivoice), so the file-based command would
    # fail with "file not found" for exactly the users most likely to need it
    # (greptile on #1377). tests/test_failure_classify.py pins these literals
    # to the constraint file so they cannot drift when the pins bump.
    "TRANSFORMERS_IMPORT": "A transformers component could not load. Missing packages and torch/torchvision version mismatches are possible causes, not a diagnosis. Check the underlying traceback and installed package versions first. If a package mismatch or incomplete install is confirmed, reinstall them together at the pinned versions (`uv pip install --python .venv --reinstall torch==2.10.0 torchaudio==2.10.0 torchvision==0.25.0 transformers` in the project folder), then restart the backend. If only transcription is affected, switching ASR to faster-whisper (Use on its row in Model Catalogue) also works around it.",
    "TORCH_DLL_LOAD_FAILED": "PyTorch could not load a Windows library it needs. Install the latest Microsoft Visual C++ 2015-2022 Redistributable (x64), update your graphics driver, then restart VoiceStudio. If it still fails, use Clean & Retry on the setup screen.",
    "WINDOWS_APP_CONTROL_BLOCKED": "Windows refused to load a file VoiceStudio needs. An Application Control policy blocked it. Smart App Control, WDAC, or AppLocker can cause this. If Windows Security shows that Smart App Control is on, turn it off: Windows Security → App & browser control → Smart App Control → Off, then restart VoiceStudio. On a managed/work PC, ask IT to allow the VoiceStudio install folder.",
    "WINDOWS_PAGING_FILE_TOO_SMALL": "Windows ran out of virtual memory while mapping the model into memory — its paging file is smaller than the model needs. This is not the same as your RAM being full, and closing other apps usually won't fix it: Windows has to be allowed to back the mapping. Set a bigger paging file — Settings → System → About → Advanced system settings → Performance → Settings → Advanced → Virtual memory → Change: untick \"Automatically manage\", pick your system drive, choose \"Custom size\" and set both Initial and Maximum to at least 32768 MB (more than the model's size), then OK and restart Windows. A smaller/quantized engine (OmniVoice GGUF, Supertonic-3) also avoids the large mapping entirely.",
    "WINDOWS_UNTRUSTED_MOUNT": "Windows refused to walk a folder on the way to this file because the path crosses a mount point it does not trust (WinError 448). That is a Windows rule about the VOLUME, not about VoiceStudio or the file itself — it turns up on Dev Drives, on mounted VHD/ReFS volumes, and on junctions pointing into another user profile, so retrying the same link cannot help. Point VoiceStudio at a folder on an ordinary local drive instead: Settings → Storage → data directory, or the download/output folder named in the message. If that folder has to stay where it is, trust the volume with `fsutil devdrv trust <drive>:` from an elevated prompt and restart.",
    "INPUT_TOO_SHORT": "The input was too short for this engine to process — its first convolution needs more frames than the text (or the reference clip) produced. This is a hard limit of the model, not a transient failure, so retrying the same input will fail the same way. Give it a few more words, or a longer reference clip: a short phrase rather than one or two characters, and about a second of speech rather than a fragment.",
    "CLONE_REFERENCE_MISSING": "This engine was asked to clone a voice but got no reference audio to clone FROM, and the model folder carries no built-in voice either. Pick a voice profile that has a saved reference clip, or record/upload a few seconds of clean speech as the reference, then generate again. A designed voice with no saved reference cannot be cloned from — synthesize with it directly instead.",
    "MEDIA_TOOL_MISSING": "VoiceStudio's media engine (ffmpeg/ffprobe) wasn't on the system path when a component went looking for it. Open Settings → Audio tools and use Download/Repair to fetch the bundled copy, then retry — a restart picks it up for everything. If you'd rather use a system install, install ffmpeg (macOS: `brew install ffmpeg`; Windows: `winget install Gyan.FFmpeg`; Linux: your package manager) and restart VoiceStudio, or point FFMPEG_PATH / OMNIVOICE_FFPROBE_PATH at the binaries in Settings.",
    "AUDIO_IO_FAILED": "An audio file couldn't be read or written at the OS level. Check the drive isn't full, that the output and temp folders exist and are writable, and that antivirus or OneDrive isn't locking them (add a VoiceStudio exclusion if you use one).",
    "VIDEO_DOWNLOAD_OS_ERROR": "The OS refused a file operation while saving the downloaded video — this is a disk/folder problem, not a network one, so retrying the same link won't help. The download is written to a job folder under your VoiceStudio data directory (Settings → Storage shows the path): check that drive isn't full, that the folder exists and is writable, and that antivirus or a cloud-sync client (OneDrive, Dropbox) isn't locking it — add a VoiceStudio exclusion if you use one. If your data directory sits on a synced or network drive, move it to a local one.",
    "OS_INVALID_ARGUMENT": "The OS rejected a file operation (Errno 22 / invalid argument) — in the transcribe path this is the temporary WAV write before ASR. It's almost always the temp directory: missing, read-only, on a full or removed drive, or blocked by antivirus. Check that your system TEMP/TMP folder exists and is writable and the drive has free space (add a VoiceStudio antivirus exclusion if you use one), then retry.",
    "SOCKS_PROXY_SUPPORT_MISSING": "A SOCKS proxy is configured in your environment (ALL_PROXY/HTTPS_PROXY=socks5://…) and the backend's HTTP client is missing SOCKS support. Newer VoiceStudio builds ship SOCKS support (the socksio package) — update the app. If you still see this, unset ALL_PROXY/HTTPS_PROXY for VoiceStudio, or run `uv pip install \"httpx[socks]\"` in the backend venv, then restart.",
    "SSL_HANDSHAKE_FAILURE": "A corporate or antivirus proxy is intercepting HTTPS traffic and re-signing certificates with its own CA — your OS trusts that CA, but Python's bundled certifi CA list doesn't, so the TLS handshake fails even though the connection reached the server. Newer VoiceStudio builds trust the OS certificate store at startup (the truststore package), which should already fix this — update the app and retry. If you still see this, add an HTTPS-scanning exclusion for VoiceStudio/Python in your antivirus, or ask IT for the proxy's CA bundle and set SSL_CERT_FILE to it, then restart.",
    "UNSUPPORTED_VIDEO_URL": "This link isn't a directly downloadable video. Paste a direct video page (e.g. a youtube.com/watch?v=… or douyin.com/video/<id> link), not a share/profile/feed link — or download the file and drop it in directly.",
    # #2034: yt-dlp's own advice names CLI flags (--cookies-from-browser)
    # that a VoiceStudio user has no way to pass.
    "VIDEO_DOWNLOAD_BOT_CHECK": "YouTube refused this download until it can confirm a signed-in person is asking (its “Sign in to confirm you’re not a bot” check), so retrying the same link won’t help. Sign in to YouTube in your browser, export its cookies as a Netscape cookies.txt file (a cookies.txt browser extension does this), and attach it in Dub with “Choose a cookies.txt export” before importing the link again. The desktop app accepts cookie exports; a browser connection needs HTTPS. Or download the video yourself and upload the file.",
    "VIDEO_DRM_PROTECTED": "The video host only offered VoiceStudio a DRM-protected copy, which can't be downloaded. This is often not a property of the video itself — the host serves a different format set to different clients, and VoiceStudio already retried through every client it has. Try the link again in a minute, or download the video with a browser extension / the host's own download button and drop the file into Dubbing directly.",
    # #1301: distinct from SSL_HANDSHAKE_FAILURE. The handshake did not fail on
    # trust — the connection was CUT while TLS was in progress, so the certifi /
    # proxy-CA advice above would send the user to fix something that isn't
    # broken. Raw form is "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in
    # violation of protocol (_ssl.c:1016)", which means nothing to anyone.
    "TLS_CONNECTION_DROPPED": "The secure connection was cut off mid-transfer — the other end (or something between you and it) closed the socket during the TLS exchange. This is almost always transient: flaky Wi-Fi, a VPN reconnecting, a captive portal, or a download server dropping a long transfer. Retrying is safe: a partly-downloaded MODEL is picked up where it left off rather than started over. If it repeats every time, a VPN or an HTTPS-inspecting proxy is terminating long-lived connections — try without the VPN, or on another network.",
    "VIDEO_DOWNLOAD_NETWORK": "The connection to the video server dropped mid-download (often a transient CDN/network blip or a regional rate-limit). Just retry — VoiceStudio already cleaned up the partial download. If it keeps failing, check your network/VPN.",
    # #1347: the transformers pipeline fails to import a component it was
    # DOWNLOADING when the shared HTTP client closed underneath it (#880). The
    # message names AutoFeatureExtractor, so TRANSFORMERS_IMPORT matched and
    # told the reporter to reinstall transformers — advice that cannot work,
    # because nothing is wrong with their install. Checked first so the cause
    # wins over the symptom.
    "MODEL_DOWNLOAD_INTERRUPTED": "A model download was cut off mid-request, and the component it was fetching then failed to load. Nothing is wrong with your install — reinstalling won't help, and the partial download is resumed rather than restarted. Just retry. If it keeps happening, check your connection (and any VPN, proxy or HF mirror setting); if only transcription is affected, switching ASR to faster-whisper in Model Catalogue avoids the pipeline that downloads this component.",
    "BROKEN_VENV": "The Python backend environment was moved or damaged. VoiceStudio rebuilds it automatically on the next launch; if it keeps failing, use Clean & Retry on the setup screen.",
    "MODEL_CACHE_CORRUPT": "A model file is missing or damaged — a download that stopped part-way, a broken link to downloaded data, or a file changed on disk after it arrived (interrupted renames and antivirus interference both cause this). VoiceStudio repairs it automatically and retries the load once, re-downloading the damaged file where a resume would not have replaced it. If the error persists, quit VoiceStudio, delete the model's models--<org>--<name> folder inside the Hugging Face cache, and restart — the model re-downloads automatically.",
    # A video (or a mis-labelled file) with no audio stream at all. ffmpeg
    # answered the extract with exit 234 and "Output file does not contain any
    # stream … Error opening output files: Invalid argument", which the dub
    # page showed verbatim and which read as a disk/permission problem.
    "NO_AUDIO_TRACK": "Check that the file plays with sound in a media player. If its audio is in a separate file, choose that file instead, or merge the audio into the video first.",
    # The ASR engine (e.g. a whisper.cpp build without language metadata)
    # reported no language. Batch has no source picker, so Dubbing is the place
    # to choose one; guessing English would translate the wrong language.
    "SOURCE_LANGUAGE_REQUIRED": "Open the video in Dubbing, choose its source language and translate there, or pick a speech recognition model in Model Catalogue that detects the spoken language.",
    "INVALID_MEDIA_FILE": "Check the source in a media player. If it cannot play, wait for the download or copy to finish, free disk space if needed, then download a fresh copy and upload it again.",
    # #2929/#2678: the voice has no transcript and no speech-to-text model is
    # installed to produce one, so the only advice that works is one of those two.
    "REFERENCE_STT_MISSING": "This voice has no transcript, and no speech-to-text model is installed to write one. Type what the reference clip says into the transcript box (clips up to 20 seconds), or install a speech-to-text model in Model Catalogue (Whisper is a good default), select it, then generate again.",
    # A Python package the engine imports is absent from VoiceStudio's
    # environment. Not memory, not the GPU, not the network.
    "ENGINE_DEPENDENCY_MISSING": "A Python package this engine needs is not installed in VoiceStudio's environment, so the engine could not start. Open Model Catalogue, select the engine and use Install / Repair, then restart VoiceStudio. If it still fails, switch to another engine and include the engine name in your report.",
    # HF_MIRROR_UNREACHABLE has a DYNAMIC hint (it names the configured mirror)
    # — see hf_mirror_hint(); build_failure special-cases it.
}


# ── HF mirror connectivity (#874) ────────────────────────────────────────────
# When a non-default HF_ENDPOINT (a mirror, e.g. hf-mirror.com — set via
# Settings → Models → Hugging Face mirror) is configured and a model
# download/load fails with a connectivity error, the raw transformers/hf_hub
# message ("We couldn't connect to 'https://hf-mirror.com' to load the files…")
# gives the user no next step. This is the single classifier for that class,
# shared by every surface: build_failure() (model status, dub/task events),
# the global 500 handler (main.py — covers /generate and every other route
# that can leak a model-load error), and the model-install SSE
# (setup/download.py).

_OFFICIAL_HF_ENDPOINTS = {"https://huggingface.co", "https://hf.co"}


#: REFERENCE_STT_MISSING also covers "the user turned speech to text off", where
#: installing a model is the wrong advice. Clients recognise this wording.
_STT_TURNED_OFF = "because speech to text is turned off"
_REFERENCE_STT_OFF_HINT = (
    f"This voice has no transcript, and none can be written {_STT_TURNED_OFF}. "
    "Type what the reference clip says into the transcript box, or turn speech to "
    "text on in Settings > Models > Speech to text, then generate again."
)


def public_hint_for_failure(topic: str, error: object) -> str:
    """:func:`public_hint_for_topic`, for the cause ``error`` names."""
    if topic == "REFERENCE_STT_MISSING" and _STT_TURNED_OFF in str(error).lower():
        return _REFERENCE_STT_OFF_HINT
    return public_hint_for_topic(topic)


def public_hint_for_topic(topic: str) -> str:
    """Data-independent response guidance for a stable failure topic."""
    if topic == "HF_MIRROR_UNREACHABLE":
        return (
            "Check Settings → Models → Hugging Face mirror, restore the official "
            "endpoint, and retry."
        )
    return _HINTS.get(topic, "")

# Connectivity signatures across the layers an HF download failure surfaces
# from: transformers' wording, huggingface_hub errors, requests/urllib3, and
# raw socket/DNS failures (Linux/macOS/Windows variants).
_HF_CONNECTIVITY_SIGNATURES = (
    "couldn't connect to",             # transformers: "We couldn't connect to '<endpoint>' …"
    "could not connect to",
    "connection error",                # huggingface_hub / requests
    "connection refused",
    "connection reset",
    "connection aborted",
    "max retries exceeded",            # urllib3 via requests
    "failed to establish a new connection",
    "name or service not known",       # Linux DNS
    "temporary failure in name resolution",
    "nodename nor servname provided",  # macOS DNS
    "getaddrinfo failed",              # Windows DNS
    "timed out",
    "an error happened while trying to locate the file on the hub",  # LocalEntryNotFoundError
    "we cannot find the requested files",                            # LocalEntryNotFoundError
    "trying to locate the files on the hub",                         # the same, for a snapshot
    "network is unreachable",
    "no route to host",
    # Windows says it in its own words and in the user's language; the number stays:
    # network/host unreachable, aborted, reset, timed out, refused, name lookup.
    "winerror 10051", "winerror 10053", "winerror 10054", "winerror 10060",
    "winerror 10061", "winerror 10065", "winerror 11001", "winerror 11002", "winerror 11004",
    # #1224: a TRUNCATED download — the server closed mid-body, so the client
    # got fewer bytes than Content-Length promised. httpx words it "peer closed
    # connection without sending complete message body"; urllib3/http.client
    # raise IncompleteRead. This is as transient as a refused connection and
    # must retry — a 4.6 GB model that dies at 4.0 GB used to abort the whole
    # install (and, on the reporter's 16 GB Mac, take the process with it).
    "peer closed connection",
    "incomplete message body",
    "incompleteread",
    "incomplete read",
    "connection broken",               # urllib3 ProtocolError wrapper
    "response ended prematurely",
)

# The failure must also be Hugging-Face-shaped — the configured endpoint/host
# named in the message, or HF-download wording — so a random socket error
# (e.g. a local LLM provider being down) doesn't get the mirror hint just
# because a mirror happens to be configured.
_HF_CONTEXT_MARKERS = (
    "huggingface",
    "hf_hub",
    "hf-hub",
    "load the files",          # transformers
    "cached files",            # transformers
    "the requested files",     # LocalEntryNotFoundError
    "locate the file on the hub",
    "snapshot_download",
)


_DISK_FULL_SIGNATURES = (
    "no space left",
    # Linux says "Disk quota exceeded"; macOS says "Disc quota exceeded".
    "disk quota exceeded", "disc quota exceeded",
    "not enough space on the disk",
    "database or disk is full",  # SQLite
)
# The numeric spellings, bounded so ``[WinError 390]`` / ``[Errno 280]`` never
# match. Windows ERROR_DISK_FULL (112) and ERROR_HANDLE_DISK_FULL (39); ENOSPC
# is 28 on every platform this app ships on.
_DISK_FULL_CODE_RE = re.compile(r"\berrno 28\b|\bwinerror (?:112|39)\b")


def _has_disk_full_signature(low: str) -> bool:
    return any(sig in low for sig in _DISK_FULL_SIGNATURES) or bool(_DISK_FULL_CODE_RE.search(low))
# EDQUOT is 122 on Linux and 69 on macOS (absent on Windows) — use the platform's.
_DISK_FULL_ERRNOS = frozenset(
    n for n in (getattr(errno, "ENOSPC", None), getattr(errno, "EDQUOT", None)) if n is not None
)


def is_disk_full_error(reason: "BaseException | str | None") -> bool:
    """True when a failure is the volume being full (ENOSPC/EDQUOT, WinError
    112/39). ``classify`` names it DISK_FULL; install/download paths use it to
    stop retrying.

    Accepts an exception (checks ``errno``/``winerror`` through the
    ``__cause__``/``__context__`` chain, so a wrapped ``OSError`` still counts) or
    the text of one. Disk-full is not transient: retrying with backoff only
    delays the message, and the generic "network hiccup" hints are wrong for it.
    Never raises."""
    try:
        if isinstance(reason, BaseException):
            seen: set[int] = set()
            exc: "BaseException | None" = reason
            while exc is not None and id(exc) not in seen:
                seen.add(id(exc))
                if getattr(exc, "errno", None) in _DISK_FULL_ERRNOS or getattr(exc, "winerror", None) in (39, 112):
                    return True
                if _has_disk_full_signature(str(exc).lower()):
                    return True
                exc = exc.__cause__ or exc.__context__
            return False
        return _has_disk_full_signature((reason or "").lower())
    except Exception:
        return False


def reraise_disk_full(exc: BaseException) -> None:
    """Raise ``exc`` again when the disk is full, else return.

    For routes that answer their own short message: the app's error handler names
    a full disk and says where to free space, which "failed to save" does not.
    """
    if is_disk_full_error(exc):
        raise exc


def is_hf_connectivity_error(reason: Optional[str]) -> bool:
    """True when *reason* looks like a network/connectivity failure of an HF
    download (DNS, refused/reset connections, timeouts, hub locate errors).

    Signature match only — callers already in a download context (the model
    install worker, the cache auto-repair, the endpoint failover in
    services.endpoint_race) don't need the HF-context markers that
    ``hf_mirror_hint`` requires. Never raises."""
    low = (reason or "").lower()
    return any(sig in low for sig in _HF_CONNECTIVITY_SIGNATURES)


def configured_hf_mirror() -> str:
    """The non-default Hugging Face endpoint (mirror) in effect, or "".

    Same resolution the download paths use: ``HF_ENDPOINT`` env (what
    Settings → Models → Hugging Face mirror persists via user_env, and what
    the HF libraries read) with the ``hf_endpoint`` pref as fallback
    (mirrors setup/download.py's ``prefs.resolve``). Never raises.
    """
    ep = (os.environ.get("HF_ENDPOINT") or "").strip()
    if not ep:
        try:
            from core import prefs

            ep = str(prefs.get("hf_endpoint", "") or "").strip()
        except Exception:
            ep = ""
    ep = ep.rstrip("/")
    if not ep or ep.lower() in _OFFICIAL_HF_ENDPOINTS:
        return ""
    return ep


def hf_mirror_hint(reason: Optional[str]) -> str:
    """Actionable hint when ``reason`` is an HF-download connectivity failure
    and a non-default mirror endpoint is configured; "" otherwise.

    The hint names the configured mirror, says it may be down, points at the
    setting (Settings → Models → Hugging Face mirror; during first-run the
    wizard renders its own inline picker), and suggests the official endpoint
    when the model isn't cached yet. Model *downloads* pick up a mirror change
    immediately (PUT /hf-mirror updates os.environ and the download paths
    resolve the endpoint per call) — only transformers-side model *loads*,
    which read HF_ENDPOINT at import time, still need a restart, so restart is
    framed as the fallback when a retry still fails. Never raises.
    """
    mirror = configured_hf_mirror()
    if not mirror:
        return ""
    low = (reason or "").lower()
    if not is_hf_connectivity_error(low):
        return ""
    try:
        host = (urlsplit(mirror).netloc or "").lower()
    except Exception:
        host = ""
    if not (
        mirror.lower() in low
        or (host and host in low)
        or any(m in low for m in _HF_CONTEXT_MARKERS)
    ):
        return ""
    return (
        f"Your Hugging Face mirror is set to {mirror}, which couldn't be "
        "reached — the mirror may be down or blocked on your network. If the "
        'model isn\'t in your local cache yet, switch to "Hugging Face '
        '(official)" in Settings → Models → Hugging Face mirror — during '
        "first-run setup, use the mirror picker right on this screen — or "
        "wait for the mirror to recover, then retry: downloads pick up a "
        "mirror change immediately. If a retry still fails after switching, "
        "restart VoiceStudio."
    )


def append_hf_mirror_hint(text: str) -> str:
    """``"{text} — {hint}"`` when the mirror-connectivity class applies;
    ``text`` unchanged otherwise. For surfaces that hand a raw error string to
    the UI (the global 500 handler, the model-install SSE). Never raises."""
    try:
        hint = hf_mirror_hint(text)
    except Exception:
        return text
    return f"{text} — {hint}" if hint else text


# Classes whose hint is safe to attach on the CONTEXT-FREE surfaces (the
# global 500 handler in main.py, the model-install SSE in setup/download.py),
# where all we have is a raw error string with no stage. Only classes whose
# classify() trigger is unmistakable belong here — e.g. VIDEO_DOWNLOAD_NETWORK
# must NOT be added: its bare "timed out" trigger would stamp a "video server"
# hint on a model-load timeout that leaks through the 500 handler.
_CONTEXT_FREE_HINT_CLASSES = frozenset({
    # Device allocator signatures are specific enough to attach the shared
    # recovery without exposing CUDA's process table or filesystem paths.
    "GPU_OOM",
    # #2462: an allocator/OS "not enough memory" string — a machine signature
    # nothing else produces, and the ONLY memory class a CPU-only host can
    # produce. Without it, every OOM on a machine with no GPU reached the user
    # as the bare "Generation failed. Check the selected engine and try
    # again." with no hint, and the reporter could only file a RuntimeError.
    "HOST_MEMORY_EXHAUSTED",
    # Matched on the OS's own errno/winerror (ENOSPC, EDQUOT, WinError 112/39)
    # or its fixed "no space left on device" wording — nothing else produces
    # them. Without it a full disk reached every context-free surface (the
    # global 500 handler, the streaming frame) as the bare "VoiceStudio hit an
    # internal error" even though the error journal already named DISK_FULL.
    "DISK_FULL",
    # CUDA's own "no kernel image is available" sentence: only a torch build
    # lacking kernels for this GPU's architecture produces it.
    "GPU_ARCH_UNSUPPORTED",
    # Needs both a Windows DLL-loader signature and a torch file name.
    "TORCH_DLL_LOAD_FAILED",
    # Keyed on the numeric WinError (4551/1260), which no other failure
    # raises; previously only the non-streaming path surfaced its hint.
    "WINDOWS_APP_CONTROL_BLOCKED",
    # Matched on SOURCE_LANGUAGE_REQUIRED_MESSAGE, a sentence this app writes
    # itself (SourceLanguageRequiredError), so no foreign text can claim it.
    # It is terminal, and a terminal class without its hint would end a render
    # while explaining nothing.
    "SOURCE_LANGUAGE_REQUIRED",
    # Keyed on the audio library's name or the audio-write marker in
    # ``audio_io``; the desktop app already sends this topic to Settings ->
    # Storage.
    "AUDIO_IO_FAILED",
    "SOCKS_PROXY_SUPPORT_MISSING",
    "SSL_HANDSHAKE_FAILURE",
    # Its trigger is an exact OpenSSL string, so it cannot be confused with
    # another failure the way a bare "timed out" could.
    "TLS_CONNECTION_DROPPED",
    # Requires the exact httpx closed-client wording AND an import/transformers
    # term together, so it cannot fire on an unrelated failure (#1347).
    "MODEL_DOWNLOAD_INTERRUPTED",
    # #1334: triggered by WinError/os error 1455 or the literal "paging file is
    # too small" — both unmistakable. It reached /generate as a bare 500
    # carrying only the OS sentence, so the reporter had no way to know it was
    # a Windows virtual-memory setting rather than a connectivity problem, and
    # the detailed hint we already had for it never reached them.
    "WINDOWS_PAGING_FILE_TOO_SMALL",
    # #1957: triggered by WinError 448 or the literal "untrusted mount
    # point" — both unmistakable, and it reaches the user as a bare
    # download failure with only the OS sentence attached.
    "WINDOWS_UNTRUSTED_MOUNT",
    # #1826: torch's own conv wording, which nothing else produces, and it
    # reaches the user through the generic 500.
    "INPUT_TOO_SHORT",
    # #1879: matched on wording no other failure produces, and it reaches the
    # user as a bare 400 carrying only the library sentence.
    "CLONE_REFERENCE_MISSING",
    # Its trigger is a VoiceStudio-authored sentence — "the TTS model cache
    # for … is incomplete" plus "could not be auto-repaired" / "weights
    # missing" — so it cannot be produced by an unrelated library. The 500
    # handler is the surface a corrupt cache actually reaches, and dropping
    # its hint there would leave the user with no way to know a redownload
    # is the fix.
    "MODEL_CACHE_CORRUPT",
    # Triggered by a VoiceStudio-authored sentence or ffmpeg's own no-stream
    # wording; it reaches the user through an upload's error response.
    "NO_AUDIO_TRACK",
    # Each is matched on wording only that failure produces: a Python
    # ModuleNotFoundError sentence and VoiceStudio's own reference-transcript
    # sentence.
    "ENGINE_DEPENDENCY_MISSING",
    "REFERENCE_STT_MISSING",
})


# Classes where retrying the identical request cannot help: the cause is the
# build, the device choice, an OS policy, or content that is simply absent.
# Each member must also be in _CONTEXT_FREE_HINT_CLASSES, otherwise a render
# would be declared final without saying why. Disk space and memory can
# recover, so AUDIO_IO_FAILED / GPU_OOM / HOST_MEMORY_EXHAUSTED stay out.
_TERMINAL_FAILURE_CLASSES = frozenset({
    "GPU_ARCH_UNSUPPORTED",
    "WINDOWS_APP_CONTROL_BLOCKED",
    "NO_AUDIO_TRACK",
    "SOURCE_LANGUAGE_REQUIRED",
    "ENGINE_DEPENDENCY_MISSING",
    "REFERENCE_STT_MISSING",
})


def is_terminal_failure_topic(topic: str | None) -> bool:
    """True when ``topic`` names a failure that a retry will reproduce."""
    try:
        return isinstance(topic, str) and topic in _TERMINAL_FAILURE_CLASSES
    except Exception:
        return False


def append_hint(text: str) -> str:
    """``"{text} — {hint}"`` for raw-string surfaces (the global 500 handler,
    the model-install SSE): the dynamic mirror hint (#874) when that class
    applies, else a context-free static class hint (#959). ``text`` unchanged
    otherwise — a no-op for every other error. Never raises."""
    try:
        hint = hf_mirror_hint(text)
        if not hint:
            topic = classify(text)
            if topic in _CONTEXT_FREE_HINT_CLASSES:
                hint = _HINTS.get(topic, "")
    except Exception:
        return text
    return f"{text} — {hint}" if hint else text


_GPU_OOM_SIGNATURES = (
    "cuda out of memory",
    "cuda error: out of memory",
    "cuda_error_out_of_memory",
    "mps backend out of memory",
    "hip out of memory",
    "out of memory on device",
    "xpu out of memory",           # torch's Intel XPU caching allocator
    "out_of_device_memory",        # Intel XPU driver: UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY
)


def is_gpu_oom(error: BaseException | str) -> bool:
    """Recognize device OOMs through wrappers without importing torch."""
    pending: list[BaseException] = [error] if isinstance(error, BaseException) else []
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if type(current).__name__ == "OutOfMemoryError":
            return True
        if any(signature in str(current).lower() for signature in _GPU_OOM_SIGNATURES):
            return True
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    if isinstance(error, str):
        return any(signature in error.lower() for signature in _GPU_OOM_SIGNATURES)
    return False


# Host-RAM exhaustion — the machine ran out of system memory, not a GPU (#2462).
# Every entry is a machine string from an allocator or the OS, never a phrase a
# dependency writes in prose: attaching a "free some RAM" remedy to an unrelated
# failure is the #1943 failure mode, and the trigger has to be as unmistakable
# as the device signatures above are.
_HOST_OOM_SIGNATURES = (
    # torch's own CPU allocator, which is what a CPU render produces:
    #   RuntimeError: [enforce fail at alloc_cpu.cpp:117] . DefaultCPUAllocator:
    #   not enough memory: you tried to allocate 2000000000 bytes.
    "defaultcpuallocator: not enough memory",
    "not enough memory: you tried to allocate",
    # c10/ATen allocation failures.
    "can't allocate memory",
    "cannot allocate memory",
    # std::bad_alloc — the C++ allocator's own exception, which arrives as a
    # RuntimeError because torch wraps it.
    "std::bad_alloc",
    # Windows WinError 8. Deliberately NOT matched on a bare "not enough
    # memory": the paging-file class (WinError 1455, "the paging file is too
    # small for this operation to complete") has its own, more specific remedy
    # and must keep it.
    "not enough memory to continue the execution of the program",
    # The same condition by its number, which survives a localized OS message
    # (ERROR_NOT_ENOUGH_MEMORY = 8, "Not enough memory resources are available
    # to process this command"). Bracketed so WinError 80/87/1455 never match.
    "[winerror 8]",
)


def is_host_oom(error: BaseException | str) -> bool:
    """Recognize host-RAM exhaustion through wrappers without importing torch.

    The twin of :func:`is_gpu_oom` for the other memory device. Kept separate
    rather than folded into that one because the recovery differs: freeing
    VRAM cannot help a machine with no GPU, and the existing OOM retry in
    ``tts_backend`` calls ``free_vram()`` — advice a CPU-only host cannot
    follow (#2462). Never raises.
    """
    pending: list[BaseException] = [error] if isinstance(error, BaseException) else []
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        # isinstance, so a MemoryError subclass raised to explain itself (the
        # reference-encode preflight, #3340) keeps the host-RAM remedy.
        if isinstance(current, MemoryError):
            return True
        # OSError.winerror carries the number even when the text is localized.
        if getattr(current, "winerror", None) == 8:
            return True
        if any(signature in str(current).lower() for signature in _HOST_OOM_SIGNATURES):
            return True
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    if isinstance(error, str):
        return any(signature in error.lower() for signature in _HOST_OOM_SIGNATURES)
    return False


# The Windows loader's own failures: module/procedure not found (126/127), DLL
# initialisation failed (1114), not a valid image (193), and Python's wordings.
_DLL_LOAD_RE = re.compile(
    r"\[winerror (?:126|127|193|1114)\]|dll load failed|\(or one of its dependencies\)"
)
# A policy block or a full paging file also fails a DLL load; each has its own fix.
_DLL_OTHER_CAUSE_RE = re.compile(
    r"\[winerror (?:4551|1260|1455)\]|os error 1455|application control policy|paging file is too small"
)


def is_torch_dll_failure(error: BaseException | str) -> bool:
    """True when Windows could not load one of PyTorch's native libraries.

    Walks the cause chain: transformers reports this as a lazy-import error and
    keeps the DLL failure underneath. Never raises.
    """
    links, seen = [], set()
    pending = [error]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        # ImportError.name / .path name the module ("torch._C") when the text does not.
        links.append(" ".join(
            str(part) for part in (
                current, getattr(current, "name", ""), getattr(current, "path", ""),
            ) if part
        ).lower())
        if isinstance(current, BaseException):
            pending.extend((current.__cause__, current.__context__))
    if any(_DLL_OTHER_CAUSE_RE.search(text) for text in links):
        return False
    # TorchCodec is not PyTorch: its libraries fail to load when FFmpeg is missing.
    return any(
        _DLL_LOAD_RE.search(text) and "torch" in text and "torchcodec" not in text
        for text in links
    )


def classify(reason: BaseException | str) -> str:
    """Map a failure reason to a docs-taxonomy key, or "" when unknown.

    Heuristic substring match — mirrors the frontend ``classifyError`` so the
    backend log / diagnostic names the same class the UI deeplink will use.

    Accepts an exception as well as a message (#2462). A message is all the
    older callers have and all most rules need, but the memory classes cannot
    work from one: a bare ``MemoryError()`` has an EMPTY message, and
    ``generation._oom_friendly_reraise`` replaces the allocator's own wording
    with its own "ran out of memory" prose. In both cases ``str(exc)`` carries
    no allocator signature, so the failure that IS a host OOM classifies to
    nothing and the user gets the floor message. The exception's TYPE, and the
    originals re-raised behind it, are the only evidence left — so when handed
    one, the two chain-walking memory helpers get first refusal on it and the
    message rules run on ``str(exc)`` exactly as before.
    """
    if isinstance(reason, BaseException):
        # GPU first, so a real device OOM keeps GPU_OOM (and its VRAM remedy)
        # even when the host was short too — same precedence as the message
        # path below, so passing an exception can never disagree with a string.
        if is_gpu_oom(reason):
            return "GPU_OOM"
        if is_host_oom(reason):
            return "HOST_MEMORY_EXHAUSTED"
        # The errno/winerror of a disk-full OSError (anywhere in the chain)
        # survives an exception whose message was replaced or localized.
        disk_full = is_disk_full_error(reason)
        if not disk_full and is_torch_dll_failure(reason):
            return "TORCH_DLL_LOAD_FAILED"
        # Every other rule is a message rule; unchanged behavior from here.
        reason = str(reason)
    else:
        disk_full = False
    low = (reason or "").lower()
    if is_gpu_oom(low):
        return "GPU_OOM"
    # #2462: the host itself ran out of RAM. After the device branch above, so a
    # real GPU OOM keeps GPU_OOM (and its VRAM remedy) rather than being told to
    # close memory-heavy apps; before everything else, because on a CPU-only
    # machine this is the ONLY memory class that can occur and it used to fall
    # all the way through to the unclassified floor message.
    if is_host_oom(low):
        return "HOST_MEMORY_EXHAUSTED"
    # The volume is full (ENOSPC/EDQUOT, WinError 112/39). After the memory
    # classes, which name RAM rather than disk; before every message rule, so a
    # path in the OS sentence (an AppImage mount, a "quarantine" folder) or an
    # engine/transformers wording around it can never claim the failure. The
    # one exception is a video download, whose own class names the job folder
    # it could not write (#1225) — a strictly more specific remedy.
    if (disk_full or is_disk_full_error(low)) and not _is_download_write_refusal(reason, low):
        return "DISK_FULL"
    # The CUDA runtime's wording for "this torch build has no kernels for the
    # GPU's compute capability". Placed after the memory/disk classes so real
    # resource pressure keeps its own class.
    if "no kernel image is available" in low:
        return "GPU_ARCH_UNSUPPORTED"
    # Before the errno / "invalid argument" rules: ffmpeg's no-stream failure
    # ends in "Error opening output files: Invalid argument", which is not an
    # OS write refusal and must not be handed the TEMP-folder remedy.
    if NO_AUDIO_TRACK_MESSAGE.lower() in low or is_no_audio_stream_stderr(low):
        return "NO_AUDIO_TRACK"
    if INVALID_MEDIA_FILE_MESSAGE.lower() in low:
        return "INVALID_MEDIA_FILE"
    if SOURCE_LANGUAGE_REQUIRED_MESSAGE.lower() in low:
        return "SOURCE_LANGUAGE_REQUIRED"
    if is_torch_dll_failure(low):
        return "TORCH_DLL_LOAD_FAILED"
    if "pkg_resources" in low:
        return "PKG_RESOURCES_MISSING"
    if "quarantine" in low or "is damaged" in low or "gatekeeper" in low:
        return "GATEKEEPER_QUARANTINE"
    if "webkit" in low or "white screen" in low or "dmabuf" in low or "appimage" in low:
        return "APPIMAGE_WEBKIT_WHITESCREEN"
    if (
        "gated" in low
        or "share your contact" in low
        or "access agreement" in low
        or "access conditions" in low
        # pocket-tts' own wording when the gated cloning weights are missing.
        or "weights for the model with voice cloning" in low
    ) and ("pocket" in low or "kyutai" in low):
        return "POCKETTTS_GATED_WEIGHTS"
    diarisation = any(marker in low for marker in (
        "pyannote", "diarization", "diarisation", "sortformer",
    ))
    access_failure = any(marker in low for marker in (
        "gated", "unauthorized", "forbidden", "401", "403",
        "accept the", "license", "user conditions",
    ))
    if diarisation and not access_failure:
        if any(marker in low for marker in (
            "files are missing", "files are missing or incomplete",
            "filenotfounderror", "localentrynotfounderror", "model is missing",
        )):
            return "DIARIZATION_MODEL_MISSING"
        if any(marker in low for marker in ("failed to load", "load failed", "runtime failed")):
            return "DIARIZATION_LOAD_FAILED"
    if diarisation and access_failure:
        return "PYANNOTE_LICENSE_REQUIRED"
    # Any other gated repo (Sesame CSM's prompts, Llama tokenizers, ...) is a
    # token/access problem for THAT model. Sending it to the pyannote class
    # told users to accept diarisation licenses for a TTS model; error_journal
    # already files GatedRepoError under HF_AUTH_FAILED.
    if "gatedrepoerror" in low or ("gated" in low and ("repo" in low or "model" in low)):
        return "HF_AUTH_FAILED"
    if "accept the" in low:
        return "PYANNOTE_LICENSE_REQUIRED"
    # ASR robustness (#551 / #549): name the class so the no-segments toast is
    # actionable. Place before the generic returns so a compute-type/transformers
    # failure gets its hint rather than falling through to "".
    if "compute type" in low or "efficient float16" in low:
        return "COMPUTE_TYPE_UNSUPPORTED"
    # #763: a bare OS-level EINVAL ("[Errno 22] Invalid argument") while writing
    # the per-chunk temp WAV for transcription (tempfile.NamedTemporaryFile /
    # soundfile.write on the system temp dir) used to collapse into a dead-end
    # "produced no segments. [Errno 22] Invalid argument" toast with no next
    # step. errno 22 is EINVAL on every platform; in this path it's almost always
    # a temp dir that's missing, read-only, on a full/removed drive, or blocked
    # by antivirus. Name the class so build_failure attaches an actionable hint
    # instead of a raw errno. Matching the errno (not the generic "invalid
    # argument" wording) keeps this from mislabelling unrelated failures; the
    # transformers "errno 2" rule below is unaffected — it also requires the
    # transformers + site-packages markers, which this signature lacks.
    # #1225: the same errno raised by the DUB video download is a different
    # class with a different remedy — the failing directory is the job folder
    # under the VoiceStudio data dir, not the system temp dir. Checked first so
    # a download's errno 22 stops being handed the transcribe path's
    # "check your TEMP folder" hint, which sends the user to the wrong place.
    if _is_download_write_refusal(reason, low):
        return "VIDEO_DOWNLOAD_OS_ERROR"
    # #1256: a third-party library shelled out to `ffprobe`/`ffmpeg` BY NAME and
    # the OS had nothing to run. VoiceStudio's own code always resolves the
    # bundled sidecar explicitly, so this only ever comes from a dependency —
    # which meant it arrived with no class at all and the user was told the
    # engine "stopped with an error VoiceStudio doesn't recognize". Checked
    # before the generic errno-2 rules, which would otherwise claim it.
    if _is_missing_media_tool(low):
        return "MEDIA_TOOL_MISSING"
    # #1251: Windows refused to map the model because the PAGING FILE is too
    # small. The generate path already counted this as an OOM, but that hint
    # ("close other apps, use a lighter engine") is the wrong remedy — the
    # machine had 32 GB of RAM. Matched on the numeric code too, since the OS
    # translates the message text, and in both the Python (`[WinError 1455]`)
    # and Rust (`os error 1455`, from the safetensors mmap) spellings.
    if "1455" in low and ("winerror" in low or "os error" in low):
        return "WINDOWS_PAGING_FILE_TOO_SMALL"
    if "paging file is too small" in low:
        return "WINDOWS_PAGING_FILE_TOO_SMALL"
    if "errno 22" in low:
        return "OS_INVALID_ARGUMENT"
    # An HF cache whose snapshot entries don't resolve (dangling symlinks /
    # zero-byte stand-ins) or which is simply missing its weight shard.
    # model_manager self-heals this (delete broken entries → snapshot_download
    # → retry once); the class here covers the raw transformers wordings (any
    # load surface can leak them) and VoiceStudio's own repair messages, so the
    # user-facing error and the auto bug report name the class and its
    # automatic repair.
    if (
        is_incomplete_cache_message(low)
        or is_corrupt_weights_message(low)
        or "broken file link" in low
        or (
            "the tts model cache for" in low
            and "is incomplete" in low
            and (
                "could not be auto-repaired" in low
                or "weights missing" in low
            )
        )
    ):
        return "MODEL_CACHE_CORRUPT"
    # #1347: an import that failed because its DOWNLOAD died is a network
    # problem wearing an import problem's clothes. The reporter's message named
    # AutoFeatureExtractor *and* carried "Cannot send a request, as the client
    # has been closed" (#880) — TRANSFORMERS_IMPORT won on the former and told
    # them to reinstall transformers, which cannot fix a dropped connection.
    # Checked BEFORE the import rules so the cause beats the symptom.
    # Requires the closed-client wording itself, not merely "cannot send a
    # request" (CodeRabbit): the latter is generic enough to appear in an
    # unrelated failure that also mentions an import, and overriding
    # TRANSFORMERS_IMPORT there would replace correct reinstall advice with a
    # "just retry" that never succeeds — the same defect in the other
    # direction.
    if "client has been closed" in low and (
        "import" in low or "transformers" in low or "autofeatureextractor" in low
    ):
        return "MODEL_DOWNLOAD_INTERRUPTED"
    if (
        "could not import module" in low
        or "autofeatureextractor" in low
        # A corrupted/incomplete transformers install: a model load lazily
        # resolves a module file that's MISSING from site-packages (an
        # interrupted `uv sync`, antivirus removal, or a partial update), e.g.
        # `[Errno 2] No such file or directory:
        #  '.../site-packages/transformers/models/qwen3/modeling_qwen3.py'`.
        # That's a FileNotFoundError, not an ImportError, so the matches above
        # miss it and the user got a useless "try restarting". Substring-match
        # the package + the missing-file signal (separately, so it works on both
        # POSIX `/` and Windows `\` paths).
        or (
            ("no such file" in low or "errno 2" in low)
            and "transformers" in low
            and "site-packages" in low
        )
    ):
        return "TRANSFORMERS_IMPORT"
    # #959: httpx raises ImportError AT CLIENT CONSTRUCTION ("Using SOCKS
    # proxy, but the 'socksio' package is not installed. Make sure to install
    # httpx using `pip install httpx[socks]`.") when ALL_PROXY/HTTPS_PROXY is
    # socks5:// and socksio isn't importable. It surfaced from
    # huggingface_hub's get_session() inside model load — a bare 500 on
    # /generate with no next step. Checked BEFORE the HF-auth/mirror rules so
    # a message that also carries HF wording still names this class.
    if "socks proxy" in low or "socksio" in low:
        return "SOCKS_PROXY_SUPPORT_MISSING"
    # #976: a TLS handshake failing AFTER the TCP connection succeeds — the
    # signature of a corporate/antivirus proxy that TLS-inspects traffic and
    # re-signs certificates with a CA the OS trusts but Python's bundled
    # certifi list doesn't (a different failure mode from #984's TCP-level
    # "can't reach the host at all"). Requires "ssl" plus a handshake/cert-
    # verify marker so a generic connection error isn't mislabelled.
    # Check the dropped-connection shape FIRST: its text also contains "ssl",
    # and the handshake branch below would otherwise claim it and hand out
    # proxy/certifi advice for a socket that was simply cut (#1301).
    # Requires an "ssl" marker as well: "unexpected EOF" on its own is a phrase
    # a parser or an unrelated transport can also produce, and stamping the TLS
    # taxonomy on those would hand out VPN/proxy advice for something else
    # entirely. The OpenSSL text always carries the marker.
    if "ssl" in low and (
        "unexpected_eof_while_reading" in low
        or "eof occurred in violation of protocol" in low
    ):
        return "TLS_CONNECTION_DROPPED"
    if "ssl" in low and (
        "handshake" in low
        or "certificate verify failed" in low
        or "sslv3_alert" in low
        or "sslcertverificationerror" in low
    ):
        return "SSL_HANDSHAKE_FAILURE"
    # A bare 401 is no longer sufficient evidence on its own. It used to
    # satisfy BOTH halves of this condition, which made the `and` vacuous, so
    # any message containing those three digits — a path, a byte count, an id
    # — classified as an auth failure by itself. CI hit it when pytest's
    # numbered temp directory reached `pytest-401` and an audio-save error
    # came back as "set a valid HF_TOKEN". A real 401 always arrives with the
    # word Unauthorized or an HF URL beside it, so requiring that costs
    # nothing and closes the class.
    has_401 = _HTTP_401.search(low) is not None
    if ("huggingface" in low or "hf_token" in low or "unauthorized" in low) and (
        "token" in low or "auth" in low or has_401 or "unauthorized" in low
    ):
        return "HF_AUTH_FAILED"
    # #874: a model download that failed because the CONFIGURED HF mirror is
    # unreachable. Env-aware by design — the class only exists when a
    # non-default HF_ENDPOINT is configured. Checked BEFORE the video-download
    # network class so a model download's "timed out"/"connection reset"
    # names the mirror instead of the "video server".
    if hf_mirror_hint(reason):
        return "HF_MIRROR_UNREACHABLE"
    # Video download (#554/#536): a non-downloadable URL shape vs a transient
    # network drop — both previously surfaced as a bare yt-dlp string with no
    # next step. UNSUPPORTED first (more specific) so "Unable to download video:
    # Broken pipe" still classifies as a network blip.
    if "unsupported url" in low or "no video formats" in low or "is not a valid url" in low:
        return "UNSUPPORTED_VIDEO_URL"
    # #1254: reported as intermittent — the same URL failed, then succeeded on
    # a retry. That is a per-player-client format set, not real DRM, so the
    # download path now escalates the client the way it does for a 403. If
    # every client still says DRM, the video genuinely can't be fetched and the
    # user needs to hear that rather than retry a fourth time.
    # #2034: YouTube's anti-automation wall. Not transient and not a
    # player-client format set, so it must reach neither the network retry
    # nor the 403 client escalation; the remedy is signed-in cookies.
    if "not a bot" in low and ("sign in" in low or "cookies" in low):
        return "VIDEO_DOWNLOAD_BOT_CHECK"
    if "drm protected" in low or "drm-protected" in low:
        return "VIDEO_DRM_PROTECTED"
    if (
        "broken pipe" in low
        or "connection reset" in low
        or "unable to download video" in low
        or "remote end closed" in low
        or "timed out" in low
        or "the page needs to be reloaded" in low
    ):
        return "VIDEO_DOWNLOAD_NETWORK"
    # #1227: Windows Smart App Control / WDAC / AppLocker refused to load a
    # file the app needs. Matched on the numeric codes (locale-independent —
    # the OS translates the message text) plus the English policy phrase.
    if (
        "[winerror 4551]" in low
        or "[winerror 1260]" in low
        or "application control policy" in low
    ):
        return "WINDOWS_APP_CONTROL_BLOCKED"
    # #1957: the path to a download or output file crosses a mount point
    # Windows will not traverse (Dev Drive, mounted VHD/ReFS, a junction into
    # another profile). Matched on the numeric code first because the OS
    # translates the sentence, with the English phrase as a fallback.
    if "[winerror 448]" in low or "untrusted mount point" in low:
        return "WINDOWS_UNTRUSTED_MOUNT"
    # #1826: a degenerate-length input reaches a conv layer whose kernel is
    # wider than the tensor, and torch says so in its own terms — "Calculated
    # padded input size per channel: (1). Kernel size: (2). Kernel size can't
    # be greater than actual input size". That arrived doubly wrapped in
    # "Underlying error:" and told the user nothing they could act on, when
    # the fix is simply "type more than one character".
    if "kernel size can't be greater than actual input size" in low or (
        "calculated padded input size per channel" in low
    ):
        return "INPUT_TOO_SHORT"
    # #1879: mlx-audio (and the Chatterbox-family models under it) raise a
    # bare ValueError naming their own parameters — "No conditionals
    # available. Either provide audio_prompt/audio_prompt_sr ... or ensure
    # conds.safetensors is in the model directory." The generate route passed
    # that straight through as the 400 detail, so the user was told to supply
    # an argument they have no way to name and to check for a file they have
    # never heard of. What actually happened is "you asked to clone without a
    # reference clip".
    if "no conditionals available" in low or (
        "audio_prompt" in low and "conds.safetensors" in low
    ):
        return "CLONE_REFERENCE_MISSING"
    # #1221: libsndfile failed an OS-level audio read/write. Its own wording is
    # a bare "System error.", so match the library name — audio_io already
    # prefixes the target path and free space onto the write-path failures.
    # ``audio_io.AUDIO_WRITE_FAILED_MARKER`` (kept as a literal — core must not
    # import services). Matching the marker instead of generic wording like
    # "error opening" keeps a failed MODEL/config/archive open from being handed
    # the audio remedy, while still classifying the enriched write failures that
    # no longer carry the word "libsndfile" verbatim.
    if "libsndfile" in low or "writing the audio file failed" in low:
        return "AUDIO_IO_FAILED"
    # A relocated/corrupted venv whose interpreter can't bootstrap its stdlib —
    # the Rust self-heal rebuilds it; this names the class for the toast.
    if "no module named 'encodings'" in low:
        return "BROKEN_VENV"
    # #564: the interpreter starts fine but the backend can't import its OWN
    # `omnivoice` package (a venv missing the editable install). Same self-heal
    # class — Clean & Retry / the bootstrap repair rebuilds it. The trailing
    # quote keeps a legitimately-named `omnivoice_*` helper from matching.
    if "no module named 'omnivoice'" in low:
        return "BROKEN_VENV"
    # The reference clip has no transcript and no speech-to-text model exists to
    # write one (omnivoice.models.omnivoice._ReferenceAsrNotInstalled).
    if (
        "automatic reference transcription needs an installed speech-to-text" in low
        or "automatic reference transcription is off because speech to text" in low
    ):
        return "REFERENCE_STT_MISSING"
    # Last and narrowest-by-type: an engine imported a package that is not
    # installed. Every earlier no-module rule (encodings, omnivoice) wins first.
    if "no module named '" in low:
        return "ENGINE_DEPENDENCY_MISSING"
    return ""


# ffmpeg/ffprobe write a version banner to STDERR on every invocation, before
# doing any work. When a command fails we capture that stderr and it becomes
# the error message — so the user is shown the build configuration of their
# ffmpeg instead of what went wrong (#1309: a dub extract failure reported as
# "extract: ffmpeg version N-125781-gacf6b520c1-20260727 Copyright (c) …").
#
# The real diagnosis is always AFTER the banner. Strip the boilerplate so the
# message starts at the first line that is actually about this run.
_FFMPEG_BANNER_START = re.compile(
    r"^\s*(?:(?P<prefix>[^\n]{1,200}?):\s*)?(ffmpeg|ffprobe)\s+version\s",
    re.IGNORECASE,
)
_FFMPEG_BANNER_CONT = re.compile(
    r"^\s+(built with|configuration:|lib[a-z]+\s+\d)", re.IGNORECASE
)


def strip_ffmpeg_banner(text: Optional[str]) -> str:
    """Drop ffmpeg's version/configuration preamble from a captured stderr.

    Returns the text unchanged when no banner is present, and — importantly —
    when stripping would leave nothing: a message that is *only* a banner is
    unhelpful, but an empty one is worse.
    """
    if not text:
        return text or ""
    lines = str(text).splitlines()
    kept, in_banner = [], False
    for line in lines:
        banner = _FFMPEG_BANNER_START.match(line)
        if banner:
            prefix = (banner.group("prefix") or "").strip()
            if prefix:
                kept.append(f"{prefix}:")
            in_banner = True
            continue
        if in_banner:
            # The banner is the version line plus its indented continuation
            # block; the first line that is not part of that ends it.
            if not line.strip() or _FFMPEG_BANNER_CONT.match(line):
                continue
            in_banner = False
        kept.append(line)
    out = "\n".join(kept).strip()
    return out or str(text).strip()


# Terminal escape sequences from a captured stderr (#1344). Command-line tools
# colourize their output whenever they think a terminal is attached, and the
# frozen backend's pipes are enough for several of them to decide that: yt-dlp
# reported "download: ^[[0;31mERROR:^[[0m [youtube] …" verbatim into the UI,
# where the escapes render as literal mojibake in the middle of the sentence.
#
# Stripping matters for more than looks: this text is also the input to the
# pattern matching below. ``classify()``'s patterns happen to match past the
# escape and survive it, but ``strip_ffmpeg_banner`` is anchored to the start
# of a line — a leading colour code hides "ffmpeg version " from it and
# quietly reinstates #1309 for any ffmpeg build that colours its output. Hence
# the strip runs FIRST, at the choke point every failure passes through.
#
# CSI (colour, cursor movement) plus OSC (window title / hyperlink), which
# yt-dlp and ffmpeg both emit and which carries its own terminator.
_ANSI_ESCAPE = re.compile(
    r"\x1B(?:\][^\x07\x1B]*(?:\x07|\x1B\\)|[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])"
)


def strip_ansi(text: Optional[str]) -> str:
    """Remove terminal escape sequences from a captured stderr/stdout.

    Returns the text unchanged when there are none, and empty when the input
    was nothing BUT escapes. Emptying it is correct rather than lossy:
    ``build_failure`` already falls back to the exception class name for an
    empty ``reason``, and a class name is a real answer where a run of escape
    bytes copied into ``reason``/``error``/``detail`` is not (CodeRabbit).
    """
    if not text:
        return text or ""
    return _ANSI_ESCAPE.sub("", str(text))


def sanitize(text: Optional[str]) -> str:
    """Redact secrets and strip the home path from a string.

    - HF tokens (reuses the regex from ``core.logging_filter``)
    - values of env vars whose name matches ``*TOKEN*/*KEY*/*SECRET*``
    - the user's absolute home directory → ``~``
    """
    if not text:
        return text or ""
    out = _HF_TOKEN_RE.sub(REDACTED, str(text))
    for name, val in os.environ.items():
        # Only redact substantial values so short/empty ones don't blank the text.
        if val and len(val) >= 6 and _SECRET_NAME_RE.search(name):
            out = out.replace(val, _REDACTED_VALUE)
    try:
        home = str(Path.home())
        if home and home in out:
            out = out.replace(home, "~")
    except Exception:
        # Best-effort: sanitize() must never raise (it runs on the failure path);
        # if home-dir resolution fails, leave the text as-is rather than throw.
        pass
    return out


def _env_summary() -> str:
    lines: list[str] = []
    try:
        lines.append(f"OS:      {platform.platform()}")
    except Exception:
        # Best-effort env summary — omit the OS line rather than fail diagnostics.
        pass
    lines.append(f"Python:  {sys.version.split()[0]}")
    try:
        import psutil  # already a runtime dep

        vm = psutil.virtual_memory()
        lines.append(f"CPU:     {os.cpu_count()} cores")
        lines.append(f"RAM:     {round(vm.total / 1024 ** 3, 1)} GB")
    except Exception:
        # Best-effort — omit CPU/RAM if psutil is unavailable or probing fails.
        pass
    # Only probe the GPU if torch is ALREADY imported — importing it here just
    # to build a diagnostic would add seconds to every failure (and to tests).
    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            if torch.cuda.is_available():
                lines.append(f"GPU:     CUDA {torch.cuda.get_device_name(0)}")
            elif getattr(getattr(torch, "backends", None), "mps", None) and torch.backends.mps.is_available():
                lines.append("GPU:     MPS (Apple)")
            else:
                lines.append("GPU:     CPU only")
        except Exception:
            # Best-effort — omit the GPU line if torch probing raises.
            pass
    return "\n".join(lines)


def diagnostic(*, reason: str, error_class: str, stage: str) -> str:
    """A sanitized, copy-paste-friendly diagnostic block for a failed job."""
    block = (
        "VoiceStudio diagnostic\n"
        "--------------------\n"
        f"Stage:   {stage}\n"
        f"Error:   {error_class}\n"
        f"Reason:  {reason}\n"
        f"{_env_summary()}\n"
    )
    return sanitize(block)


# Signatures of the OS refusing a file operation. One list, because two
# consumers must agree: ``classify`` (which picks the class + hint) and
# ``dub_pipeline._with_target_facts`` (which decides whether to attach the
# destination). When they drifted, an ENOENT download classified as a disk
# problem but never got the folder named — the one fact that would have made
# the message actionable (#1225 review).
_OS_WRITE_REFUSAL_SIGNATURES = (
    "errno 22", "invalid argument",
    "errno 13", "permission denied",
    "errno 28", "no space left",
    "errno 2", "no such file or directory",
    "unable to open for writing",
    "unable to rename file",
)

# Wording that places a failure in the video-download path specifically.
_DOWNLOAD_CONTEXT_MARKERS = (
    "unable to download video",
    "unable to open for writing",
    "unable to rename file",
    "yt_dlp",
    "yt-dlp",
)


#: The media binaries a dependency may shell out to by bare name.
_MEDIA_TOOLS = ("ffprobe", "ffmpeg")


def _is_missing_media_tool(low: str) -> bool:
    """True when the failure is "the OS could not find ffprobe/ffmpeg" (#1256).

    Deliberately narrow: it must name the binary *as the thing that could not
    be found*, so a perfectly ordinary "ffmpeg failed: no such file or
    directory: /path/to/input.wav" — a missing INPUT, an entirely different
    problem — is not handed the "install the media engine" remedy.
    """
    if "no such file or directory" not in low and "[winerror 2]" not in low:
        return False
    # The name must appear UNQUALIFIED — quoted with no directory part, which
    # is how a bare-name spawn fails. A path that merely ends in the tool's
    # name ('/tmp/ffmpeg', '~/Movies/my-ffmpeg-export.mp4') is a missing FILE,
    # an entirely different problem that must not get the "repair your media
    # engine" remedy (#1256 review).
    return any(
        f"'{tool}'" in low or f'"{tool}"' in low
        for tool in _MEDIA_TOOLS
    )


#: transformers' two ways of saying "this snapshot has no weight shard".
#:
#: They come from different code paths and share no wording, so matching only
#: the first — which both the classifier and model_manager's self-heal used to
#: do — silently missed half the class (#1273):
#:
#:   hub load:   "<repo> does not appear to have a file named
#:                pytorch_model.bin or model.safetensors"
#:   local dir:  "Error no file named model.safetensors, or pytorch_model.bin,
#:                found in directory <path>"
#:
#: The second is what a load of a *subfolder* inside a cached snapshot raises
#: (e.g. `audio_tokenizer/`), which is exactly where an interrupted download
#: leaves a repo half-written. Both mean the same thing and both are repaired
#: the same way, so both must classify and both must trigger the heal.
_INCOMPLETE_CACHE_PHRASES = (
    "does not appear to have a file named",
    # Matched as two fragments: the file list between them varies with the
    # transformers version and the requested weight variant.
    ("error no file named", "found in directory"),
    # A snapshot may have all its weights but lack the audio tokenizer's
    # processor config (#2984). Require the missing-config wording too:
    # an AutoFeatureExtractor import/compatibility failure is not repairable
    # by downloading model files.
    ("can't load feature extractor for", "directory containing a preprocessor_config.json file"),
)


def is_incomplete_cache_message(text: str) -> bool:
    """True when transformers reports missing weights or feature-extractor config.

    Accepts text in any case. Shared by :func:`classify` and
    model_manager's cache self-heal so the healer and the error message can
    never disagree about what an interrupted download looks like.
    """
    low = str(text).lower()
    for phrase in _INCOMPLETE_CACHE_PHRASES:
        if isinstance(phrase, tuple):
            if all(part in low for part in phrase):
                return True
        elif phrase in low:
            return True
    return False


#: The weight file is PRESENT but its bytes are not a valid tensor file.
#:
#: The sibling of ``_INCOMPLETE_CACHE_PHRASES`` above, and the half that had no
#: handling at all (#1406). An interrupted download that stops mid-file, an
#: antivirus that truncates a shard, or a proxy that saved an HTML error page
#: under the shard's name all leave a file transformers is happy to open — so
#: the "does not appear to have a file named …" check passes — and safetensors
#: then fails parsing its 8-byte header-length prefix. The user got a raw 500
#: ("Error while deserializing header: header too large") on every generation,
#: from voice design and gallery previews alike, with nothing actionable in it
#: and no repair attempted, because the recovery ladder is reached only through
#: the *missing*-weights signature.
#:
#: Matched on wording rather than exception type on purpose: safetensors raises
#: ``SafetensorError`` from a Rust extension, torch raises ``UnpicklingError``
#: or a bare ``RuntimeError`` for the same condition in a ``.bin``, and none of
#: them are ``OSError`` — the type is the least stable thing about this class.
_CORRUPT_MODEL_FILE_PHRASES = (
    # safetensors (Rust): header length prefix is larger than the file, or the
    # declared metadata runs past the end of the buffer.
    "error while deserializing header",
    "headertoolarge",
    "metadataincompletebuffer",
    "invalidheaderdeserialization",
    "deserializing header",
    # torch.load on a truncated / non-pickle .bin shard. "invalid load key" is
    # unambiguous — only the pickle reader says it. "unexpected end of file" is
    # not: zipfile, tarfile, gzip and several parsers share the wording, and any
    # of them can surface inside a model-load chain, where a false positive
    # would force a multi-GB re-download of an undamaged cache (CodeRabbit). It
    # therefore needs a weight-file co-marker, like the entry below.
    "invalid load key",
    # torch.load on a cut-off zip checkpoint ("... failed finding central
    # directory" / "failed reading file data/N") (#4861).
    "pytorchstreamreader failed reading",
    ("unexpected end of file", "safetensors"),
    ("unexpected end of file", "pytorch_model"),
    ("unexpected end of file", "checkpoint"),
    ("failed to load", "checkpoint", "corrupt"),
    # transformers wraps a JSONDecodeError from a truncated/HTML config file
    # with this stable, path-bearing message (#1437).
    ("config file", "not a valid json file"),
)


def is_corrupt_model_file_message(text: str) -> bool:
    """True when a downloaded model weight or config file cannot be parsed.

    Distinct from :func:`is_incomplete_cache_message`, which means the file is
    absent. Here it exists and its bytes are wrong — a different repair (force
    a re-download; a resume would trust the bad blob) and a different thing to
    tell the user. Shared by :func:`classify` and model_manager's self-heal so
    the healer and the message can never disagree.
    """
    low = str(text).lower()
    for phrase in _CORRUPT_MODEL_FILE_PHRASES:
        if isinstance(phrase, tuple):
            if all(part in low for part in phrase):
                return True
        elif phrase in low:
            return True
    return False


def is_corrupt_weights_message(text: str) -> bool:
    """Backward-compatible name for :func:`is_corrupt_model_file_message`."""
    return is_corrupt_model_file_message(text)


def _is_download_write_refusal(reason: Optional[str], low: str) -> bool:
    """An OS write refusal raised while saving a downloaded video (#1225)."""
    return is_os_write_refusal(reason) and any(marker in low for marker in _DOWNLOAD_CONTEXT_MARKERS)


def is_os_write_refusal(reason: Optional[str]) -> bool:
    """True when *reason* looks like the OS refusing a file operation (a full
    or removed drive, a read-only folder, an antivirus/cloud-sync lock) rather
    than a network or format failure. Signature match only; never raises."""
    low = (reason or "").lower()
    return any(sig in low for sig in _OS_WRITE_REFUSAL_SIGNATURES) or is_disk_full_error(low)


def describe_path_target(path: str) -> str:
    """Observable facts about where we were writing — "the folder does not
    exist", "the folder is not writable", "1,234 MB free on its drive".

    A bare OS error ("[Errno 22] Invalid argument", "System error.") names
    neither the target nor the reason, which is what makes those reports
    un-actionable (#1225). Attaching what we CAN see distinguishes a full
    drive from a removed one from an antivirus/OneDrive lock. Never raises —
    diagnosis must never replace the failure being diagnosed.
    """
    facts: list[str] = []
    try:
        directory = os.path.dirname(os.path.abspath(path)) or "."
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
    except Exception:
        return ""
    return "; ".join(facts)


#: Exception types whose ``str()`` is a bare VALUE rather than a sentence, so
#: showing it alone tells the user nothing about what went wrong.
#: ``str(KeyError("mgw39lx3"))`` is ``"'mgw39lx3'"`` — the repr of the key.
_VALUE_ONLY_STR_EXCEPTIONS = (KeyError,)


_HUB_CAUSES = {
    "timeout": "the server did not answer in time",
    "dns": "the server's address could not be looked up; check your DNS, VPN or firewall",
    "tls": "the secure connection could not be verified; antivirus HTTPS scanning or a company proxy often causes this",
    "refused": "the connection was refused; check your proxy, VPN or firewall",
}


def _http_status_cause(status: int) -> str:
    if status == 403:
        why = "access was refused; a VPN, proxy, firewall or wrong token can cause this"
    elif status == 407:
        why = "your proxy needs a sign-in"
    elif status == 429:
        why = "too many requests from your network; wait a few minutes, or add a Hugging Face token in Settings"
    elif status >= 500:
        why = "the server has a problem; try again later"
    else:
        why = "the server did not accept the request"
    return f"HTTP {status}: {why}"


def hub_failure_cause(exc: BaseException) -> str:
    """What really stopped a Hugging Face download, or ``""`` when already said.

    huggingface_hub wraps every failed lookup (HTTP 403 or 429, a TLS or DNS
    error, a proxy) in one ``LocalEntryNotFoundError`` that only says to check
    the connection. The wrapped exception holds the answer. Only its type and
    HTTP status are used, never its text, which can carry a signed URL.
    """
    if type(exc).__name__ != "LocalEntryNotFoundError":
        return ""
    chain: list[BaseException] = []
    current = exc.__cause__ or exc.__context__
    while current is not None and current not in chain and len(chain) < 8:
        chain.append(current)
        current = current.__cause__ or current.__context__
    if not chain:
        return ""
    for error in chain:
        status = getattr(getattr(error, "response", None), "status_code", None)
        if isinstance(status, int):
            return f"Cause: {_http_status_cause(status)}."
        name = type(error).__name__
        if name == "OfflineModeIsEnabled":
            return "Cause: offline mode is on (HF_HUB_OFFLINE); turn it off to download."
        if name == "FileMetadataError":
            return "Cause: the server's answer left out the file details; a mirror or proxy may be changing it."
        if name == "ProxyError":
            return "Cause: your proxy did not pass the connection on; check its address and sign-in."
    from services.endpoint_race import _classify_probe_error

    known = _HUB_CAUSES.get(_classify_probe_error(chain[0]))
    return f"Cause: {known or type(chain[0]).__name__}."


def describe_exception(exc: BaseException) -> str:
    """``str(exc)`` in a form a human can act on.

    #1252/#1253: a dub ingest failed with the toast ``ingest: 'mgw39lx3'`` and
    nothing else — the entire user-facing reason was the repr of a dict key,
    because ``str(KeyError)`` does not mention that a lookup failed, or that it
    was an exception at all. The reporter's ``'mgw39lx3'`` was their own job id
    reflected back at them with no context.

    Naming the class is the floor, not the goal: a failure that reaches here at
    all is one nobody wrote a message for. It keeps the report diagnosable
    instead of cryptic while the specific path gets its own handling.
    """
    text = str(exc).strip()
    if not text:
        return type(exc).__name__
    if isinstance(exc, _VALUE_ONLY_STR_EXCEPTIONS):
        return f"{type(exc).__name__}: {text}"
    return text


def build_failure(
    exc_or_msg: Any,
    *,
    stage: str,
    context: Optional[dict] = None,
    include_diagnostic: bool = True,
) -> dict:
    """Build the structured failure fields (no ``type`` — caller/prep_event adds it).

    ``reason`` is guaranteed non-empty: ``str(exc)`` → exception class name.
    """
    if isinstance(exc_or_msg, BaseException):
        error_class = type(exc_or_msg).__name__
        raw = describe_exception(exc_or_msg)
    else:
        error_class = "Error"
        raw = str(exc_or_msg).strip() or "Unknown failure"

    # Normalise the captured text before anything reads it — both the
    # user-facing reason and classify() below, which would otherwise be
    # matching against a build configuration string (#1309) or against
    # terminal colour codes (#1344).
    # ANSI first: the banner matcher anchors on "ffmpeg version " at the start
    # of a line, which a leading colour code would push out of reach.
    raw = strip_ffmpeg_banner(strip_ansi(raw))
    reason = sanitize(raw) or error_class
    # The DLL failure can sit under a wrapper the surface message does not show.
    if isinstance(exc_or_msg, BaseException) and is_torch_dll_failure(exc_or_msg):
        docs_topic = "TORCH_DLL_LOAD_FAILED"
    else:
        docs_topic = classify(raw)
    # HF_MIRROR_UNREACHABLE's hint is dynamic (it names the configured mirror)
    # so it can't live in the static _HINTS table.
    hint = hf_mirror_hint(raw) if docs_topic == "HF_MIRROR_UNREACHABLE" else _HINTS.get(docs_topic, "")
    fields: dict[str, Any] = {
        "reason": reason,
        "error": reason,  # backward-compat mirror for older frontends
        "error_class": error_class,
        "stage": stage,
        "hint": hint,
        "docs_topic": docs_topic,
        "docs_url": error_docs_map.ERROR_DOCS.get(docs_topic, ""),
        "detail": sanitize(raw),
    }
    if context:
        fields["context"] = {k: sanitize(str(v)) for k, v in context.items()}
    licence = licence_required_detail(exc_or_msg)
    if licence is not None:
        # The client opens the acceptance dialog from these, not from the text.
        fields["code"] = licence["code"]
        fields["models"] = licence["models"]
    if include_diagnostic:
        fields["diagnostic"] = diagnostic(reason=reason, error_class=error_class, stage=stage)
    return fields


def licence_required_detail(exc: Any) -> Optional[dict]:
    """``ModelLicenceNotAccepted.detail()`` for ``exc`` or anything it was raised from."""
    from services.model_acceptance import ModelLicenceNotAccepted

    seen = 0
    while isinstance(exc, BaseException) and seen < 8:
        if isinstance(exc, ModelLicenceNotAccepted):
            return exc.detail()
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return None


def build_failure_event(
    exc_or_msg: Any,
    *,
    stage: str,
    event_type: str = "error",
    context: Optional[dict] = None,
    include_diagnostic: bool = True,
) -> dict:
    """``build_failure`` plus a ``type`` key, for SSE event sites (tasks.py)."""
    return {
        "type": event_type,
        **build_failure(
            exc_or_msg, stage=stage, context=context, include_diagnostic=include_diagnostic
        ),
    }
