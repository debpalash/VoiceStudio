"""Entry point in the isolated Python 3.12 environment. No service or network."""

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
    if song["score"]:
        sys.argv.append("--abc")
    generate()


if __name__ == "__main__":
    main()
