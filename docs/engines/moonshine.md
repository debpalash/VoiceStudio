# VoiceStudio — Moonshine Engine

Moonshine is an edge-optimized ASR family built for CPU-only machines.
Unlike Whisper it processes variable-length audio (no padding everything to
30 s), which keeps latency low on short clips — sub-200 ms class on capture
buffers. It's the lightest local option for quick transcription on hardware
where even int8 whisper-large is too slow.

## Selecting it

- No extra package: it runs on the transformers library VoiceStudio ships.
- **Settings → Models**, ASR tab: install Moonshine base (0.25 GB) or tiny
  (0.11 GB), then **Use** on the Moonshine row, or set
  `OMNIVOICE_ASR_BACKEND=moonshine`.

Auto-detect never picks it; it's an explicit opt-in.

## Best at

- **Quick notes and short-clip transcription on low-power CPU machines.**
- Environments where a sub-1 GB footprint matters more than word timing or
  language coverage.

## Not suited for

- **Dubbing.** Output is plain text in pieces of up to 30 seconds, **without
  word or sentence timestamps**, so there's nothing for lip-sync
  or subtitle timing to work with. Use a Whisper-family engine or
  [sherpa-onnx-asr](sherpa-onnx-asr.md) for those jobs.
- Multilingual work: results report English; for broad language coverage use
  [whisperx](whisperx.md) or [funasr](funasr.md).

## Platform support

CPU only, by design — macOS, Windows, and Linux. It claims no GPU.

## Model selection

`ASR_MODEL_MOONSHINE`: `moonshine/base` (default), `moonshine/tiny`, or the full
path of a folder with the files of either repository. See [downloading-models](../downloading-models.md).

## Quirks

- The model loses and repeats sentences in long audio, so recordings are cut
  at pauses into pieces of up to 30 seconds. Segment bounds are those cuts.
- A `useful-moonshine-onnx` setup you made yourself, with its model already
  downloaded, keeps working while no Moonshine model from the catalogue is
  installed.
