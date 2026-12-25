#!/usr/bin/env python3
"""How soon a running VoiceStudio backend speaks, and whether playback would pause.

Sends the same text to ``POST /generate`` with ``stream=true`` and times every
piece of audio as it arrives. Needs a running backend whose engine is installed;
it downloads nothing. Close other heavy work first: one busy run proves little,
so compare medians from the same computer.

    .venv/bin/python scripts/bench/first_audio.py --profile <voice id> --runs 3
    .venv/bin/python scripts/bench/first_audio.py --profile <voice id> --json before.json

The first run only warms the model up and is not counted. A run stores a take in
the generation history like any other API call. For a backend with an API key, put
it in ``VOICESTUDIO_BENCH_KEY``.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request

TEXT = (
    "The train left the station just after dawn, and nobody on the platform waved. "
    "The conductor walked slowly through the carriages, checking tickets and wishing everyone a pleasant morning. "
    "Outside, the fields were still white with frost, and a thin mist lay over the river. "
) * 4


def playback(pieces: list[tuple[float, float]]) -> dict[str, float]:
    """Timings of ``(arrival, audio length)`` pieces played as soon as they arrive.

    ``start_for_no_pauses`` is the earliest moment a player could start and never
    run dry, which is what a listener on a slow computer really waits for.
    """
    if not pieces:
        raise ValueError("the stream carried no audio")
    first = pieces[0][0]
    ends = first
    paused = longest = played = 0.0
    smooth = 0.0
    for arrival, length in pieces:
        wait = max(0.0, arrival - ends)
        paused += wait
        longest = max(longest, wait)
        ends = max(ends, arrival) + length
        smooth = max(smooth, arrival - played)
        played += length
    return {
        "first_audio": first,
        "pauses": paused,
        "longest_pause": longest,
        "start_for_no_pauses": smooth,
        "audio": played,
        "last_piece": pieces[-1][0],
        "speed": played / pieces[-1][0] if pieces[-1][0] else float("inf"),
    }


def read_stream(lines, started: float, clock=time.perf_counter) -> list[tuple[float, float]]:
    """Arrival time and length in seconds of every audio piece of one reply."""
    rate = channels = 0
    pieces = []
    for raw in lines:
        if not raw.strip():
            continue
        event = json.loads(raw)
        kind = event.get("type")
        if kind == "start":
            rate, channels = int(event["sample_rate"]), int(event.get("channels") or 1)
        elif kind == "chunk":
            length = len(base64.b64decode(event["pcm"])) / (2 * channels * rate)
            pieces.append((clock() - started, length))
        elif kind == "error":
            raise RuntimeError(event.get("detail") or event.get("message") or "generation failed")
        elif kind == "done":
            return pieces
    raise RuntimeError("the stream ended without a completion event")


def run_once(base: str, fields: dict[str, str]) -> dict[str, float]:
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    key = os.environ.get("VOICESTUDIO_BENCH_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(
        f"{base.rstrip('/')}/generate", data=urllib.parse.urlencode(fields).encode(), headers=headers)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=3600) as reply:  # noqa: S310 - the user's own backend
            return playback(read_stream(reply, started))
    except urllib.error.HTTPError as error:
        # The backend says what to do about it, such as accepting a model licence.
        reason = error.read(2000).decode("utf-8", "replace")
        raise SystemExit(f"The backend refused the request ({error.code}): {reason}") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="http://127.0.0.1:3900")
    parser.add_argument("--profile", required=True, help="saved voice id")
    parser.add_argument("--engine", default="", help="default: the active engine")
    parser.add_argument("--language", default="English")
    parser.add_argument("--seed", default="7")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--text-file")
    parser.add_argument("--json", help="also write every run here")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    text = TEXT
    if args.text_file:
        with open(args.text_file, encoding="utf-8") as handle:
            text = handle.read()
    fields = {"text": text, "profile_id": args.profile, "engine": args.engine,
              "language": args.language, "seed": args.seed, "stream": "true"}
    fields = {name: value for name, value in fields.items() if value}
    run_once(args.base, {**fields, "text": "Warming up the voice."})
    runs = []
    for number in range(1, args.runs + 1):
        runs.append(run_once(args.base, fields))
        print(f"run {number}: " + ", ".join(f"{name} {value:.1f}" for name, value in runs[-1].items()), flush=True)
    median = {name: statistics.median(run[name] for run in runs) for name in runs[0]}
    print(f"median of {len(runs)}, {len(text)} characters (seconds; speed is audio per second of work):")
    for name, value in median.items():
        print(f"  {name:<20}{value:8.1f}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump({"characters": len(text), "median": median, "runs": runs}, handle, indent=2)


if __name__ == "__main__":
    main()
