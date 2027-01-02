# Performance guide

Where the time goes when VoiceStudio feels slow, what you can tune, and what you
should leave alone. Everything here applies to the current release; numbers
marked "measured" come from `scripts/bench_pipeline.py` on a 16 GB Apple
Silicon M2 — your hardware will differ, but the *ratios* hold.

## First: the classic causes of "it got slow"

Before touching any knob, check these — they account for most slowness reports:

1. **A voice profile with an empty Transcript field.** Cloning needs the
   reference clip's transcript. If the profile doesn't have one, the app runs a
   full Whisper transcription of the clip — and before v0.3.15 it did that on
   **every single generate** (the "TTS got much slower after updating, CPU
   pegged at 100%" regression, #1032). Since v0.3.15 the auto-transcription
   runs once and is saved onto the profile, but a profile that still has an
   empty transcript (e.g. imported or hand-edited data) keeps paying an ASR
   pass per generation. **Fix:** open the voice's editor and check the
   Transcript box — if it's empty, type or paste what the reference clip says
   (or just generate once on v0.3.15+ and confirm the box filled itself in).
2. **The first generation after a (re)start is always the slowest.** Model
   weights load lazily (~8 s), CUDA builds torch.compile kernels, Apple Silicon
   warms Metal kernels. Judge speed from the *second* generation onward.
3. **Memory pressure.** On a 16 GB unified-memory machine, a browser with 40
   tabs next to a dub means the OS pages the model in and out — or kills the
   backend outright ("Can't reach the local backend"). Check Settings →
   Models for what's resident, and Settings → Performance for free RAM. See
   [Flush caches / Unload resident model](#flush-caches--unload-resident-model)
   for freeing memory without a restart.
4. **You're generating on CPU without realizing it.** A driver update, a
   CUDA/torch mismatch, or simply running on hardware with no supported GPU
   path silently drops you to CPU — everything works, just several times
   slower. Three places tell you the truth:
   - **Settings → Performance → Device & compute** shows the live compute
     device (`cuda` / `mps` / `cpu`), a "GPU active" badge, and RAM/VRAM
     readouts.
   - **Settings → Diagnostics → Run self-check** (the `/system/diagnose` endpoint)
     warns explicitly: *"cpu (no GPU acceleration detected)"* with a hint
     about drivers.
   - **Model Catalogue** shows a routing badge per engine — "GPU active",
     "CPU fallback", "CPU", or "unknown" when a sidecar GPU runtime has not
     been verified — with the *reason* shown as small text under
     the badge (full text on hover).
   Note: **PyTorch GPU acceleration on Windows is NVIDIA/CUDA-only** — AMD and
   Intel GPUs run PyTorch engines on the CPU there (audio.cpp can still use a
   Radeon through Vulkan; see [Windows install notes](install/windows.md)).
   **Settings → Performance → GPU acceleration** (`GET /api/settings/gpu-report`)
   lists, per engine, whether it uses the GPU on this machine and why not
   otherwise — including "your Radeon was found but this PyTorch build is
   NVIDIA-only".
5. **You aborted a dub earlier (fixed in v0.3.23).** Dubbing moves the TTS
   model to CPU to free VRAM for the ASR model, then moves it back when the
   transcription finishes. Before v0.3.23 that move-back only ran on the fully
   successful path, so cancelling a dub, hitting a dub error, or closing the
   tab mid-transcription left the TTS model stranded on CPU — and **every**
   later generation ran there, 10-50x slower with the CPU pegged, until the
   ~15-minute idle unload happened to fire. Restarting the backend cleared it,
   which made it look random or time-of-day related (#1191). Since v0.3.23 the
   move-back runs on every exit path, *and* each generation verifies the model
   is on the expected device and moves it back itself — so no future code path
   can strand it again. If you are on an older build, restart the backend.

## What a generation actually spends time on

For a cloned voice, one generation is: encode the reference clip (~0.4 s,
measured; cached after the first use for the voices you reuse — a dub's
per-line clips are each used once, so there's nothing for a cache to save
there) → synthesize (the bulk; scales with output length) → post-process
(mastering, watermark; fractions of a second). Long texts are split into
chunks synthesized sequentially — time scales roughly linearly with text
length.

For a dub, the stages are: audio extraction + vocal separation (one-time,
minutes for long videos) → transcription (on the best accelerator available —
Apple Silicon uses MLX since v0.3.21, NVIDIA uses CUDA; CPU-only installs fall
back to the processor) → translation (parallel, 6 concurrent requests for LLM
providers) → per-segment synthesis (sequential, the bulk of the time) →
mixing and export (mostly stream-copied, fast).

## Knobs you can actually turn

All of these are environment variables read by the backend at start. Set them
in `~/.config/omnivoice/env` (created by the installer) or your shell profile.
None of them are required — the defaults are chosen for the common case.

| Variable | Default | What it does |
|---|---|---|
| `OMNIVOICE_DEVICE` | `auto` | Pin the compute device (`cuda` / `rocm` / `xpu` / `mps` / `cpu`) instead of auto-detect. Same control lives in **Settings → Performance & Device** (the env var wins over the UI pick). Honored only for devices the host actually has — a family that isn't detected is noted and ignored, never obeyed blindly. Applies at the next backend start. |
| `OMNIVOICE_XPU_DTYPE` | `bfloat16` | Precision OmniVoice loads in on Intel XPU: `bfloat16`, `float16` or `float32`. Unknown values are ignored. |
| `CUDA_VISIBLE_DEVICES` | all NVIDIA GPUs | On a multi-GPU NVIDIA host, expose only the selected physical adapter to VoiceStudio and its engine subprocesses. **Settings → Performance & Device → CUDA** lists adapters by index and name, persists their stable GPU UUID, and applies the choice after restart. An externally supplied environment variable wins over the saved UI choice. |
| `OMNIVOICE_FLASHINFER` | `0` | CUDA-only accelerated decoding for the default engine via [FlashInfer](https://github.com/flashinfer-ai/flashinfer) kernels (packed CFG attention, fused RMSNorm/RoPE/GEMM) — ~2x on upstream's benchmarks. `1` enables it; `graph` also captures CUDA graphs (best when you render one thing at a time). Requires installing the optional `flashinfer-python` package into the backend environment first (`uv pip install flashinfer-python flashinfer-jit-cache --extra-index-url https://flashinfer.ai/whl/cu128/`, matching your CUDA build). Replaces `torch.compile` for that session, pins inference to a single GPU thread (the FlashInfer attention plan is per-generation state), and keeps fused copies of the attention/MLP weights resident (~roughly half the LLM's weight size extra VRAM) — leave it off on tight-VRAM cards. If the package is missing or a FlashInfer/CUDA-graph kernel fails at runtime, the app logs the reason and falls back to the standard path; failures outside those kernels (e.g. a genuine out-of-memory) surface normally. |
| `OMNIVOICE_PROMPT_DISK_CACHE` | `1` | Persist encoded voice-clone references (`prompt_cache/` in the app data dir, ~10 KB per voice, 32 newest kept) so the first generation with a known voice after a restart skips the reference re-encode and any auto-transcription. Set `0` to keep the cache in memory only. |
| `OMNIVOICE_IDLE_TIMEOUT_S` | `900` | Seconds of idle before the TTS model unloads to free memory. Raise it (e.g. `3600`) if you generate in bursts and dislike the ~8 s reload; lower it on tight-memory machines. |
| `OMNIVOICE_OFFLOAD_AFTER_GENERATION` | off | `1` moves the built-in TTS model to system RAM once generation finishes, and back on the next generation. Same toggle as **Settings → Performance & Device → Memory management** (the env var wins over the UI). See [Offload to RAM after generation](#offload-to-ram-after-generation). |
| `OMNIVOICE_OFFLOAD_AFTER_GENERATION_GRACE_S` | `3` | How long the GPU must stay idle after a generation before that offload runs. |
| `OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S` | `300` | Same idea for sidecar engines (IndexTTS 2.5 etc.). |
| `OMNIVOICE_MPS_RESTART_FRACTION` | `0.33` | Apple Silicon: share of Metal's recommended memory the OmniVoice process may hold outside tensors before the next passage starts in a fresh one. `0` turns this off. |
| `MIOPEN_FIND_MODE` | `FAST` | MIOpen (ROCm) algorithm search. The default exhaustive search costs ~18 s every time it sees a new convolution shape — shape-varying vocoders like IndexTTS's BigVGAN paid it on nearly every chunk. `FAST` finds a near-optimal kernel in well under a second; the backend sets it at startup, only MIOpen reads it (ROCm on Linux or Windows; inert on CUDA/MPS/CPU), and an exported value always wins over the default. |
| `OMNIVOICE_LLM_CONCURRENCY` | `6` | Parallel LLM translation calls during a dub. Raise for a fast API endpoint, lower if your provider rate-limits. |
| `OMNIVOICE_GPU_WORKERS` | auto | Concurrent generations on the GPU. Auto-sized from free VRAM (1 worker per 5 GB, max 4); MPS and CPU always get 1. **Do not raise this on ≤10 GB cards or Apple Silicon** — two concurrent jobs over-committing VRAM is exactly the crash class (#567) the auto-sizing exists to prevent. |
| `OMNIVOICE_CPU_POOL` | `min(8, cores)` | Thread pool for CPU-side work (translation dispatch, audio I/O). |
| `OMNIVOICE_SINGLE_ENGINE_RESIDENT` | `1` | Keep only one TTS engine in memory at a time. Set `0` on 32 GB+ machines to keep several engines warm across switches. |
| `OMNIVOICE_UNIFIED_OFFLOAD_HEADROOM_GB` | `6` | On unified memory hosts that are not integrated Intel Arc (Apple Silicon/CPU-only): if free RAM is below this when a dub needs the transcription model, the TTS model is fully released first (it reloads on the next generation). Raise to be more aggressive about freeing, lower on 32 GB+ machines to avoid the reload. The headroom still governs integrated Intel Arc XPU dub offloads too; only a forced clone-reference release (profile save auto-transcription) bypasses it. Integrated Arc is detected via PyTorch's `is_integrated_gpu` XPU property (documented from PyTorch 2.13); older builds keep the dedicated path. |
| `OMNIVOICE_FREE_VRAM_BEFORE_GENERATE` | `auto` | Free idle GPU memory (the dictation model, cached voice prompts, allocator caches) just before a generation. `auto` does it when free RAM is below `OMNIVOICE_UNIFIED_OFFLOAD_HEADROOM_GB`, or when a CUDA/ROCm GPU has less free VRAM than `OMNIVOICE_LOW_MEMORY_HEADROOM_GB` (2 GB, the same figure that logs "Low GPU memory"). On a small card a nearly full VRAM otherwise spills into shared system memory and renders several times slower. `always` frees before every generation; `never` turns it off. |
| `OMNIVOICE_INDEXTTS_FP16` | `1` | IndexTTS half-precision. Leave on. On ROCm the bfloat16 claim is verified with a tiny test matmul in a child process first: GPUs whose rocBLAS crashes on bf16 load fp32 automatically instead of segfaulting the sidecar. Set `0` to force fp32 outright. |
| `OMNIVOICE_ASR_VRAM_PREFLIGHT` | `1` | Downgrade transcription precision instead of crashing when VRAM is short (CUDA). Leave on. |
| `USE_HUB_KERNELS` | `0` | Set to `1` to let the OmniVoice TTS model use CUDA/ROCm kernels from the Hugging Face Hub in place of some layers. This only applies where the optional `kernels` package is installed, such as the CUDA Docker image. **The kernels are unpinned code from the Hub** (`kernels-community` repositories, followed by version branch, not by commit): they are downloaded and run inside the backend, so turn this on only if you trust that publisher. One RTX 3060 Laptop report measured OmniVoice about 1.4x faster with Transformers' kernels on (#4849); with this narrower binding, one CUDA report on 0.6.2 measured about 30% less synthesis time per second of audio, with no errors and no clear change in word errors or voice likeness (16 clips, offload after generation on). Kernels are bound only while the model is on the GPU and removed before it moves to the CPU (offload after generation, low VRAM, #4686); other models in the backend keep the plain layers. If a kernel cannot be fetched or bound, including offline with an empty cache, the plain layers are used and the backend log says why. Engines that run in their own process are not covered by this. |
| `OMNIVOICE_GENERATE_TIMEOUT_S` | `300` | Abandon a generation after this many seconds **of actual compute** on an accelerated (GPU-family) host — the clock starts when a worker picks the job up, never while it waits in line. It's a floor, not a ceiling: the budget grows with the text (+1 s per 40 characters past the first 1200), so long inputs rarely need this raised. A **CUDA or ROCm** GPU with less dedicated VRAM than the engine declares it needs is the exception — it pages to system RAM and renders slower than the same machine's CPU, so it gets the CPU budget below instead, length scaling included. An Apple Silicon (MPS) Mac whose memory share (half its RAM) is below that floor — an 8 GB Mac on OmniVoice — gets the same CPU budget, without the low-VRAM warning, because the engine runs there but several times slower than real time. Setting **this** var explicitly turns that off — an explicit value here is the base on every device, under-provisioned or not, so lowering it to fail fast still works. Also settable from **Settings → Performance & Device → Compute-time budget** (persists to `prefs.json`; takes effect on the next backend restart, same as `OMNIVOICE_DEVICE` above). |
| `OMNIVOICE_CPU_GENERATE_TIMEOUT_S` | `600` | Same budget, for hosts that render on the CPU — correct CPU synthesis legitimately takes longer than the accelerated floor, so it gets its own, higher one. It is also the floor a CUDA/ROCm GPU below the engine's declared VRAM floor gets, since that is the performance class it actually falls into. An explicit value here always governs CPU-family generation, independent of `OMNIVOICE_GENERATE_TIMEOUT_S` above — that var only doubles as a CPU floor when *this* one is left unset (a legacy shortcut: setting only `OMNIVOICE_GENERATE_TIMEOUT_S` lowers the watchdog everywhere with one var). Also settable from **Settings → Performance & Device**, which flags a row an external env var is already shadowing instead of claiming a save will apply. |
| `OMNIVOICE_ENGINE_IMPORT_PROBE_TIMEOUT_S` | `60` | How long to wait while checking that a sidecar engine's virtualenv can import the engine. Only affects how quickly a *broken* venv is ruled out — a probe that runs out of time is treated as "unproven", and the venv is used anyway, so a slow machine is never told its engine is missing. Per-engine override: `OMNIVOICE_INDEXTTS_IMPORT_PROBE_TIMEOUT_S` (and the same shape for `CONFUCIUS4`, `DOTS_TTS`, `MOSS_TTS_V15`). |
| `OMNIVOICE_GPU_QUEUE_TIMEOUT_S` | `1800` | How long a job may sit in the GPU queue before it's reported as a saturated pool (a retryable condition — nothing ran). Waiting is normal on 1-worker machines; lower this only if you'd rather fail fast than queue. |
| `OMNIVOICE_PROGRESS_EXTENSION_CAP_S` | `1800` | Extra time a job that keeps reporting progress (a model download heartbeat, a finished chunk) may run past its budget — the larger of this and three times the job's own budget. A job that goes silent still stops at its budget. Replaces the old name `OMNIVOICE_MODEL_LOAD_TIMEOUT_S`, which is still accepted but deprecated; it is unrelated to the cold-load ceiling `OMNIVOICE_MODEL_LOAD_TIMEOUT`. The app waits out the backend's longest default budget before it gives up on a request itself. |

`torch.compile` is controlled by capability probes, not an operating-system allowlist. It is attempted only for CUDA when Triton can be imported and the GPU architecture is supported; CPU, MPS, and ordinary Windows installations without a Triton wheel use eager execution. **Settings → Performance → Disable torch.compile** is available on every host for partial Triton installs or GPUs whose compiled kernels fail. The environment alternatives `TORCH_COMPILE_DISABLE=1`, `TORCHDYNAMO_DISABLE=1`, and `TORCHINDUCTOR_DISABLE=1` apply to both the in-process model and subprocess engines. See the [Windows troubleshooting guide](install/windows.md#torch-compile-oom).

On Ampere (sm_80) and newer CUDA devices, the compile mode is `reduce-overhead`, which uses CUDA graphs. Turing and Volta devices such as the Tesla T4 use `default`: Inductor kernels remain compiled, but graph capture is omitted because it could terminate the backend ([#2135](https://github.com/debpalash/VoiceStudio/issues/2135)). `OMNIVOICE_FORCE_CUDAGRAPH=1` restores the graph mode for controlled benchmarking.

## Warnings before a slow generation

The 300 s budget used to be discovered the hard way: you pressed Generate,
waited out the whole budget, and were then told the job was too heavy. Two
checks now run **before** the request leaves the app, at the one call every
synthesis path shares (Generate, voice previews, the compare modal, the stories
editor, profile previews, and streaming).

| Situation | What you see |
| --- | --- |
| The engine declares a VRAM floor above what this GPU has, or routing fell back to CPU | The routing caveat, naming your card, the engine's floor, and the ways around it. A CUDA/ROCm card below the floor is also *budgeted* as the CPU-class hardware it performs like — it gets the CPU budget, length scaling included, unless `OMNIVOICE_GENERATE_TIMEOUT_S` is explicitly set |
| The host synthesizes on the CPU **and** the text is over 1200 characters | A heads-up that this generation may exceed the time budget |
| The host synthesizes on Apple Silicon (MPS) **and** the text is over 1200 characters | The same heads-up — a Mac with enough memory gets the accelerated-host budget (`OMNIVOICE_GENERATE_TIMEOUT_S`), which a long render can still legitimately exceed; a Mac below the engine's floor (8 GB on OmniVoice) gets the CPU budget |

**Why 1200 characters:** this advisory threshold matches the free allowance in
the legacy accelerated/explicit-budget rule: the first 1200 characters get the
flat base, then the budget grows by 1 s per 40 characters. Default CPU budgeting
uses a separate rule: its 4 s per character exceeds the 600 s floor above 150
characters, so a 400-character passage receives 1600 s even though no length
warning appears. The warning threshold itself is unchanged.

**Which base applies:**

| Host | Base budget |
| --- | --- |
| Renders on the CPU | `OMNIVOICE_CPU_GENERATE_TIMEOUT_S` (see below: with the default value it also scales with the input at CPU speed) |
| CUDA/ROCm GPU below the engine's declared VRAM floor, or an Apple Silicon Mac whose half-RAM share is below it, when `OMNIVOICE_GENERATE_TIMEOUT_S` is not explicitly set | `OMNIVOICE_CPU_GENERATE_TIMEOUT_S` (whichever of the two is larger), scaled like a CPU host while the CPU budget is at its default |
| Any other accelerated host, MPS included | `OMNIVOICE_GENERATE_TIMEOUT_S` |

**CPU hosts scale much faster than the +1 s per 40 characters.** A CPU render is
often 10-50x slower than on a GPU, so while `OMNIVOICE_CPU_GENERATE_TIMEOUT_S` is
left at its default the budget grows at 4 s per input character (a 400-character
passage gets about 27 minutes), capped at 2 hours of base compute allowance.
Queueing, model loading and the existing progress-extension allowance are
separate. Each streamed chunk is budgeted from its own text; a silent, wedged job
exhausts its compute allowance. Setting the CPU budget explicitly turns this
scaling off and uses your value as the floor (plus the standard +1 s per 40
characters) — an explicit setting is always authoritative.

The desktop backstop accounts for the reported automatic CPU ceiling on local
CPU-routed jobs, and on accelerators budgeted as CPU-class, with the default budget. MCP tools conservatively allow that
ceiling whenever the CPU budget is not explicitly set. Both waits also include
model-load, queue, sidecar and progress-extension allowances. The ceiling avoids
guessing the compute budget from typed text that number normalization or
pronunciation rules can expand before synthesis.

MCP generation also allows a separate reference-transcription job before
synthesis for clone profiles without a cached transcript. That job uses the
generation base budget, its own queue and progress extension; it does not use
the standalone transcription timeout. MCP includes this allowance conservatively
because it cannot inspect the backend's cached reference transcript.

Both rows above can be overridden, and the two vars are independent:

- An explicit `OMNIVOICE_CPU_GENERATE_TIMEOUT_S` always governs CPU-family
  generation, even when the accelerated var is also set.
- An explicit `OMNIVOICE_GENERATE_TIMEOUT_S` is used verbatim on every
  accelerated host — **including** an under-provisioned one, which then keeps
  the value you chose rather than being floored. That is deliberate: it is what
  lets you lower the watchdog to fail fast everywhere with one setting.

Both warnings are **advisory** — nothing is blocked. A driver can page to system
RAM, and a short input fits where a long one does not, so the engine still runs
if you want it to. Each fires **once per engine per session**, keyed on the
reason, so a genuinely different problem still gets through but the same
sentence is not repeated on every synthesis. Switching engines re-arms it.

If you are already on a CPU-tuned engine (OmniVoice GGUF, Supertonic-3) the
warning drops the "try a CPU-tuned engine" suggestion — it would be advice to
switch to what you are already using.

## Flush caches / Unload resident model

This is the feature the VRAM-starved timeout error ("TTS generate ran for more
than 300s … Flush caches / Unload the resident model") points at. It frees
RAM/VRAM **without restarting the app**, and it never loses data — an
unloaded model simply reloads lazily (~8 s) on the next generation.

One thing Flush **can't** free: the job that just timed out. An abandoned
generation cannot be killed from Python — its thread runs to completion and
holds its VRAM until it does, so a Flush (or a retry) issued seconds after a
timeout is competing with a job that is still on the device. Wait for it to
drain, or restart the backend, and then Flush.

The default OmniVoice engine is quicker to let go: a cancelled or timed-out
render stops after the decoding step it is on. Only a step that is itself stuck
keeps the device.

A `/generate` request is cancelled when its client disconnects, streamed or not.
An unfinished take is not saved to history, so keep the connection open until
the audio arrives. The paired phone apps are the exception: a phone drops its
connection when it locks, so its take is finished and saved to history.

Audiobook and Stories chapters are the exception: an abandoned chapter does
not start another chunk. It stops using the GPU once the chunk it is rendering
returns. A chunk that is itself stalled still holds the device until it returns.
Each line (span) is cached once all of its chunks are done, so a retry or resume
reuses every finished line. It re-renders only the line that was interrupted.

A render that keeps finishing chunks (a long Generate text or an audiobook
chapter) is not abandoned when it reaches its budget. It gets extra time while
chunks keep landing, up to three times its own budget or 30 minutes, whichever
is longer (#2287). With the default OmniVoice engine, each decoding step inside
a chunk counts as well, so one long chunk on a slow computer keeps its extra
time. A render that reports no progress for 5 minutes is still abandoned once
its budget is used up. Finishing a chapter counts too: joining, watermarking
and writing it report progress, so a long chapter is not dropped after its last
chunk (#4903).

Subprocess-engine unload skips a sidecar while an operation holds its lock, including engine-switch unloads. An idle sidecar is released immediately and respawns on its next request. Explicit shutdown remains the termination path for application exit and failed operations.

**Where it lives:**

- **Top toolbar → Flush** (the button next to the model-status badge). The
  dropdown lists every model currently in memory — the TTS model, its
  co-loaded ASR, the diarization pipeline, and any resident engines or
  sidecars — with its device and VRAM use, and a per-model **Unload** button
  where unloading is possible (WhisperX is released together with the TTS
  model, so it has no button of its own). An engine left resident after you
  switched away from it is marked *"not active — safe to unload"*. Below the
  list are the two bulk actions:
  - **Flush caches** — runs a multi-pass garbage collection and releases the
    accelerator's cached memory (CUDA/MPS/XPU/NPU `empty_cache`, and MLX's
    buffer cache on Apple Silicon). Models stay
    loaded, so there's no reload cost; this recovers cache/fragmentation
    memory only.
  - **Unload all + flush** — the above **plus** fully unloads the resident
    TTS model. Frees the most memory; the next generation pays the ~8 s
    reload.
- the engine's **Weights** list in **Model Catalogue** — rows whose weights are resident right now show an
  "In memory" badge with the same per-model **Unload** button.

**From a script** (the local API on port 3900), the same operations:

```bash
curl -X POST "http://127.0.0.1:3900/system/flush-memory"                    # flush caches
curl -X POST "http://127.0.0.1:3900/system/flush-memory?unload_model=true"  # + unload TTS model
curl "http://127.0.0.1:3900/model/loaded"                                   # what's resident
# unload one model — ids: tts | diarization | sidecar:<id> | sidecars
curl -X POST "http://127.0.0.1:3900/model/unload/tts"
```

**When to use it:**

- **After a VRAM-starved 503 timeout** — a resident model and your generate
  were contending for GPU memory. Unload all + flush, then retry.
- **Before a dub on a tight-memory machine** — transcription needs room the
  resident TTS model is holding (on Apple Silicon the app does this
  automatically, see `OMNIVOICE_UNIFIED_OFFLOAD_HEADROOM_GB` above).
- **After switching engines** — with `OMNIVOICE_SINGLE_ENGINE_RESIDENT=0`,
  or for sidecar engines, the previous engine can stay in memory; the
  dropdown shows it and marks it safe to unload.
- **Mid batch-run on a small GPU** — an occasional
  `POST /system/flush-memory` between jobs keeps cache growth from
  starving later generations.

**When it won't help:** many generate errors are *not* memory problems, and
their messages say so explicitly ("the Flush button won't help here") —
missing env vars, network failures during a model download, a broken native
component. Believe the message; Flush only fixes memory contention. Also
note the app already frees memory on its own when idle
(`OMNIVOICE_IDLE_TIMEOUT_S`) — Flush is for when you need the memory *now*,
between jobs.

## Offload to RAM after generation

For machines that share the GPU with something else that needs a lot of VRAM,
such as a local LLM, a game or an image model. **Settings → Performance &
Device → Memory management → Move the voice model to system RAM after
generation** (off by default; `OMNIVOICE_OFFLOAD_AFTER_GENERATION=1` does the
same and wins over the toggle).

- When a generation finishes and the GPU has been idle for
  `OMNIVOICE_OFFLOAD_AFTER_GENERATION_GRACE_S` (3 s), the built-in OmniVoice
  model moves from the GPU to system RAM. The next generation moves it back
  first. That takes a few seconds, much less than the ~8 s reload after
  **Unload**.
- Nothing moves while another generation is running or queued, or while a
  dub, batch or audiobook job is active; during such a job the check repeats
  every 10 s, so the model still moves once the job finishes. A run of
  back-to-back generations pays for one move at the end, not one per
  generation.
- With `OMNIVOICE_FLASHINFER` on, its fused weights and captured CUDA graphs
  are released with the move and rebuilt when the model is back on the GPU.
  The dub's transcription offload does the same.
- NVIDIA (CUDA), AMD (ROCm), Intel XPU and Apple Silicon (MPS) are supported.
  On Apple Silicon memory is unified: the move frees the GPU's working set for
  other GPU apps, not total RAM. On CPU the model already lives in RAM, so the
  setting does nothing.
- If another app has taken the VRAM when the next generation starts, the move
  back fails. That generation then runs on the CPU (slower, not an error), and
  the next one tries again.
- Engines that run in their own process (sidecars such as IndexTTS) are not
  moved. They release their memory on their own idle timeout
  (`OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S`).

If the timeout error keeps recurring even right after an unload, see
[troubleshooting §14](install/troubleshooting.md#14-cant-reach-the-local-backend-during-generation--transcription--dubbing)
— the same starvation class has more remedies there (smaller ASR model,
CPU ASR, the crash-isolated ASR engine).

## Platform notes

- **Apple Silicon**: everything runs on the GPU via MPS/MLX. One generation at
  a time by design — unified memory means TTS and ASR compete for the same
  RAM, and the app actively unloads one to make room for the other on 16 GB
  machines. More RAM directly improves dub throughput (fewer unload/reload
  cycles).
- **NVIDIA**: fp16 + torch.compile on by default. ≥16 GB VRAM parallelizes up
  to 3-4 concurrent generations (API/batch workloads); ≤10 GB deliberately
  serializes.
- **CPU-only**: expect ~2x slower than MPS, more against CUDA. Prefer the
  smaller/faster engines (see Model Catalogue) and short reference clips.

## Measuring instead of guessing

`scripts/bench_pipeline.py` (repo checkouts) profiles each stage one at a
time, memory-safely — it refuses to start a stage without enough free RAM,
and unloads models between stages:

```bash
# stop the app first — a running backend holds a model and skews numbers
uv run python scripts/bench_pipeline.py            # everything
uv run python scripts/bench_pipeline.py tts clone  # just these stages
```

If you report a performance issue, pasting its table (plus your platform and
RAM/VRAM) turns a guessing game into a bisect.

Measured results per engine/device — and how to contribute yours — live in
[benchmarks.md](benchmarks.md).

App startup, idle memory, idle CPU and renderer bundle size have their own
offline harness, `scripts/bench/bench.py`; how to run it and the recorded
baselines are in [performance-baselines.md](performance-baselines.md).

## Performance budgets

CI guards the hot paths above against regressions — not with wall-clock
budgets (CI hardware varies too much for a stable "≤5 % slower" threshold),
but with **operation-count budgets** in
`tests/test_perf_operation_budgets.py`, which fail on *any* regression:

- **Streaming TTS (`/ws/tts`)**: exactly one engine `generate` per sentence
  chunk, and exactly one text-normalization pass per request (never one per
  sentence).
- **Dub re-mix**: a fit-only re-mix (`regen_only=[]`) of cached segments
  makes **zero** TTS calls. The zero-decode / zero-rewrite budget activates
  with the natural-rate cached fast path (each cache is then decoded exactly
  once, by the final assembly).
- **Dubbing synthesis (native batches)**: N renderable segments at batch width W
  cost exactly ⌈N/W⌉ `generate_batch` calls and zero per-segment `generate`
  calls when native batching is enabled, in both interactive and queued jobs.
- **NLLB dubbing translation**: rows sharing a target language render in
  bounded batches instead of one model forward per subtitle. Mixed targets
  retain their request order, and a failed batch retries per row.

The renderer bundle has a size budget too: CI's Linux desktop UI job runs
`node scripts/bench/bundle.mjs --check` on the app it already builds and flags
(without failing the job) startup or total gzip size more than 10 % over
`scripts/bench/bundle-baseline.json`.

Updating a budget is a deliberate act: if a change legitimately adds an
operation to a guarded path, change the expected count in the same PR with a
comment justifying the new floor. Never loosen a budget just to make CI pass
— that is the regression the budget exists to catch.

## Batch and streaming behavior

Interactive and Batch Dubbing render several segments in one native forward pass when the
selected engine supports it. The width is derived from the host rather than
fixed, because a wider forward pass needs proportionally more device memory:
CPU hosts and cards with less than ~2 GB of headroom above the engine's
single-job requirement stay at one segment, and the width steps up to 2, 4,
and 8 as headroom allows. `OMNIVOICE_DUB_BATCH_WIDTH` overrides it (1 disables
batching, 16 is the ceiling). Engines without native batching inherit a
compatibility fallback that preserves the one-segment behavior.

NLLB similarly groups subtitles by target language and translates four rows
per forward pass on CPU/MPS or eight on CUDA by default. Set
`OMNIVOICE_NLLB_BATCH_SIZE=1` to disable it or choose up to 32 explicitly.
On CUDA, NLLB loads in half precision (less VRAM, faster); it reloads or retries
in float32 automatically if that fails, and `OMNIVOICE_NLLB_FP16=0` keeps
float32. MPS and CPU always use float32.

Faster-Whisper uses up to 8 decode threads on CPU. On CUDA you can opt in to its
batched pipeline with `OMNIVOICE_ASR_BATCHED=1` (`OMNIVOICE_ASR_BATCH_SIZE`,
default 12, max 32). It is off by default because the batched decoder has no
temperature-fallback retries, so sequential decoding transcribes more
accurately; any batched error falls back to sequential decoding.

Streaming clients also receive measured latency in the `/ws/tts` terminal
 `done` frame: `ttfa_ms` is request-to-first-audio, `gen_time_s` is the
end-to-end wall clock including delivery, and `rtf` is *synthesis* time
divided by generated-audio duration — measured around the render calls only,
so a slow client cannot inflate it. The backend log records the same values, so a slow first chunk is
 distinguishable from a fast first chunk followed by a long render.

Streamed speech starts with short pieces: up to about 200 characters, then up to
about 400, then the normal size, each ending at a sentence end. Text without a
sentence end in reach, a request with a smaller `max_chunk_chars` or an explicit
`duration`, and a designed voice with no reference clip are split as usual. A
long streamed take therefore differs slightly from a non-streamed one made with
the same seed.

## Things that look like knobs but aren't

- **Deleting and re-adding a voice** doesn't speed anything up; the reference
  encode is cached per file for voices you reuse. (A dub's per-line reference
  clips are the deliberate exception — each is a distinct clip used once, so
  there's nothing for a cache to save.)
- **Killing the backend between generations** makes everything slower — you
  pay the model load every time. The idle timeout already frees memory when
  it's genuinely idle.
- **Reloading speech-to-text per request** isn't needed either: accurate
  dictation, voice-clone reference transcripts, `/v1/audio/transcriptions` and
  voice conversion share one loaded model between requests. It is released
  after the idle timeout, before a TTS model loads or generates, or from the
  loaded-models **Unload** control (listed as *transcription*). Releasing it
  also frees MLX Whisper's weights and the wav2vec2 word aligner, which
  otherwise stay resident outside the model. While dictation also uses MLX
  Whisper, the shared MLX weights stay loaded until dictation is released. The aligner is listed as *Word
  aligner* and has its own **Unload**.
- **`OMNIVOICE_PRELOAD_TTS_ASR`** exists for a legacy in-process Whisper
  fallback; enabling it costs memory on every start and speeds up nothing on
  a default install.

## Long books

The Audiobook and Stories tracker shows the realtime factor as the render
runs. Below 1× the book renders slower than it plays: a 3 h 40 min book at
0.5× needs about 7 h 20 min. The time left follows the measured rate, so it
settles after the first few chunks. To go faster, pick **Fast** or **Balanced**
under Speed / quality (fewer OmniVoice sampling steps), or preview one chapter
first to compare engines. A tracker that reports a stall has finished no chunk
for several typical chunk times; check Logs → Backend, then Stop and create
again — finished chapters, lines and parts of a long passage are cached and are not re-rendered.

Every chapter reuses the warm engine. Earlier builds created a fresh engine for
each chapter, which for a sidecar engine (OmniVoice on Apple Silicon included)
meant a new process and a full model load per chapter, with the previous
process left resident until the app quit (#3417).

## Local render diagnostics

For a slow Studio, Stories or Audiobook render, save a diagnostic bundle from
**Settings → About → Save diagnostic bundle** before restarting the backend.
`render_traces.json` contains the last 32 completed or interrupted render
requests in this backend process. The same compact records appear in the backend
log. Nothing is uploaded automatically; you choose whether to share the bundle.

Each record has a random correlation ID, render surface, total elapsed seconds,
transport outcome, and per-stage elapsed seconds, call counts and failure counts:
`synthesis`, `join`, `effects`, `save`, `watermark`, `cache`, and `mux` where used.
Scripts, voice names, file paths, audio and exception messages are never recorded.
The recorder is in-memory, bounded, and behaves the same on every supported OS.

Timings cover the full HTTP response, including streamed work and GPU-pool jobs.
They are inclusive wall-clock durations: overlapping/nested stages must not be
added together. Model loading, queueing, network waits and other uninstrumented
work remain in the total. `complete` means the HTTP stream completed; a stream can
still contain a handled generation error, so check stage failures and the error
log too. Disconnects preserve partial timings. A backend crash loses unfinished in-memory
traces, so attach the crash log as well.

`tests/test_render_trace.py` protects 100- and 400-chunk Studio/long-form renders
with hardware-independent budgets: one synthesis per chunk, one assembly,
one final Studio effects pass, and linear copied sample volume. No model download
or wall-clock speed threshold is involved. These complement the streaming/dub
budgets in `tests/test_perf_operation_budgets.py`.
