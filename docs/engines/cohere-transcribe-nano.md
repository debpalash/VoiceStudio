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

The engine is a sidecar: its own Python venv (its `transformers` 5.27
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

Audio is decoded by the app's own FFmpeg before it reaches the engine, so M4A,
video containers and the rest work as they do elsewhere; the engine's venv needs
no decoder.

Manual install on a machine where the one-click path does not fit, from a
source checkout:

1. Create a Python 3.11 venv named `.venv` inside a directory of your choice:
   `uv venv --python 3.11 <directory>/.venv`
2. Install the pinned set into that venv, not the checkout's:
   `uv pip install --python <directory>/.venv/bin/python -r backend/engines/cohere_transcribe/requirements.txt torch==2.11.0 torchaudio==2.11.0`
   (Windows: `--python <directory>/.venv/Scripts/python.exe`). Pick the torch
   build for your hardware with the matching PyTorch index.
3. Create an empty file named `.voicestudio_install_complete` in `<directory>`.
4. Set `OMNIVOICE_COHERE_TRANSCRIBE_DIR=<directory>` and restart.

## Cancelling

Cancelling a transcription stops the engine process; the next job starts a new
one and loads the model again.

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

| Component | Licence | Source and revision |
| --- | --- | --- |
| Weights, including the word-timestamp heads used for alignment | Apache-2.0, stated by the model card | [CohereLabs/cohere-transcribe-2.0-nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano) at `bb5db01cc62986c11ea68c7e141ca95a262cc35b` |
| Tokenizer and `alignment_tokenizer/` | No separate statement; shipped in the model repository under its card | same repository and revision |
| Model code (`cohere_asr_v2`) | Apache-2.0 | [huggingface/transformers](https://github.com/huggingface/transformers) 5.27.1, `7c10499824af65dad91c0f7e0122ab6282d5994c` |
| Forced-alignment routine | BSD-2-Clause | [pytorch/audio](https://github.com/pytorch/audio) `torchaudio` 2.11.0 |
| Integration code | This repository's licence | `backend/engines/cohere_transcribe/` |

The model repository is not gated and contains no `LICENSE` file; the card says
"This model is governed by an Apache 2.0 license." Commercial clearance is
unreviewed: the registry (`backend/config/model_licenses.json`) keeps
`review_status: "unreviewed"` and `commercial_use: false`. Credit: Cohere and
Cohere Labs.
