"""
omnivoice-dub — Phase 4.6 headless dubbing CLI (ROADMAP.md).

Drives the full dub pipeline from the command line: ingest → transcribe →
translate → generate → export. Uses the HTTP API under the hood so the same
orchestration logic that powers the UI runs here.

Requires the backend to be running (`uv run uvicorn main:app --app-dir backend --port 3900`).
Auto-starts against `http://localhost:3900` unless `--api` is given. `--api`
follows the URL's scheme, so an `https://` backend is reached over TLS.

Examples
--------

    # Straight MP4 input:
    omnivoice-dub video.mp4 --target de --voice profile_abc123

    # YouTube / URL ingest:
    omnivoice-dub --url https://youtu.be/... --target ja

    # Cinematic quality + glossary file (JSON: [{source,target,note}]):
    omnivoice-dub video.mp4 --target es --quality cinematic --glossary terms.json
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

API_TIMEOUT_S = 3600


def _connection(api: str, path: str):
    """Open a connection to *api* for *path*, following the URL's scheme.

    ``--api`` accepts a full URL, but the request used to be sent over a plain
    ``HTTPConnection`` whatever the scheme said: an ``https://`` backend got the
    video, the transcript and the translation in cleartext on port 80 (and a
    TLS-only endpoint could not be reached at all). The scheme now picks the
    connection class, and anything that is not http(s) is refused instead of
    being silently downgraded.
    """
    url = urllib.parse.urlparse(api + path)
    if url.scheme not in ("http", "https"):
        raise ValueError(
            f"unsupported --api scheme {url.scheme or '(none)'!r}: use http:// or https://"
        )
    if not url.hostname:
        raise ValueError(f"--api needs a host: {api!r}")
    target = url.path + (f"?{url.query}" if url.query else "")
    if url.scheme == "https":
        return http.client.HTTPSConnection(url.hostname, url.port or 443, timeout=API_TIMEOUT_S), target
    return http.client.HTTPConnection(url.hostname, url.port or 80, timeout=API_TIMEOUT_S), target


def _log(msg: str):
    print(msg, file=sys.stderr, flush=True)


def _reason(data: bytes) -> str:
    """The sentence inside the app's JSON error, or the start of whatever it sent."""
    text = data.decode(errors="replace")
    try:
        found = json.loads(text)
        for key in ("error", "detail", "message"):
            if isinstance(found, dict) and found.get(key):
                found = found[key]
        return found if isinstance(found, str) else text[:400]
    except ValueError:
        return text[:400]


def _post(api: str, path: str, body=None, files=None):
    """Minimal JSON/multipart POST. Avoids adding requests as a CLI dep."""
    conn, target = _connection(api, path)
    if files:
        # Simple multipart encode.
        boundary = f"----ovbound{int(time.time()*1000)}"
        parts = []
        for name, val in (body or {}).items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode())
        for name, (fname, data, ctype) in files.items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{fname}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n"
            )
        parts.append(f"--{boundary}--\r\n".encode())
        payload = b"".join(parts)
        conn.request("POST", target, payload, {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
    else:
        payload = json.dumps(body or {}).encode()
        conn.request("POST", target, payload, {
            "Content-Type": "application/json",
        })
    r = conn.getresponse()
    data = r.read()
    if r.status >= 400:
        raise RuntimeError(f"POST {path} → {r.status}: {_reason(data)}")
    if r.getheader("Content-Type", "").startswith("application/json"):
        return json.loads(data)
    return data


def _get(api: str, path: str):
    conn, target = _connection(api, path)
    conn.request("GET", target)
    r = conn.getresponse()
    data = r.read()
    if r.status >= 400:
        raise RuntimeError(f"GET {path} → {r.status}: {_reason(data)}")
    return json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data


def _stream_task(api: str, task_id: str):
    """Tail `/tasks/stream/{task_id}` as SSE lines. Yields decoded event dicts."""
    conn, target = _connection(api, f"/tasks/stream/{task_id}")
    conn.request("GET", target)
    r = conn.getresponse()
    if r.status >= 400:
        raise RuntimeError(f"stream {task_id} → {r.status}")
    buf = b""
    while True:
        chunk = r.read(4096)
        if not chunk:
            break
        buf += chunk
        while b"\n\n" in buf:
            frame, buf = buf.split(b"\n\n", 1)
            for line in frame.splitlines():
                if line.startswith(b"data: "):
                    try:
                        yield json.loads(line[6:])
                    except json.JSONDecodeError:
                        yield {"type": "raw", "raw": line[6:].decode(errors="replace")}


def main(argv=None):
    try:
        return _run(argv)
    except ConnectionRefusedError:
        _log("✗ VoiceStudio is not answering. Open the app, or give its address with --api.")
    except (OSError, http.client.HTTPException, RuntimeError, ValueError) as exc:
        _log(f"✗ {exc or type(exc).__name__}")
    return 1


def _run(argv=None):
    ap = argparse.ArgumentParser(prog="omnivoice-dub", description="Headless dubbing pipeline driver.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("file", nargs="?", help="Local video file to dub.")
    src.add_argument("--url", help="YouTube or direct video URL.")
    ap.add_argument("--target", required=True, help="Target language ISO code (e.g. de, ja, es).")
    ap.add_argument("--voice", help="Voice profile ID to apply to every segment.")
    ap.add_argument("--quality", choices=("fast", "cinematic"), default="fast")
    ap.add_argument(
        "--speakers", type=int, default=None, metavar="N",
        help="Exact number of speakers in the source (1-20). Forwarded to "
             "diarization so distinct voices don't blend; omit to auto-detect.",
    )
    ap.add_argument("--glossary", help="Path to a JSON glossary: [{source,target,note}]")
    ap.add_argument("--api", default=os.environ.get("OMNIVOICE_API", "http://localhost:3900"))
    args = ap.parse_args(argv)

    api = args.api.rstrip("/")

    # The app speaks a line with its default voice when the chosen one is gone: say so first.
    if args.voice and args.voice not in {v["id"] for v in _get(api, "/profiles")}:
        _log(f"✗ There is no voice with the ID {args.voice} in the app.")
        return 1

    glossary = None
    if args.glossary:
        with open(args.glossary, "r", encoding="utf-8") as f:
            try:
                glossary = json.load(f)
            except ValueError as exc:
                _log(f"✗ {os.path.basename(args.glossary)} is not a JSON glossary: {exc}")
                return 1

    # 1. Ingest — upload or URL.
    if args.url:
        _log(f"→ ingesting URL: {args.url}")
        res = _post(api, "/dub/ingest-url", {"url": args.url})
    else:
        path = os.path.abspath(args.file)
        if not os.path.exists(path):
            ap.error(f"file not found: {path}")
        with open(path, "rb") as f:
            data = f.read()
        ctype = "video/mp4" if path.lower().endswith(".mp4") else "application/octet-stream"
        _log(f"→ uploading {path} ({len(data)/1e6:.1f} MB)")
        res = _post(api, "/dub/upload", None, files={"video": (os.path.basename(path), data, ctype)})

    job_id = res["job_id"]
    task_id = res["task_id"]
    _log(f"  job={job_id} task={task_id}")

    # 2. Wait for prep (extract + demucs + scene).
    for evt in _stream_task(api, task_id):
        etype = evt.get("type", "")
        if etype in {"download_start", "extract_start", "demucs_start", "scene_start"}:
            _log(f"  ... {etype}")
        if etype == "error":
            _log(f"  ✗ error at {evt.get('stage')}: {evt.get('error') or evt.get('reason')}")
            return 1
        if etype == "ready":
            _log(f"  ✓ ready (duration {evt.get('duration')}s)")
            break
        if etype == "cancelled":
            _log("  ✗ cancelled"); return 1
    else:
        _log("  ✗ the app did not confirm that the video was ready"); return 1

    # 3. Transcribe (sync).
    _log("→ transcribing…")
    speakers_q = f"?num_speakers={args.speakers}" if args.speakers else ""
    tx = _post(api, f"/dub/transcribe/{job_id}{speakers_q}", {})
    segs = tx.get("segments", [])
    _log(f"  ✓ {len(segs)} segment(s), source={tx.get('source_lang')}")

    # 4. Translate.
    _log(f"→ translating to {args.target} ({args.quality})…")
    tr = _post(api, "/dub/translate", {
        # The job knows which language was detected in the video.
        "job_id": job_id,
        "segments": [{"id": s["id"], "text": s.get("text_original") or s["text"], "target_lang": args.target} for s in segs],
        "target_lang": args.target,
        "quality": args.quality,
        "glossary": glossary,
    })
    translated_by_id = {t["id"]: t for t in tr.get("translated", [])}

    # A failed line comes back with its original text. Stop here, as batch dubbing
    # does, instead of speaking that as if it were the translation.
    failed = [
        (n, row.get("error") or "no translation returned")
        for n, s in enumerate(segs, 1)
        for row in [translated_by_id.get(s["id"]) or {}]
        if "error" in row or ((s.get("text_original") or s["text"]).strip() and not (row.get("text") or "").strip())
    ]
    if failed:
        _log(f"  ✗ {len(failed)} of {len(segs)} line(s) could not be translated; nothing was spoken")
        for n, error in failed[:5]:
            _log(f"    line {n}: {error}")
        if failed[5:]:
            _log(f"    also line {', '.join(str(n) for n, _ in failed[5:])}")
        return 1

    # Apply translations + optional voice to the job's segments.
    merged = []
    for s in segs:
        t = translated_by_id.get(s["id"])
        s = {**s, "target_lang": args.target}
        if args.voice:
            s["profile_id"] = args.voice
        if t and t.get("text"):
            s["text"] = t["text"]
        merged.append(s)

    # 5. Generate — kick off background task, stream events.
    _log("→ generating dub audio…")
    gen = _post(api, f"/dub/generate/{job_id}", {
        "segments": [{
            "start": s["start"], "end": s["end"],
            "text": s["text"], "target_lang": s.get("target_lang"),
            "profile_id": s.get("profile_id", ""),
            "instruct": s.get("instruct", ""),
            "speed": s.get("speed"), "gain": s.get("gain"),
        } for s in merged],
        "segment_ids": [str(s["id"]) for s in merged],
        # The app's own default: fit each line to its time, never stop because one is long.
        "timing_strategy": "strict_slot",
        "language": tr.get("target_lang", args.target),
        "language_code": args.target,
    })
    gen_task = gen["task_id"]
    n_done = 0
    for evt in _stream_task(api, gen_task):
        etype = evt.get("type", "")
        if etype == "progress":
            n = evt.get("current", 0)
            if n > n_done:
                _log(f"  seg {n}/{evt.get('total')}")
                n_done = n
        if etype == "error":
            where = f" at line {evt['segment'] + 1}" if isinstance(evt.get("segment"), int) else ""
            _log(f"  ✗ stopped{where}: {evt.get('error') or evt.get('reason')}"); return 1
        if etype == "done":
            _log(f"  ✓ done — tracks: {evt.get('tracks')}")
            break
        if etype == "cancelled":
            _log("  ✗ generation cancelled"); return 1
    else:
        _log("  ✗ the app did not confirm that the dub was finished; look for it in the app"); return 1

    shown = re.sub(r"//[^/]*@", "//", api)  # a name and password in the address stay out of logs
    _log(f"✓ job {job_id} complete. Download: {shown}/dub/download/{job_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
