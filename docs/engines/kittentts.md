# VoiceStudio — KittenTTS Engine

KittenTTS (KittenML) is the lightweight English "flash" tier: a 25–80 MB
ONNX model with 8 preset voices that runs realtime on any CPU — no torch, no
CUDA, no GPU of any kind. Use it when you just need quick English narration
(voiceovers, demo reads, short phrases) with no reference sample.

First-run setup offers it as the small starter voice (**Get the small voice**), so you can try
VoiceStudio before the main voice model has downloaded. Once that model has downloaded, VoiceStudio
switches to it. If you pick KittenTTS when the main model is already installed, your choice stays.

## When to pick it

- English-only content where speed and a tiny install matter more than
  cloning.
- Machines with no usable GPU.

The trade-off against [OmniVoice](omnivoice.md): no voice cloning, English
only — but a much faster and much smaller install.

## Setup

```bash
pip install kittentts
```

Then select the engine via **Model Catalogue** (TTS tab → **Use**) or
`OMNIVOICE_TTS_BACKEND=kittentts`.

## Voices

Eight preset voices, four male/female pairs:

```text
expr-voice-2-m  Jasper    expr-voice-2-f  Bella   (default: expr-voice-2-f)
expr-voice-3-m  Bruno     expr-voice-3-f  Luna
expr-voice-4-m  Hugo      expr-voice-4-f  Rosie
expr-voice-5-m  Leo       expr-voice-5-f  Kiki
```

The app's main voice picker shows the names. Requests use the IDs.

The app and the speech API refuse any other name with a message that lists
these eight.

The speech API ignores upper and lower case in these names. It also accepts the
name of a saved voice, `default` and OpenAI's own voice names (such as `alloy`);
all of those speak in the default voice, because this engine cannot clone.
When several saved voices share the name, the request is refused with HTTP 409
and `ambiguous_voice`; send the voice's ID instead.
`preset_voice` on `/generate` accepts only the listed names.

## Model selection

| Variable | Default | Meaning |
| --- | --- | --- |
| `OMNIVOICE_KITTENTTS_MODEL` | `KittenML/kitten-tts-mini-0.8` | HuggingFace checkpoint to load |

The ~80 MB model downloads from HuggingFace on first use (retried once on a
flaky connection). See [downloading-models.md](../downloading-models.md).

## Behaviour notes

- Output is 24 kHz mono.
- CPU-only by design — the ONNX graph has no CUDA/MPS path.
- Non-English `language` values are ignored with a log line pointing at
  OmniVoice; reference audio is likewise ignored (no cloning).
- **Long-input hardening
  ([#1173](https://github.com/debpalash/VoiceStudio/issues/1173)):** the
  shipped ONNX graph has a hard 512-token cap, and phonemization can expand
  text massively (digits especially). VoiceStudio pre-measures every chunk
  with the model's own tokenizer and splits oversized chunks at word
  boundaries, so long or digit-heavy inputs no longer abort inside
  onnxruntime with an opaque "invalid expand shape" error.

## Known limits

- English only; no cloning, no voice design, no emotion controls
  (see [expressive-speech.md](../expressive-speech.md)).
- Preset voices only — speed is the one knob.

## Troubleshooting

- Engine unavailable: `pip install kittentts` into VoiceStudio's Python
  environment and restart.
- Model load fails with `EspeakDataError`: espeak-ng (the phonemizer behind
  KittenTTS) cannot open its data folder, usually because the install path is
  too long or contains non-ASCII characters. VoiceStudio already retries with a
  short copy in `%PROGRAMDATA%` (Windows), `~/.cache` or the temp folder; if
  none is writable, set `OMNIVOICE_ESPEAK_DATA_CACHE` to a short, writable
  ASCII folder (for example `C:\espeak`) and restart. Older builds exited the
  whole backend with `Error processing file '…phontab'` here.
- Other issues: [install/troubleshooting.md](../install/troubleshooting.md).

See also: [benchmarks.md](../benchmarks.md),
[disk usage](disk-usage.md).
