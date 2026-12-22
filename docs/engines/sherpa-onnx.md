# VoiceStudio — Sherpa-ONNX Engine

Sherpa-ONNX (k2-fsa/sherpa-onnx) is a unified C++ ONNX runtime that wraps
20+ TTS model families (VITS, MeloTTS, Piper, Kokoro, Matcha, and more)
behind one API, with pre-built wheels for Linux, Windows, and macOS (x86 and
ARM). You bring the models: point VoiceStudio at a downloaded sherpa-onnx TTS model
directory, or at a folder of them. VITS (including Piper and MeloTTS) and
Kokoro models load; Matcha and Kitten models do not.

## When to pick it

- You want a specific community model (e.g. a Piper or VITS voice for your
  language) that no other engine hosts.
- You need a dependable CPU engine with optional CUDA acceleration.

## Setup

1. Install the runtime:

   ```bash
   pip install sherpa-onnx
   ```

2. Download a TTS model from the
   [sherpa-onnx releases](https://github.com/k2-fsa/sherpa-onnx/releases)
   and unpack it somewhere permanent.

3. Point VoiceStudio at the model directory and restart:

   ```bash
   export OMNIVOICE_SHERPA_MODEL=/path/to/model-dir
   ```

4. Select the engine via **Model Catalogue** (TTS tab → **Use**) or
   `OMNIVOICE_TTS_BACKEND=sherpa-onnx`.

A model directory must contain `tokens.txt` and one model: either
`model.onnx`, or the voice-named `.onnx` file found in a Piper archive. When
present, `espeak-ng-data/` is used for Piper phonemization and `lexicon.txt` is
used by lexicon-driven VITS models such as MeloTTS and Chinese voices; neither
requires another setting. A directory with `voices.bin` is loaded as Kokoro
and also needs `espeak-ng-data/`; its `lexicon*.txt` files are picked up.

Sherpa-ONNX has no bundled default model, so the engine reports unavailable — with the
reason — until `OMNIVOICE_SHERPA_MODEL` points at a valid directory. (Before
this gate, selecting the engine unconfigured produced a failure mislabeled
as out-of-memory —
[#919](https://github.com/debpalash/VoiceStudio/issues/919).)

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `OMNIVOICE_SHERPA_MODEL` | unset | One unpacked model directory, or a folder of model directories. |

### Example: a US English Piper voice

```bash
curl -LO https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-piper-en_US-lessac-medium.tar.bz2
tar xjf vits-piper-en_US-lessac-medium.tar.bz2
export OMNIVOICE_SHERPA_MODEL="$PWD/vits-piper-en_US-lessac-medium"
```

Any other Piper voice is set up identically; just swap in its archive name and
the folder it unpacks to.

### Example: a folder with several voices

```bash
mkdir -p ~/sherpa-voices && cd ~/sherpa-voices
base=https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models
for name in vits-piper-de_DE-thorsten-medium \
            vits-piper-de_DE-thorsten_emotional-medium \
            kokoro-multi-lang-v1_0; do
  curl -LO "$base/$name.tar.bz2" && tar xjf "$name.tar.bz2"
done
export OMNIVOICE_SHERPA_MODEL="$PWD"
```

On Windows (PowerShell), with `curl.exe` and `tar` as shipped with Windows:

```powershell
New-Item -ItemType Directory -Force "$HOME\sherpa-voices" | Out-Null
Set-Location "$HOME\sherpa-voices"
$base = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models"
foreach ($name in "vits-piper-de_DE-thorsten-medium", "kokoro-multi-lang-v1_0") {
  curl.exe -LO "$base/$name.tar.bz2"
  tar xjf "$name.tar.bz2"
}
[Environment]::SetEnvironmentVariable("OMNIVOICE_SHERPA_MODEL", "$PWD", "User")
```

The downloaded archives are ignored by the scan and can be discarded. For the
desktop app you can instead add the line
`OMNIVOICE_SHERPA_MODEL=/path/to/sherpa-voices` to `~/.config/omnivoice/env`
(`%USERPROFILE%\.config\omnivoice\env` on Windows). Restart once after
setting it.

## Voices

The **Preset voice** picker lists what is installed:

- One entry per model, named after its folder.
- Multi-speaker models get one entry per speaker, `folder · name`, using the
  names in Piper's `*.onnx.json` or the model's own metadata, and
  `folder · Speaker N` when there are none.
- The first entry, in folder-name order, is the default voice.
- Picking another voice loads its model on the next render; one model stays
  loaded at a time. Adding or removing a model folder needs no restart.
- The folder is scanned one level deep. Subfolders without a usable model, with
  several `.onnx` files and no `model.onnx`, or that link outside the folder are
  skipped.
- At most 256 speakers per model and 1000 voices are listed; the rest cannot be
  picked.
- A single-speaker folder named like a reserved voice (`default`, `alloy`, …) is
  listed as `folder · Speaker 0`, because those names mean the default voice.
- The API takes the same names (`preset_voice` on `/generate`, `voice` on
  `/v1/audio/speech`). An unknown name is refused.

Every voice in a folder is returned at the highest sample rate among its
models. Audiobook, Stories and dubbing renders use the default voice.

## Licences

Models supplied through this directory remain subject to their own licence
terms. Because VoiceStudio does not provide or catalogue this model, its
catalogue licence prompt does not cover it. Read the model card included in
the unpacked folder before using or distributing generated audio.

## Behaviour notes

- A single model directory returns the model's own sample rate (22.05 kHz when
  it does not state one before loading).
- CPU is the universal baseline; the CUDA onnxruntime provider is available
  on Linux/Windows installs.
- **No cloning**: voices come from the model itself. Speed is supported.
- Languages depend entirely on the model you download. Kokoro phonemizes in the
  language you choose; with **Auto** it uses the voice's own language, read from
  names such as `pf_dora`.

## Known limits

- The folder is set through `OMNIVOICE_SHERPA_MODEL`; there is no Settings
  control, and Model Catalogue does not download these models.
- No voice design, no reference-audio cloning, no emotion controls
  (see [expressive-speech.md](../expressive-speech.md)).

## Troubleshooting

- "OMNIVOICE_SHERPA_MODEL not set" / "No model.onnx in …": follow Setup
  above — the variable must point at an *unpacked* model directory or a folder
  of them, not at a downloaded archive. A directory with multiple `.onnx` files
  and no exact `model.onnx` is rejected because the intended voice is unclear.
- On Windows, if a model fails to load from a path with non-ASCII characters,
  move it to a plain ASCII path: the native runtime opens the files itself.
- Number reading depends on whether the model language has a supported text
  normalizer. Comma decimals such as `2,5` reach the voice as digits; write
  them as words (for example, “two point five”) for more reliable speech.
- Other issues: [install/troubleshooting.md](../install/troubleshooting.md).

See also: [benchmarks.md](../benchmarks.md),
[languages.md](../languages.md),
[disk usage](disk-usage.md).
