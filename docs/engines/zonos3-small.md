# ZONOS3-Small (MLX nvfp4, opt-in engine)

> **Status: not yet verified by us on hardware.** We have not run the 40 GB
> model. We ran the pinned runtime and this engine's sidecar on a tiny
> random-weight language model, which shows the code paths connect and says
> nothing about speech quality, speed or memory use.

[ZONOS3-Small](https://huggingface.co/Zyphra/ZONOS3-Small) is Zyphra's
mixture-of-experts audio model. VoiceStudio runs the 4-bit
[`mlx-community/ZONOS3-Small-nvfp4`](https://huggingface.co/mlx-community/ZONOS3-Small-nvfp4)
conversion for speech, voice cloning and voice description, at 44.1 kHz.

It is strictly opt-in: it is never the default engine or an automatic fallback.

## Requirements

| | |
|---|---|
| Computer | Apple Silicon Mac, **64 GB of memory or more**, macOS 14 or newer |
| Not supported | Windows, Linux, Intel Macs, smaller Macs |
| Disk | 40 GB of weights, plus about 3 GB for the engine's environment |

The figures below come from the model author's card (a 64 GB M4 Pro). We have
not measured them.

- About 41 GB of memory at peak, 44 GB with very long inputs.
- 0.75 to 0.85 seconds per second of audio once warm. The first run, a new
  cloned voice and dialogue took 1.1 to 2.6.

Before loading the model, VoiceStudio refuses with a message if the Mac has
less than 64 GB, or less than 42 GB of free memory. Close other large apps if
you see the second one.

## Install

1. **Model Catalogue → ZONOS3-Small → Install** builds the engine's own Python
   3.11 environment. The app's own `mlx-audio` and other engines are untouched.
2. In **Model Catalogue**, download the **ZONOS3-Small nvfp4** weights row
   (40 GB, shown before you start; the usual disk-space check applies).
3. Select **ZONOS3-Small** (TTS tab → **Use**).

The runtime is not in any `mlx-audio` release yet. The install fetches the
source archive of one reviewed commit,
[`cguldogan/mlx-audio@c302cc2`](https://github.com/cguldogan/mlx-audio/commit/c302cc23438b1d43b7c1b492f33b5b85ce422bee)
(upstream pull request
[Neywa-Labs/mlx-audio#1360](https://github.com/Neywa-Labs/mlx-audio/pull/1360)),
and its packages from PyPI or your mirror. The weights are pinned to revision
`e6c2dd6044cc5b5419e3d71c2edeb87c72d4ed96`. Generation loads only that local
copy, with the Hugging Face Hub offline, and never downloads.

## Use

- **Voice cloning:** choose a voice or add a reference clip of up to 75
  seconds, the app's limit (the model itself reads up to 240). A transcript is
  optional. Use voices you have permission to clone.
- **Voice description:** Voice Design text describes the voice or delivery.
- **Seed:** the same seed, text and settings repeat a take.
- **Speed:** the model has no speed control, so the audio is time-stretched
  afterwards.
- **Language:** it follows the text; there is no language setting. Write
  numbers as words when their reading matters.
- **Markup:** the model's `[pause:1.5]` and event tags such as `[laughs]` pass
  through in the text. We have not checked how they sound.

`OMNIVOICE_ZONOS3_SMALL_RECV_TIMEOUT_S` sets how long a silent engine process
is tolerated (default 900 s). Cancelling a generation or unloading the engine
ends its process.

## Limits

Not available: transcription, translation, chat, sound generation, streaming
and multi-speaker dialogue with several reference clips.

## Licence

The model card lists **Apache-2.0** for the weights; the runtime fork is MIT.
The bundled codec's terms are still to be reviewed (see the licence registry).

## Remove

**Delete** on the engine removes its environment. Delete the weights row in
Model Catalogue to free the 40 GB.
