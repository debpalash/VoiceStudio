# VoiceStudio — audio.cpp Engines (Breeze-TTS-2, dots.tts, Fish Audio Drama 3)

[audio.cpp](https://github.com/0xShug0/audio.cpp) is a pure-C++ ggml audio
inference framework with prebuilt binaries for Windows, macOS, and Linux and
no Python dependency. VoiceStudio discovers the compute providers compiled
into the installed binary and selects the best available device. VoiceStudio drives its
`audiocpp_server` over loopback HTTP. Three engines share one runtime:

- **`audiocpp`** — the **`breeze_tts`** family: **Breeze-TTS-2** (BreezeBlue,
  3B params, English + Chinese, voice clone + voice design + voice direction,
  24 kHz). Research/non-commercial weights.
- **`audiocpp-dots`** — the **`dots_tts`** family: **dots.tts SOAR**
  (multilingual zero-shot voice cloning, Apache-2.0). See [dots.tts](#dotstts).
- **`audiocpp-drama3`** — the **`fish_drama3`** family: **Fish Audio Drama 3**
  (35B-A3B MoE, multilingual voice cloning, 44.1 kHz). Built with Fish Audio.
  See [Fish Audio Drama 3](#fish-audio-drama-3).

> **Opt-in, and never a default.** Select `audiocpp`, `audiocpp-dots` or `audiocpp-drama3`
> explicitly in **Model Catalogue → Engines** (or `OMNIVOICE_TTS_BACKEND`).

## License — read before enabling

- **audio.cpp code:** Apache-2.0.
- **Breeze-TTS-2 weights** (upstream `BreezeBlue/Breeze-TTS-2` and the
  `audio-cpp/audio.cpp-gguf` GGUF repack): **research and non-commercial
  use only** under the [BreezeBlue Research and Non-Commercial License](
  https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE).
  Self-hosted outputs inherit the restriction; a BreezeBlue paid
  subscription covers hosted-platform outputs only, not this engine.
- **Fish Audio Drama 3 weights** (upstream `fishaudio/drama-3` and the
  `Jmica/Drama-3-GGUF` repack): the [Fish Audio Community License v1.0](
  https://huggingface.co/fishaudio/drama-3/blob/78e5ab79e49aa9a25abe8799eff2c4d73a1c3216/LICENSE).
  Free for research and non-commercial use; commercial use only while your
  annual revenue is under USD 500,000; never as a hosted API, model-hosting or
  text-to-speech service. You may not imitate an identifiable person's voice
  without their consent, impersonate anyone, remove its watermark, or use its
  output to train other speech models. VoiceStudio asks you to accept these
  terms before the first Drama 3 generation. **Built with Fish Audio.** It is
  available in the free app only, not in VoiceStudio Pro.

## Platform support

| Host | Binary | Compute |
|---|---|---|
| Windows x64 | CPU, Vulkan, CUDA 12.4/13.3 prebuilts | CPU, Vulkan, CUDA |
| Linux x64 | CPU and Vulkan prebuilts (need GLIBC 2.43, see below) | CPU, Vulkan; CUDA/ROCm from a self-build |
| macOS arm64 | upstream Metal prebuilt | Metal + CPU |
| macOS x64 | upstream `metal` archive (Metal disabled by upstream) | CPU |
| Linux aarch64 | none upstream | unavailable in v1 |

VoiceStudio runs `audiocpp_server --list-devices` once per installed binary,
prefers CUDA, ROCm, Metal, then a discrete Vulkan GPU, and keeps CPU as a safe
fallback. If the automatic choice cannot run a model at all, for example because
of a faulty graphics driver or too little memory, the same request is repeated on
the next device and that model stays there until VoiceStudio restarts. A device
you chose yourself is never replaced. Device numbers are local to each backend registry. The Q8_0 GGUF is
approximately 4.73 GiB, plus runtime memory.

For Breeze-TTS-2 and dots.tts, allow about 6 GB of dedicated VRAM on CUDA,
HIP or discrete Vulkan GPUs. Metal and Vulkan integrated GPUs use unified memory.
[Drama 3](#fish-audio-drama-3) has its own memory settings.

## Install

On a supported desktop, install the model from **Settings → Models**, then use
**Install** on the audio.cpp engine row (the TTS rows and the Sortformer
diarisation row install the same shared runtime). VoiceStudio fetches
the pinned archive from GitHub, or the same file through `gh-proxy.com` when
GitHub is blocked, drops the connection or crawls. It resumes an interrupted
download for as long as each connection brings it further, and **Install** goes on
from what a failed try left. It verifies the published size and SHA-256, rejects unsafe archive paths, probes its device list, and installs it under the update-surviving
app-data engine directory. The action is explicit; generation never downloads
or updates executable code.

**Cancel** next to a running runtime install stops it. An audio.cpp runtime
already in use stays as it is; the next install downloads the file again. If the
self-check fails, the error names what this computer lacks.

**Linux system libraries.** The v0.9.7 Linux prebuilts need GLIBC 2.38 or newer,
which includes the Ubuntu 24.04 base of the VoiceStudio Docker image. On an older
system the install stops at its self-check and names the missing version. Use
pyannote for diarisation there, or point `OMNIVOICE_AUDIOCPP_BIN` at a runtime
built on that system.

**Windows without a graphics driver.** On a virtual machine, or before the
graphics driver is installed, audio.cpp runs on the CPU. After you install the
driver it finds the GPU at the next start of VoiceStudio.

**Docker.** The Linux prebuilt crashes at startup, even on CPU, when the system
has no Vulkan driver (ICD) at all. The Docker image therefore ships Mesa's
Vulkan drivers (lavapipe runs on the CPU) and asks the NVIDIA Container Toolkit
for the `graphics` capability, which mounts the host driver's Vulkan ICD so
audio.cpp can use an NVIDIA GPU. If you override `NVIDIA_DRIVER_CAPABILITIES`,
keep `graphics` in it for GPU use; without it audio.cpp runs on the CPU.

**Updating from an earlier pin.** VoiceStudio now pins audio.cpp v0.9.7. An
app-managed v0.9.4 or v0.7.4 runtime keeps working until you click **Install**
again; installed models are reused as they are, with no re-download. Drama 3
needs v0.9.3 or newer. If the new runtime fails its device self-check on your
computer, the install stops with an error that says so and the earlier runtime
stays in use.

For a user-managed runtime:

1. Download the v0.9.7 prebuilt for your platform from
   [audio.cpp releases](https://github.com/0xShug0/audio.cpp/releases/tag/v0.9.7)
   and extract it. Use the `vulkan-portable` archive on Windows and Linux for broad GPU
   support (the plain builds need newer processors). On Windows it also runs
   without a graphics driver, on the CPU; on Linux, install a Vulkan driver
   such as Mesa's software one if it crashes at start (see **Docker** above). Use the CPU archive to
   never use the GPU, or the matching CUDA
   archive on Windows for NVIDIA. A Windows CUDA install needs both the
   `bin-…-cuda…` and matching `cudart-…-cuda…` archives extracted into the
   same directory, as required by upstream. Linux archives do not preserve the
   executable bit, so run `chmod +x audiocpp_server` after extracting one.

   Verify the archive before extracting it. The pinned SHA-256 checksums are:

   | Archive | SHA-256 |
   |---|---|
   | `audio-v0.9.7-bin-windows-x64-cpu-portable.zip` | `d6eb194ad9e009d962ac0274825bb042e12d9db82976ca992d6c27cbc6bd078f` |
   | `audio-v0.9.7-bin-windows-x64-vulkan-portable.zip` | `8adbafdc9156f6ed5b5e2d15c9e4ece773f5b21a532ff3e28f106b5e5222ae36` |
   | `audio-v0.9.7-bin-windows-x64-cuda12.4.zip` | `441597172ea58ce1ff8d0b78e30e65dbc71897cb8d2abd6df0bc717e64120cce` |
   | `audio-v0.9.7-cudart-windows-x64-cuda12.4.zip` | `4a4118d416c211671709c2237cd0ea3b8be4783f02ad894dff8571fabf4cc99a` |
   | `audio-v0.9.7-bin-windows-x64-cuda13.3.zip` | `151c940ec23a0cfa1b6daba554f086bc4e232762095350c6f519c104b30125c7` |
   | `audio-v0.9.7-cudart-windows-x64-cuda13.3.zip` | `09da3ba1498629ffd21a085ae14d66cc191f3c80faec30307a04301419da74b0` |
   | `audio-v0.9.7-bin-ubuntu-x64-cpu.tar.gz` | `6d6069c2a14dab9f128476b3e440147678cf5a96a48f22f6889ce605aff9bb57` |
   | `audio-v0.9.7-bin-ubuntu-x64-vulkan-portable.tar.gz` | `31b238ae41289fd72829fd0bf83c0813eef9e4ba99dcb407baf64161875eb91a` |
   | `audio-v0.9.7-bin-macos-arm64-metal.tar.gz` | `10a56675e169c68a3c61fbf87d9243e3cb549352e74babc919cdf93ab86f215f` |
   | `audio-v0.9.7-bin-macos-x64-metal.tar.gz` | `0f9a802e43ac100f62704e50858c2d1373b4e7d4803c0f1f7cbdc3485ae3779c` |

   Run `sha256sum <archive>` on Linux, `shasum -a 256 <archive>` on macOS,
   or `Get-FileHash <archive> -Algorithm SHA256` in PowerShell and compare the
   complete result with the table.
2. Set `OMNIVOICE_AUDIOCPP_BIN` to the `audiocpp_server` binary
   (`audiocpp_server.exe` on Windows):

   ```bash
   # macOS / Linux
   echo 'export OMNIVOICE_AUDIOCPP_BIN=$HOME/apps/audio.cpp/audiocpp_server' >> ~/.zshrc
   source ~/.zshrc
   ```

   Alternatively set `OMNIVOICE_AUDIOCPP_DIR` to the directory containing it.
3. Restart VoiceStudio, open **Model Catalogue (TTS tab → the engine's Weights)**, find
   **Breeze-TTS-2 Q8_0 for audio.cpp**, review its research/non-commercial
   license note, and click **Install**. Generation never starts this ~4.73 GiB
   download automatically.
4. Pick `audiocpp` in **Model Catalogue** (TTS tab → **Use**). The server starts
   lazily on first generate (`server.json` + `server.log` live under the app
   data `audiocpp/` directory).

To check that the stock release binary loads an installed model, run
`uv run --no-sync python scripts/smoke_audiocpp.py audiocpp` (or
`audiocpp-dots`). It uses only the runtime and model already installed, never
downloads anything, generates one sentence and prints where the WAV was written.

## dots.tts

`audiocpp-dots` runs dots.tts SOAR on the same runtime, so it works on Windows
as well as macOS and Linux — unlike the Python [dots.tts engine](dots-tts.md),
which has no Windows install path ([#2665](https://github.com/debpalash/VoiceStudio/issues/2665)).

1. Install the runtime as above.
2. In **Model Catalogue (TTS tab → audio.cpp · dots.tts → Weights)**, install
   **audio.cpp dots.tts SOAR (Q8_0)** (~2.96 GB, from the same pinned
   `audio-cpp/audio.cpp-gguf` revision as Breeze-TTS-2). It is a separate
   package: installing or uninstalling it never touches Breeze-TTS-2 or
   Sortformer, and the reverse.
3. Pick `audiocpp-dots` and clone a voice: a reference clip plus its
   transcript (the transcript is optional but improves the match). It
   reads the language from the text. There is no voice design mode, and it
   uses its own tuned guidance (1.2) rather than the shared guidance slider.

It runs its own server on port `17861` with `server.json` and `server.log`
under the app data `audiocpp-dots/` directory.

## Fish Audio Drama 3

1. Install audio.cpp **v0.9.7** to enable memory-based routing. Drama 3 requires
   v0.9.3 or newer. A managed v0.9.4 installation keeps its previous settings.
2. Open **Model Catalogue → Models** and review **audio.cpp Fish Audio Drama 3**.
   The label and download size show the selected GGUF. Only **Install** downloads
   weights. All options come from the same [pinned repository](https://huggingface.co/Jmica/Drama-3-GGUF/tree/060acc8e5d9e5d16baf647c775dfe1a1438f5f35).
3. Select `audiocpp-drama3`, review the Fish licence and use a voice reference
   with its transcript. Choose a cue from the insert menu or put it in the text,
   e.g. `[excited] We did it! [laughing] This is going to be so much fun!`.
   You can also type scoped tags like `<whisper>Did you hear that?</whisper>`.
   Results vary with the text and voice. Separate instructions, voice design,
   step count and guidance sliders do not control this engine.

| Dedicated VRAM | Suggested expert weights on a fresh install | Download | Automatic execution |
|---|---|---:|---|
| Under 8 GB, including 4 GB | Q2_K | 15.88 GiB | CPU fallback when available |
| 8 to under 12 GB | Q2_K | 15.88 GiB | GPU with CPU codec, 8 cache slots per layer |
| 12 to under 16 GB | Q2_K | 15.88 GiB | GPU, 12 slots |
| 16 to under 24 GB | Q3_K_S | 18.93 GiB | GPU, 32 slots |
| 24 to under 32 GB | Q4_K_S | 22.91 GiB | GPU, 64 slots |
| 32 GB and up | Q4_K_S with F32 routers and BF16 embeddings/head | 23.87 GiB | GPU, 128 slots |

These are starting points, not memory limits. The same 35B-A3B model uses
different weight precision and cache sizes. More precision does not guarantee
a better voice match. [Disk staging](https://github.com/0xShug0/audio.cpp/blob/v0.9.7/docs/models/fish_drama3.md)
loads expert weights on demand, so allow space for the full GGUF on a fast local
drive, ample system RAM and a slower first request. In a short Windows test,
the CPU fallback used about 15 GiB of resident system memory for the server
alone. Other applications, longer references and longer scripts can increase
memory pressure.

On Macs with Apple silicon, Auto uses Metal when available. The CPU and GPU
share memory, so the dedicated VRAM tiers and low-VRAM CPU switch do not
apply. The Intel Mac runtime uses the CPU. Both default to Q3_K_S.

VoiceStudio uses the selected audio.cpp device, including a unique match to
the OS inventory when CPU-only PyTorch cannot see Vulkan VRAM. Before runtime
installation, one unambiguous discrete GPU can inform the download. Unknown
capacity, shared memory and ambiguous devices keep the Q3_K_S default and
original runtime settings. If the OS and audio.cpp use different GPU names,
VoiceStudio can reuse a complete Q4 file recommended for a single discrete card.
It still waits for verified memory before enabling GPU staging.
An explicit device selection takes precedence over
automatic CPU fallback. If you force a GPU below 8 GB it may run out of memory.

To reuse a recommended Q4 package offline on audio.cpp v0.9.7, select **CPU**
explicitly and clear any audio.cpp backend or device overrides. With no model
or package override, VoiceStudio first checks for an installed Q3, then Q2,
then the two Q4 variants with an 8-bit backbone. Larger files can
require more system RAM.

Automatic fallback below 8 GB picks the weights before switching to CPU.
It checks Q2, then Q3. The managed v0.9.4 runtime checks Q3, then Q2.
Neither path automatically selects Q4. For the experimental 4-bit backbone
on CPU, keep `OMNIVOICE_AUDIOCPP_DRAMA3_PACKAGE` set to its filename.

To choose another precision, set `OMNIVOICE_AUDIOCPP_DRAMA3_PACKAGE` to the
exact pinned filename, restart and install that file in the catalogue.
The 12 GB suggestion is `drama-3-backbone-8bit-experts-Q2_K.gguf`.
Removing a package in the catalogue keeps other quantizations.
If a repair copied a model file on Windows,
uninstall also removes its original cached blob when no other snapshot needs it.
The managed server keeps its configuration under
`audiocpp-drama3/` in the app data directory.

### Experimental GPU option below 8 GB

The automatic profile uses CPU when available. To try the smaller GPU footprint
on a discrete Vulkan device, set both environment variables before starting
VoiceStudio, then install the selected model in the catalogue.

```text
OMNIVOICE_AUDIOCPP_BACKEND=vulkan
OMNIVOICE_AUDIOCPP_DRAMA3_PACKAGE=drama-3-backbone-4bit-experts-Q4_K_S.gguf
```

This 21.77 GiB package compresses the resident backbone. Below 8 GB the codec and
all 40 expert layers run on CPU. A short test with a 4 GB capacity override on
a 12 GB GPU peaked at 3.71 GiB for the server alone. A physical 4 GB card may
still run out of memory. The backend override also affects other audio.cpp
engines. Remove both variables and restart to restore automatic selection.

## Voice modes

Breeze-TTS-2 (`audiocpp`). All three go through the one speech endpoint — reference presence selects:

- **Clone:** `ref_audio` + `ref_text` (exact transcript, as upstream).
- **Direction:** `ref_audio` + `ref_text` + `instruct`
  (e.g. "Speak slowly with a restrained, serious tone").
- **Design:** `description` (or `instruct`) with no `ref_audio`
  (e.g. "A warm, thoughtful young woman…"). Upstream strengthens
  instruction-following with `guidance_scale` ≈ 4.

## Optional env knobs

| Variable | Default | Purpose |
|----------|---------|---------|
| `OMNIVOICE_AUDIOCPP_BIN` | — | Absolute path to `audiocpp_server`. |
| `OMNIVOICE_AUDIOCPP_DIR` | — | Directory containing `audiocpp_server`. |
| `OMNIVOICE_AUDIOCPP_MODEL` | Model Catalogue cache | GGUF file or directory override. |
| `OMNIVOICE_AUDIOCPP_PACKAGE` | `breeze-tts-2-q8_0.gguf` | Package filename (`…-bf16.gguf` for full precision). |
| `OMNIVOICE_AUDIOCPP_PORT` | `17860` | Loopback port. |
| `OMNIVOICE_AUDIOCPP_BACKEND` | Settings, then auto | Exact runtime: `cuda`, `hip`/`rocm`, `vulkan`, `metal`, or `cpu`. |
| `OMNIVOICE_AUDIOCPP_DEVICE` | best device | Backend-local non-negative device index; requires `OMNIVOICE_AUDIOCPP_BACKEND`. |
| `OMNIVOICE_AUDIOCPP_DOTS_MODEL` | Model Catalogue cache | dots.tts GGUF file or directory override. |
| `OMNIVOICE_AUDIOCPP_DOTS_PACKAGE` | `dots-tts-soar-q8_0.gguf` | dots.tts package filename (`dots-tts-soar-bf16.gguf` for full precision). |
| `OMNIVOICE_AUDIOCPP_DOTS_PORT` | `17861` | dots.tts loopback port. |
| `OMNIVOICE_AUDIOCPP_DRAMA3_MODEL` | Model Catalogue cache | Local GGUF file or directory. A file wins over the package setting. |
| `OMNIVOICE_AUDIOCPP_DRAMA3_PACKAGE` | Automatic | Exact Drama 3 filename. Only the five listed packages can be downloaded. |
| `OMNIVOICE_AUDIOCPP_DRAMA3_PORT` | `17862` | Drama 3 loopback port. |

`OMNIVOICE_AUDIOCPP_BIN`/`_DIR`/`_BACKEND`/`_DEVICE` apply to all three engines.
The unqualified model, package and port overrides apply to Breeze-TTS-2 only.

The audio.cpp overrides take precedence over the global Settings compute
choice. A global CUDA/ROCm choice can match an NVIDIA/AMD GPU exposed through
Vulkan. An unavailable explicit audio.cpp override is an error; an unavailable
global preference falls back to CPU and is shown as a routing fallback.

## Common errors

### `audiocpp_server not found ...`

The binary isn't installed. Follow **Install** — the message carries the
exact release URL and SHA for your platform.

### `audiocpp_server exited during startup ...`

The managed loopback port may be taken. Check `server.log` next to
`server.json` in the app data `audiocpp/` directory, or set a different
`OMNIVOICE_AUDIOCPP_PORT` and restart VoiceStudio.

### `Breeze-TTS-2 ... not installed`, `dots.tts ... not installed` or `package ... not completely installed`

Install the model from **Model Catalogue (TTS tab → the engine's Weights)**. If an interrupted install
left it incomplete, use **Reinstall** there. If the error persists after a
complete reinstall, file an issue with the package listing.

---

audio.cpp runs as a managed native server (no Python venv, no
`transformers` conflict). Only the downloaded GGUF counts toward
[sidecar disk usage](disk-usage.md).

The catalogue checks each package (Breeze-TTS-2 + Sortformer, dots.tts) inside the shared GGUF repository on its own: one package never makes another appear installed, and uninstalling one removes only its own files. Required weight files must also satisfy the normal weight-size floor; empty or truncated placeholders remain incomplete. Broader native model discovery and execution are still pending integration.
