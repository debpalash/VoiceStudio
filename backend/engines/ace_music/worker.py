"""Entry point in the isolated Python 3.12 environment. No service or network."""

import contextlib
import gc
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# GPUs below this size cannot keep the language model, the DiT and the audio
# decoder on the card together, so upstream serves the audio stage in low-VRAM
# mode: the DiT and decoder take turns and the text encoders wait in their file
# mapping. These are the boundaries of upstream's launch plan (plan.rs).
ROCM_LOW_VRAM_BELOW_GIB = 10.0
CUDA_LOW_VRAM_UP_TO_GIB = 12.5

# The complete published INT4 package. Mirrors INT4_WEIGHTS in __init__.py
# (a test keeps the two equal); a partial download must not be handed to the
# captured-graph runtime while the legacy BF16 checkpoint is still intact.
INT4_WEIGHTS = (
    ("chat_template.jinja", 7755),
    ("config.json", 3745),
    ("loop/config.json", 105),
    ("loop/weights.safetensors", 8397032),
    ("model.safetensors", 1945159008),
    ("preprocessor_config.json", 390),
    ("processor_config.json", 1192),
    ("tokenizer.json", 26084173),
    ("tokenizer_config.json", 1167),
)

_GPU_PROBE = """\
import json, torch
if torch.cuda.is_available():
    p = torch.cuda.get_device_properties(0)
    print(json.dumps({"bytes": p.total_memory, "hip": bool(torch.version.hip)}))
"""


def gpu_info():
    """Total VRAM and whether the interpreter's GPU is ROCm-backed, or None.

    Probed in a child interpreter so the coordinator stays free of an imported
    torch, as upstream's own runtime selection does.
    """
    try:
        probe = subprocess.run(
            [sys.executable, "-c", _GPU_PROBE],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line for line in probe.stdout.splitlines() if line.strip()]
    if probe.returncode or not lines:
        return None
    try:
        info = json.loads(lines[-1])
    except ValueError:
        return None
    return info if isinstance(info, dict) and info.get("bytes") else None


def captured_graph_available():
    """Whether this interpreter has Triton for upstream's captured-graph runtime."""
    return importlib.util.find_spec("triton") is not None


def packed_int4_ready(models):
    """Whether every file of the published INT4 language model is complete."""
    root = Path(models) / "lm-int4"
    for name, size in INT4_WEIGHTS:
        path = root / name
        try:
            if not path.is_file() or path.stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def memory_environment(gpu):
    """Upstream memory switches for the audio worker, chosen from the card."""
    if not gpu:
        return {}
    gib = float(gpu.get("bytes") or 0) / 2**30
    rocm = bool(gpu.get("hip"))
    small = 0 < gib < ROCM_LOW_VRAM_BELOW_GIB if rocm else 0 < gib <= CUDA_LOW_VRAM_UP_TO_GIB
    if not small:
        return {}
    # Mirror upstream's recommendation rows: 8 GB NVIDIA cards cap the audio
    # worker at 3.5 GiB, the 10/12 GB rows and ROCm cards at 4 GiB.
    cap = "3.5" if not rocm and gib <= 8.5 else "4"
    return {"ACEMUSIC_LOW_VRAM": "1", "ACEMUSIC_AUDIO_VRAM_GIB": cap}


def generate_with_fallback(generate, arguments, lm_backend):
    """Render, retrying a failed captured-graph run on the Transformers baseline.

    The baseline worked on these cards before the faster runtime was chosen for
    them, so a card or driver that runtime cannot handle must not lose music.
    """
    sys.argv = arguments(lm_backend)
    if lm_backend != "nanovllm":
        generate()
        return
    before = set(Path.cwd().iterdir())
    try:
        generate()
        return
    except (Exception, SystemExit) as exc:
        if isinstance(exc, SystemExit) and not exc.code:
            return
        # Only the kind of failure: its message may quote the prompt or lyrics.
        Path("fallback.txt").write_text(type(exc).__name__, encoding="utf-8")
    # Outside the handler, so the failed run's frames no longer hold GPU memory.
    for left in set(Path.cwd().iterdir()) - before:
        if left.is_dir():
            shutil.rmtree(left, ignore_errors=True)
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()
    sys.argv = arguments("transformers")
    generate()


def main():
    from acemusic.generate import main as generate

    models, backend = sys.argv[1:]
    song = json.loads(Path("input.json").read_text(encoding="utf-8"))
    gpu = None if backend == "mlx" else gpu_info()
    # The low-VRAM switches belong to the audio worker (DiT and decoder take
    # turns), not to the language-model choice: a small GPU keeps them even
    # when the language model stays on the Transformers baseline.
    for name, value in memory_environment(gpu).items():
        # A value the user set in the environment stays theirs, as upstream's
        # launch plan does.
        os.environ.setdefault(name, value)
    packed = Path(models) / "lm-int4"
    if backend == "mlx":
        lm_backend = "mlx"
    elif gpu and captured_graph_available() and packed_int4_ready(models):
        # The captured-graph runtime fits an 8 GB card and decodes far faster
        # than the Transformers baseline. A legacy install without the complete
        # INT4 package keeps the previous baseline until its repair finishes.
        lm_backend = "nanovllm"
    else:
        lm_backend = "transformers"
    if song.get("abc_score"):
        score = Path("reference.abc")
        score.write_text(song["abc_score"], encoding="utf-8")

    def arguments(lm):
        args = [
            "acemusic.generate",
            "--models",
            models,
            "--out",
            str(Path.cwd()),
            "--backend",
            backend,
            "--lm-backend",
            lm,
            "--caption=" + song["prompt"],
            "--lyrics=" + song["lyrics"],
            "--duration",
            str(song["duration"]),
            "--seed",
            str(song["seed"]),
            "--staged",
            "--quiet",
        ]
        if lm == "mlx":
            args.extend(["--bits", "4", "--draft-text", "0", "--draft-music", "0"])
        elif lm == "nanovllm":
            # The published INT4 package needs no BF16 copy of the checkpoint on
            # the card while the weights are packed.
            args.extend(["--bits", "4", "--target", str(packed)])
        if song.get("abc_score"):
            args.extend(["--score", str(score.resolve())])
        if song["score"]:
            args.append("--abc")
        return args

    generate_with_fallback(generate, arguments, lm_backend)
    if song.get("capture_score"):
        # A finished song is usable even when optional checkpoint metadata is
        # missing, corrupt or cannot be saved. Publish the score atomically.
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
