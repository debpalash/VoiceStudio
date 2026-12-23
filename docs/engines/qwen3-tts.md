# VoiceStudio — Qwen3-TTS Base on NVIDIA CUDA

Qwen3-TTS Base (Alibaba's Qwen team, Apache-2.0 per the model card) clones a
saved voice from its reference clip **and its transcript**, in 10 languages:
Chinese, English, Japanese, Korean, German, French, Russian, Portuguese,
Spanish and Italian. Output is 24 kHz mono.

This page covers the CUDA engine, id `qwen3-tts`. On Apple Silicon the same
model family runs through the MLX adapter instead; see
[mlx-audio](mlx-audio.md).

## Requirements

- An NVIDIA GPU on Linux or Windows. About 6 GB of VRAM: a warm 1.7B Base
  render peaked at 5.6 GB in testing, so on a 6 GB card the previous engine is
  unloaded first and the two can't stay loaded together.
- About 10 GB of disk for the engine's own environment and 4.3 GB for the
  weights.

## Install (Model Catalogue)

1. **Settings → Model Catalogue → Qwen3-TTS Base (CUDA) → Install.** This
   creates a separate Python environment under the app's engines folder with
   the versions the engine needs (`faster-qwen3-tts`, `transformers==5.15.1`,
   `accelerate==1.12.0` and a CUDA build of PyTorch). Nothing is installed
   into VoiceStudio's own environment.
2. **Download the "Qwen3-TTS 1.7B Base" weights row** in the same catalogue.
   The download is pinned to a reviewed revision. Generation never downloads.
3. Pick **Qwen3-TTS Base** as the engine and generate with a saved voice that
   has a transcript.

`OMNIVOICE_QWEN3_TTS_DIR` records the engine's environment folder; the
installer sets it. To use another local checkpoint folder instead of the
catalogue download, set `VOICESTUDIO_QWEN_CUDA_MODEL` to it (the folder
holding `config.json`) and restart.

## Don't install it into the server's environment

Older instructions said to `pip install faster-qwen3-tts` into VoiceStudio's
own environment. Don't: it replaces the server's `transformers`, `accelerate`
and PyTorch with the versions it pins, which can break every other engine, and
with the server's newer `transformers` the checkpoint fails to load
(`AutoConfig.from_pretrained() got multiple values for keyword argument
'_from_auto'`). An install made that way still works (the in-process engine
runs when the catalogue environment is absent), but the catalogue install is
the supported path, and once it exists the engine runs from there.

## Limits

- **Speed and duration** must stay at their defaults; `[slow]`, `[fast]` and
  `[emphasis]` are refused with "requires default speed and duration".
- `[pause 500ms]` and `[spell]…[/spell]` work. Reaction tags such as
  `[laughter]` are not part of the model's vocabulary and are spoken as words.
- Voice design (a voice from a description alone) isn't offered by this Base
  checkpoint.
- In the catalogue environment the engine renders each sentence whole; native
  chunk streaming is available only to an in-process install.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `OMNIVOICE_QWEN3_TTS_DIR` | set by the installer | The engine's own environment |
| `VOICESTUDIO_QWEN_CUDA_MODEL` | the catalogue download | A local checkpoint folder instead |
| `OMNIVOICE_QWEN3_TTS_RECV_TIMEOUT_S` | `900` | How long the app waits on a quiet engine process |

### Blend two saved voices

With Qwen3-TTS Base active, open Voice Clone and choose a saved voice. Use
**Blend voices** to choose another saved recording and adjust the contribution
of each voice. Use recordings of 1–75 seconds supported by the local speaker encoder, such as WAV or FLAC. Qwen creates its
native speaker embeddings from the recordings, interpolates them at the chosen
ratio, then synthesizes the script conditioned on the blended embedding. This
mode does not need reference transcripts. Audition the result and save a
suitable take as a new profile to use the new voice in other workflows. The
source profiles are preserved. Results depend on the voices used and cannot
be guaranteed to exhibit an exact perceptual mixture. This option is available
for Qwen3-TTS Base on its supported CUDA hardware.
