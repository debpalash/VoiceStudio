# Engine guides

One page per engine: what it's for, what it needs, how to enable it, and its
quirks. Select engines in **Model Catalogue** (or quick-switch with
<kbd>Ctrl</kbd>/<kbd>Cmd</kbd>+<kbd>E</kbd>), or pin one with
`OMNIVOICE_TTS_BACKEND` / `OMNIVOICE_ASR_BACKEND`.

When an engine reports itself unavailable, expand its row's **Why?** panel and
use **Learn more** to jump straight to that engine's page here. The row's own
message stays deliberately generic — an availability probe can carry local
paths or credentials, so it is never shown verbatim — and the page below is
where the actual requirements and setup steps live.

The combined engine list uses installed-package inventory so opening the TTS
page does not wait for unrelated speech-recognition runtime imports. An engine
can appear installed before its runtime is verified; selection and health checks
still validate the selected engine and report runtime failures.

The compute device (CUDA/ROCm/MPS/CPU) is auto-detected; pin it under
**Settings → Performance & Device** (or `OMNIVOICE_DEVICE`) if auto-detect
picks wrong — see [performance](../performance.md).

Measured speed/VRAM numbers live in [benchmarks](../benchmarks.md); what each
engine can do expressively in [expressive-speech](../expressive-speech.md);
sidecar disk footprints in [disk-usage](disk-usage.md); the bar a new engine
must clear in [engine-acceptance](../engine-acceptance.md).

New to VoiceStudio? Install the app first — [macOS](../install/macos.md)
(first launch needs the one-time right-click → **Open** Gatekeeper
approval), [Windows](../install/windows.md), [Linux](../install/linux.md),
[Docker](../install/docker.md).

## Text-to-speech

| Engine | Guide | Runs on | Cloning | Enabled by |
|---|---|---|---|---|
| VoiceStudio (OmniVoice) — **default** | [omnivoice](omnivoice.md) | CUDA · MPS · CPU | ✅ | installed by default |
| VoxCPM2 | [voxcpm2](voxcpm2.md) | CUDA · MPS · CPU | ✅ + voice design | `pip install "voxcpm>=2.0.3"` |
| MOSS-TTS-Nano | [moss-tts-nano](moss-tts-nano.md) | CUDA · CPU | ✅ (ref only) | clone + `uv pip install -e .` |
| KittenTTS | [kittentts](kittentts.md) | CPU | — (8 preset voices) | `pip install kittentts` |
| MLX-Audio (Kokoro, CSM, Dia, …) | [mlx-audio](mlx-audio.md) | Apple Silicon | model-dependent | `pip install mlx-audio` |
| CosyVoice 3 | [cosyvoice](cosyvoice.md) | CUDA · CPU | ✅ | clone + requirements |
| GPT-SoVITS | [gpt-sovits](gpt-sovits.md) | external server | ✅ | its own API server |
| Sherpa-ONNX | [sherpa-onnx](sherpa-onnx.md) | CUDA · CPU | — | `pip install sherpa-onnx` + model dir |
| IndexTTS 2.5 | [indextts](indextts.md) | CUDA · CPU | ✅ + emotion | one-click sidecar install |
| OmniVoice GGUF | [omnivoice-gguf](omnivoice-gguf.md) | CUDA · MPS · CPU | ✅ | native binary bundled in the desktop installers (not Intel Mac) |
| Supertonic-3 | [supertonic3](supertonic3.md) | CPU | — (7 preset voices) | `uv sync --extra supertonic` + license |
| MOSS-TTS-v1.5 (8B) | [moss-tts-v15](moss-tts-v15.md) | CUDA · CPU | ✅ | clone + env var |
| dots.tts (2B) | [dots-tts](dots-tts.md) | CUDA · CPU (not Windows; use audio.cpp dots.tts) | ✅ | clone + env var |
| OmniVoice (subprocess) | [omnivoice-subprocess](omnivoice-subprocess.md) | CUDA · MPS · CPU | ✅ | opt-in off MPS; automatic through default OmniVoice on MPS |
| PocketTTS (Kyutai) | [pockettts](pockettts.md) | CPU (not Intel Mac) | ✅ | `uv sync --extra pockettts` + license |
| Confucius4-TTS | [confucius4-tts](confucius4-tts.md) | CUDA · CPU | ✅ | clone + env var |
| Ming-3.0-tts (0.5B) | [ming-tts](ming-tts.md) | NVIDIA CUDA only | ✅ | one-click install (Linux) or clone + env var |
| ZONOS3-Small (MLX nvfp4) | [zonos3-small](zonos3-small.md) | Apple Silicon, 64 GB+ | ✅ + voice design | Model Catalogue install (own venv) + 40 GB weights row; not verified by us on hardware |
| audio.cpp (Breeze-TTS-2) | [audio-cpp](audio-cpp.md) | CPU + Vulkan/Metal/CUDA/HIP/ROCm where compiled | ✅ + voice design | prebuilt binary + env var (weights research/non-commercial) |
| audio.cpp (dots.tts SOAR) | [audio-cpp](audio-cpp.md#dotstts) | CPU + Vulkan/Metal/CUDA/HIP/ROCm where compiled, incl. Windows | ✅ | runtime + weights from Model Catalogue (Apache-2.0) |
| CosyVoice 3 GGUF | [cosyvoice-gguf](cosyvoice-gguf.md) | CPU + Vulkan (native runtime build) | ✅ reference cloning + instruct | user-built native runtime + model catalogue |
| Qwen3-TTS Base (CUDA) | [qwen3-tts](qwen3-tts.md) | NVIDIA CUDA only | ✅ (reference + transcript) | Model Catalogue install (own venv) + 1.7B Base weights row |
| Qwen3-TTS (CUDA adapter) | [mlx-audio](mlx-audio.md) | NVIDIA CUDA only | ✅ Base; voice design (VoiceDesign); 9 preset voices (CustomVoice) | local checkpoint + `VOICESTUDIO_QWEN_CUDA_MODEL` + `faster-qwen3-tts` |

Programs can read this table, per engine, from `GET /v1/audio/capabilities`
(`tts_engines`: languages, modes, tag dialect, platforms, VRAM guide); see
[speech platform](../speech-platform.md#discover-capabilities).

### Choosing by job and hardware

| Job | Engines |
|---|---|
| Voice cloning | OmniVoice (default), OmniVoice GGUF, VoxCPM2, CosyVoice 3, IndexTTS 2.5, Qwen3-TTS Base, dots.tts, Confucius4-TTS, MOSS-TTS, PocketTTS |
| Voice design from a description | OmniVoice, VoxCPM2, Qwen3-TTS VoiceDesign, audio.cpp Breeze-TTS-2, MLX Qwen3-TTS |
| Emotion or delivery direction | IndexTTS 2.5 (graded), CosyVoice 3 and VoxCPM2 (written direction), Qwen3-TTS CustomVoice |
| Inline reactions (`[laughter]`, `[sigh]`) | OmniVoice family, CosyVoice 3 (`[breath]`, `[laughter]`) |
| CPU or low-power | OmniVoice GGUF (Q4_K_M), Supertonic-3, KittenTTS, PocketTTS, Sherpa-ONNX |

**Low VRAM (4–8 GB).** Below the suggested VRAM, generation may slow down
or fail with an out-of-memory error. Try a smaller model for interactive use.

- **OmniVoice GGUF** runs the default model at Q8_0 (~945 MB) or Q4_K_M
  (~659 MB), on CUDA, Vulkan (AMD and Intel, including integrated GPUs), Metal or
  CPU. It picks the quantization for your card by itself; see
  [omnivoice-gguf](omnivoice-gguf.md).
- **audio.cpp dots.tts** runs dots.tts from a ~3 GB Q8 model; see
  [audio-cpp](audio-cpp.md#dotstts).
- **Offload to RAM after generation** frees the default engine's VRAM between
  takes so dictation and dubbing fit beside it; see
  [performance](../performance.md#offload-to-ram-after-generation).

For VoxCPM2 on a 6 GB card, use the CPU path for batch narration.
The model alone needs about 8 GB.

### Choosing by job or memory

Clients can discover `endpoints.tts_engine_capabilities` from
`GET /v1/audio/capabilities` or `GET /.well-known/voicestudio-speech`. Follow
that link to `GET /engines/tts`: each existing engine row has a
`capabilities` descriptor. Filter by `jobs` (voice cloning, design,
expressive control, or CPU) and compare `modes` and `platforms`. Jobs can
overlap. In Model Catalogue → TTS, select a job to filter the rows, then
select it again to return to the full catalogue. The descriptor and filters do
not change host routing or install availability.
`language_codes: null` means no finite adapter-wide declaration is exposed;
for a selected model, use `supported_language_names` when available. Native
reaction tags are separate from VoiceStudio's shared Generate markup.

- **Cloning on a small GPU or CPU:** try [OmniVoice GGUF](omnivoice-gguf.md)
  with its automatic quant selector. The engine's capabilities link to its
  quant picker API. Q8 and Q4 file sizes are download sizes, **not** peak
  VRAM or guarantees of fitting. Run the existing GGUF self-test, then try
  a representative passage and keep the first-take and warm timings separate.
- **Preset voices without GPU memory:** [KittenTTS](kittentts.md) (English)
  or [Supertonic-3](supertonic3.md) (see its language and license information).
  For CPU cloning, [PocketTTS](pockettts.md) is another option; check the
  supported platforms and languages in its guide.
- **Sharing GPU memory with ASR or another app:** the built-in OmniVoice can
  [offload to RAM after a generation](../performance.md#offload-to-ram-after-generation).
  This frees memory between takes, not during inference, and the next take
  pays for moving the model back to the GPU.
- **Voice design:** [VoxCPM2](voxcpm2.md) supports design, but below the
  recommended GPU memory, prefer a supported CPU path or a documented
  alternative. Community measurements in [#4696](https://github.com/debpalash/VoiceStudio/issues/4696)
  used an experimental managed-memory setup on an NVIDIA GPU. That is
  not a VoiceStudio runtime mode, an AMD result, or a supported minimum.
  Use `recommended_vram_gb` as advisory metadata when present, not a
  guarantee; `null` does not mean zero memory is required.

## Sound effects (not speech)

| Engine | Guide | Runs on | Enabled by |
|---|---|---|---|
| MOSS-SoundEffect v2.0 | [moss-soundeffect](moss-soundeffect.md) | CUDA (NVIDIA), or Apple Silicon with 16 GB of memory (MLX) | Install button on Tools → Sound effects (desktop and web only; Apache-2.0) |

### Reference clip length

In **Choose a voice**, select **Use voice** beside a saved voice. To supply a clip,
use **Add a new voice** on the same page. Select **Upload audio** to browse or
drop a clip there. Choose your input device and channels in the **Record** panel.

On a fresh profile library, **Demo Voice** is ready to select. **Hear demo**
plays a bundled result without model weights. When setup requires a model, the
download button shows its name and published size when the catalogue provides
them.

Voice Clone accepts clips up to 75 seconds and recommends 5–15 seconds of clean
speech. A reference recorded in the app stops by itself just before that limit, so the
take is kept rather than rejected. How much of a longer clip reaches the model depends on the engine; the
Voice Clone screen says which applies, and `GET /engines` reports it per engine
as `max_ref_seconds` and `ref_strategy`.

| Engine | Uses | From a longer clip |
|---|---|---|
| VoiceStudio (OmniVoice), OmniVoice (subprocess) | up to 20 s | picks the 15 s passage with the most speech and transcribes it (`best_window`) |
| VoxCPM2 | up to 30 s | keeps the first 30 s after edge-silence trim (`head`) |
| Other engines | not verified | the clip is passed through (`null`) |

A whole-clip transcript cannot match a passage the engine cuts out, so automatic
and saved transcripts are ignored when the clip is over the limit. A transcript
sent with a `/generate` request for an OmniVoice clip longer than 20 s, whether
an upload or a saved voice, is rejected with `[clone_ref_too_long]`: trim both
to the same passage, or leave the transcript out. The limits are the same when
an engine runs in its own environment.

## Speech-to-text

| Engine | Guide | Runs on | Best at | Enabled by |
|---|---|---|---|---|
| WhisperX | [whisperx](whisperx.md) | CUDA · CPU | dubbing (word timestamps + diarization) | installed by default |
| Faster-Whisper | [faster-whisper](faster-whisper.md) | CUDA · CPU | general transcription | installed by default |
| Faster-Whisper (isolated) | [faster-whisper-isolated](faster-whisper-isolated.md) | CUDA · CPU | unattended batches | opt-in pick |
| MLX Whisper | [mlx-whisper](mlx-whisper.md) | Apple Silicon | Mac default | `pip install mlx-whisper` |
| PyTorch Whisper | [pytorch-whisper](pytorch-whisper.md) | CUDA · MPS · CPU | ROCm hosts | installed by default |
| whisper.cpp | [whisper-cpp](whisper-cpp.md) | CPU · Vulkan · CUDA · Metal | AMD GPUs, native CLI | your own `whisper-cli` + GGML model |
| Parakeet TDT (NeMo) | [nemo-parakeet](nemo-parakeet.md) | CUDA · CPU | 25 languages, fast CPU | separate venv (never the app's) |
| Parakeet TDT (MLX) | [parakeet-mlx](parakeet-mlx.md) | Apple Silicon | dictation, 25 EU languages | default on mac-ARM source installs |
| Moonshine | [moonshine](moonshine.md) | CPU | edge/low-power, no timestamps | included; install its model |
| FunASR (SenseVoice) | [funasr](funasr.md) | CUDA · CPU | 50+ languages, inline diarization | `pip install funasr` |
| Cohere Transcribe 2 (Nano) | [cohere-transcribe-nano](cohere-transcribe-nano.md) | CUDA · MPS · CPU | fast multilingual transcription off Apple Silicon, word timestamps | one-click sidecar install + model download |
| Sherpa-ONNX dictation | [sherpa-onnx-asr](sherpa-onnx-asr.md) | CPU | live streaming dictation | curated model download |
| OpenAI-compatible (local or remote) | [openai-compatible-asr](openai-compatible-asr.md) | network | a configured endpoint; loopback stays local | Model Catalogue |

While you have not chosen a speech-to-text engine, VoiceStudio picks one for your
hardware. If that engine's default Whisper model is not installed but another
multilingual Whisper model is, it uses the strongest one installed instead of
asking for a download, for transcription, dubbing and dictation. Models limited
to some languages (Distil-Whisper, Parakeet, Moonshine) are not used this way:
select them yourself. An engine or model you chose is never swapped. AMD GPUs
that use PyTorch Whisper keep that engine and its own model.

Speaker diarization is not an engine registry of its own — the dub pipeline
uses pyannote (HF-gated; see [diarization](../features/diarization.md)) and
FunASR can diarize inline with its `cam++` speaker model.
