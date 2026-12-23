"""Entry point in the isolated Python 3.12 environment. No service or network."""

import contextlib
import json
import sys
from pathlib import Path


def main():
    from acemusic.generate import main as generate

    models, backend = sys.argv[1:]
    song = json.loads(Path("input.json").read_text(encoding="utf-8"))
    sys.argv = [
        "acemusic.generate",
        "--models",
        models,
        "--out",
        str(Path.cwd()),
        "--backend",
        backend,
        "--lm-backend",
        "mlx" if backend == "mlx" else "transformers",
        "--caption=" + song["prompt"],
        "--lyrics=" + song["lyrics"],
        "--duration",
        str(song["duration"]),
        "--seed",
        str(song["seed"]),
        "--staged",
        "--quiet",
    ]
    if backend == "mlx":
        sys.argv.extend(["--bits", "4", "--draft-text", "0", "--draft-music", "0"])
    if song.get("abc_score"):
        score = Path("reference.abc")
        score.write_text(song["abc_score"], encoding="utf-8")
        sys.argv.extend(["--score", str(score.resolve())])
    if song["score"]:
        sys.argv.append("--abc")
    generate()
    if song.get("capture_score"):
        # A finished song is usable even when optional checkpoint metadata
        # is missing, corrupt or cannot be saved. Publish the score atomically.
        with contextlib.suppress(Exception):
            from acemusic.session import Session

            state = next(Path.cwd().glob("*/state.npz"), None)
            if state:
                notation = Session.saved_metadata(state)["state"].get("abc")
                if isinstance(notation, str) and notation.strip():
                    pending = Path("score.tmp")
                    pending.write_text(notation, encoding="utf-8")
                    pending.replace("score.abc")


if __name__ == "__main__":
    main()
