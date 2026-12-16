# VoiceStudio: Cohere Transcribe 2 (Nano) Engine

Cohere Transcribe 2 Nano ([CohereLabs/cohere-transcribe-2.0-nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano), 450M parameters, Apache-2.0) is the fast transcription engine for machines without Apple Silicon. On CPU it transcribes faster than realtime, which the Whisper-class engines on the same hardware do not ([#4814](https://github.com/debpalash/VoiceStudio/issues/4814)).

## When to pick it

- You transcribe on Linux or Windows, with or without an NVIDIA GPU, and
  waiting longer than the audio itself is the problem. Measured on one M3
  Pro (80 FLEURS clips, warm): 3.1x realtime on CPU for Italian, 1.9x for
  English; 52.8x / 46.4x on MPS. The Apple numbers are one machine, and the
  CPU rows measure a different workload than the MPS rows, so compare speeds
  within a row, not across them.
- You want word-level timestamps in the same pass, with no diarization step.
  The model handles its 14 languages but never reports the one it detected:
  the engine returns no language on an auto-detect request. Dub and other
  flows that let you pin the language explicitly work fine; batch jobs
  cannot, so batch transcription on this engine fails the language check
  and should use another ASR engine (faster-whisper or whisper-cpp).
- Your language is one of its 14: Arabic, German, Greek, English, Spanish,
  French, Italian, Japanese, Korean, Dutch, Polish, Portuguese, Vietnamese,
  Chinese.

Accuracy on those 80 clips sat within 0.2-0.9 WER points of `faster-whisper large-v3` and the Apple-Silicon engines. That is parity evidence on a small set, not a superiority claim.

## Not suited for

- **Translation.** The model transcribes; it has no speech-to-English task.
  The engine reports `supports_translation: false`, so dub translation keeps
  its text-based path.
- **Diarization.** No speaker labels. Use
  [FunASR](funasr.md) or the pyannote route for multi-speaker audio.
- **Languages outside the 14.** Whisper remains the wide-coverage pick.

## How it runs

The engine is a sidecar: its own Python venv (its `transformers>=5.27`
conflicts with the version the app pins), its own process, the same wire
protocol as the other ASR sidecars. A crash in the engine fails one job, not
the backend. The weights are an ordinary Model Catalogue download; the app
resolves the installed snapshot and hands the sidecar a local path, so the
engine never downloads on its own.

## Setup

1. **Model Catalogue → Engines → Cohere Transcribe 2 (Nano)**: provisions the
   venv (PyTorch per your hardware: CUDA, ROCm on Linux AMD, CPU, or the
   regular macOS build).
2. **Model Catalogue → CohereLabs/cohere-transcribe-2.0-nano**: downloads the
   ~0.9 GB of weights.
3. Select it: **Settings → Models → ASR → Use**, or
   `OMNIVOICE_ASR_BACKEND=cohere-transcribe`. Auto-detect never picks it; it
   is an explicit choice like FunASR.

Manual install on a machine where the one-click path does not fit: create a
Python 3.11 venv with a matching torch build and, alongside transformers,
a torchcodec build compatible with that torch (torchcodec decodes M4A/AAC;
without it those uploads fail), for example
`uv pip install --python <directory>/.venv/bin/python "transformers[torch,audio]>=5.27.0,<6" torchcodec` (Windows: `--python <directory>/.venv/Scripts/python.exe`), so uv targets the engine venv instead of a checkout venv it happens to run from. The venv must
be named `.venv` inside the directory you point
`OMNIVOICE_COHERE_TRANSCRIBE_DIR` at (the engine resolves its interpreter at
`<directory>/.venv/bin/python` on Unix-like systems and
`<directory>/.venv/Scripts/python.exe` on Windows), and it needs a completion
marker per the installer's convention (see
`backend/services/sidecar_install.py`).

## Model selection

| Variable | Default | Meaning |
| --- | --- | --- |
| `ASR_MODEL_COHERE_TRANSCRIBE` | `CohereLabs/cohere-transcribe-2.0-nano` | HuggingFace repo to load |

An env pin is authoritative and also steers the offline preflight: when the
named repo is not installed, dub and batch fail fast with the download CTA
instead of stalling on the network. The pin must name a catalogued
repository (a `models.yaml` row for `cohere-transcribe`): an uncatalogued
repo skips the download prompt and the offline snapshot resolution, so the
engine errors even when that repo's snapshot is already in the Hugging Face
cache.

## Rights

The model weights are Apache-2.0, recorded in
`backend/config/model_licenses.json` with source and revision. The integration
code is this repository's own. As with every bundled model, the record's
review status is the source of truth for commercial clearance.

Commercial clearance for this model is unreviewed and pending: the registry
marks it `review_status: "unreviewed"` with `commercial_use: false`, and the
Apache-2.0 identifier is unverified upstream model-card metadata, not
permission confirmed for this distribution. Per the engine acceptance
guidelines (`docs/engine-acceptance.md`), unknown or conflicting terms do not
count as commercial approval.
