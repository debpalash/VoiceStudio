# Electron compute and performance settings

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

Settings > Performance exposes the existing device override, a physical CUDA adapter selector on multi-GPU NVIDIA hosts, the torch.compile workaround, generation time budgets, and hardware readouts. The CUDA selector persists a stable GPU UUID through `CUDA_VISIBLE_DEVICES`; restart the app to apply it to the backend and every engine subprocess.

CUDA selection uses the validated `/api/settings/cuda-device` endpoint; the generic environment setter cannot change it or alter the running process's GPU visibility.
Adapter discovery checks PATH, the Windows NVSMI installation directory, and the WSL NVIDIA CLI location so non-DCH Windows drivers do not require a manual PATH edit.
An externally set, empty `CUDA_VISIBLE_DEVICES` is shown as Disabled, not Auto: it hides all CUDA adapters and keeps the selector pinned.
After a failed save, Retry reloads both compute settings and clears the observed error only when both requests succeed; it does not silently retry the write or dismiss failures from a newer save.

Settings > Performance > GPU acceleration reads `GET /api/settings/gpu-report`: the GPUs the OS reports (independent of PyTorch), the installed PyTorch build, a host state with the options that really exist on that OS, and a per-engine verdict (uses the GPU, CPU and why, CPU by design). Engines that are not installed get no verdict. The backend sends codes; the renderer owns the text.

Device choices come from the backend's detected families plus Auto. The chosen preference and currently active family are displayed separately. Environment-pinned choices are disabled, an ignored unavailable override is explained, and a changed preference shows its actual restart requirement. Failed saves keep the last confirmed state. Nothing automatically restarts the backend or changes the active model.

Settings > Performance > Memory management also has the opt-in **Move the voice model to system RAM after generation** toggle (#2618, off by default), backed by `GET`/`PUT /api/settings/perf/offload-after-generation`. It applies from the next generation without a restart. The toggle is locked and explained when `OMNIVOICE_OFFLOAD_AFTER_GENERATION` pins it, and its description says when there's no GPU to free. Behaviour is described in [the performance guide](performance.md#offload-to-ram-after-generation).

The torch.compile workaround is selectable on every platform since [#2135](https://github.com/debpalash/VoiceStudio/issues/2135), because compiled-kernel failures are not confined to Windows. Generation budgets retain separate GPU and CPU limits, accept positive values through 21,600 seconds, and preserve edits while data refetches. When an external environment value overrides a budget, the UI identifies the override instead of suggesting a saved value will apply after restart. RAM and VRAM readouts poll only while this view is mounted.

During synthesis, the fixed-width primary action polls the existing model-status contract and names the active runtime phase: starting the AI runtime, loading weights, warming speech recognition, optimizing the model, generating, or receiving audio. Model-load percentage and elapsed time share the reserved status line, and the progress track switches from model loading to streamed audio delivery without moving the controls.

The backend publishes explicit model lifecycle transitions to the renderer event stream. Engine Ready refreshes immediately from those events and keeps one-second polling only while work is active; idle model, worker, batch, performance-profile and diarisation checks back off to bounded 15–30 second recovery intervals.

Idle CPU: a hidden or minimised window skips interval polling and on-screen clocks. Query polling is pinned to `refetchIntervalInBackground: false` in the shared query client, and elapsed-time clocks and the cloud-sync pull use `useVisibleInterval` / `startVisibleInterval` (`lib/visible-interval.ts`), which clear their timers while hidden and refresh once on show. Deliberately unchanged, so they still run while hidden: job progress while a job runs, recording and streaming timers, the update-check schedule, folder watching, and the idle-shutdown timer.

`electron/tests/performance-settings-smoke.mjs` checks saved/active separation, failed saves, environment pinning, unavailable devices, the platform guard, budget validation and external overrides with mocked contracts. Live read-only checks verified the compute, compile and hardware response schemas. Tests did not change the user's device, optimization or timeout preferences. Native hardware behavior on macOS/Linux still requires platform verification.

## Speed and quality presets

The sidebar groups speed/quality with its engine list. A thin slider selects Fast, Balanced, Quality or Max, with the selected tier labelled above it and a separate Auto toggle. Auto displays the tier resolved for this hardware. Models use compact two-line rows with plain-language tool names and short model names. Normal states show only a status dot (blue: available and loads on use; green: loaded), with the status named for screen readers and on hover; states that need attention, such as Check setup, loading or offline, are written out. Check setup opens model settings to inspect availability. In Details, an expanded tool shows a compact Engine / Model / Runs on card with a copy button for the full model ID, any setup problem as a highlighted note, and a Change engine button. Offline overrides cached readiness. Loading and saving use explicit text and a spinner that respects reduced motion.

One view icon beside the device status opens the remembered Simple, Models and Details choices, each with its own icon. Simple keeps just the speed/quality control visible; hover over or click its label to open selected models and hardware details in a popover. Changing a preset also opens this popover for feedback while preserving Simple mode. Models shows all six selected engines; Details lets users expand one engine at a time for complete identifiers, observed execution devices, reported problems and a Change engine link. View changes only affect presentation. Engine lists and the popover scroll so controls remain reachable on short windows.

After a successful preset change, backend-confirmed model selections remain visible while dependent status queries refresh, then return to observed runtime status. Stale readiness, device and error information are hidden during this transition. All affected status sources, including diarisation, are refreshed. The slider retains keyboard and right-to-left support, with explanatory text linked for screen readers. Preset changes never download models.

Auto chooses a tier from local CPU threads, RAM and GPU memory, then uses the same shared model budget as manual presets. Models and Details retain a hardware-status row beneath the slider; Simple puts that information in its popover. Hardware details include Max availability and each tool's reason for a smaller or unchanged model. A global choice resets family overrides; a family choice overrides the global preference. Changes are blocked while foreground or batch work is active. Choosing a preset never downloads weights or activates cloud providers. A ready network translator remains authoritative when explicitly selected; if that provider becomes unavailable, profile reconciliation recovers to an installed local translator.

Global plans reserve system headroom, retain pinned/custom choices, then allocate to TTS, transcription, translation, dictation and speaker identification in that order. Native OmniVoice is preferred at Max when its checkpoint and runtime are installed and the estimate fits; otherwise the plan keeps an installed compatible choice. A cloning engine is never replaced with Kitten's preset-only voices. Supporting tools use smaller installed models when necessary. A ready NLLB selection is retained because the device-wide preset cannot verify a replacement Argos language pair. Transcribe recommends Parakeet v3. Its searchable model picker shows language coverage and download size. Choose Download to install a model, or Add model file… to import a compatible speech GGUF from disk. A failed download leaves the active model unchanged. Imported models are never selected by speed presets. Automatic transcription and dictation choices skip an installed model whose licence still needs acceptance in Model Catalogue while another installed model needs none or is already accepted; with no such model, the gated one stays so its prompt names what to accept. Presets do not change OmniVoice's runtime precision (currently FP16); Max is not a promise of FP32 inference.

The estimates describe working memory, not download size. CPU and dedicated-GPU budgets are separate; Apple unified memory is counted only once. Auto uses stable total-capacity budgets with system reserves so loading the app's own models does not cause repeated switching. It is reconsidered when selected, at startup and after installation, not continuously during a job. Runtime memory-pressure checks still apply when loading; fit estimates cannot guarantee peak use or account precisely for other applications. Missing hardware readings preserve model selections and show an unavailable check. No model is preloaded by moving the slider.

The hardware explanation shows live local CPU/GPU utilization and RAM/VRAM used versus capacity in a compact grid, followed by each tool's memory fit. Expand Details for hardware specifications and how models share memory. It shares the device-status telemetry query and refreshes every two seconds while open, stopping on close. Unsupported readings and failed or offline samples show Unavailable instead of a false zero or stale live value. When device-wide GPU telemetry is unavailable, reported process allocation is labeled App VRAM. The panel scrolls on short windows. Planning estimates remain separate from these live measurements.

Connected controls include OmniVoice sampling (8/16/32/64 steps), Faster-Whisper decoding search (1/3/5/8), Sherpa transducer dictation search (greedy through 8-path modified beam search), local NLLB beam search (1/3/5/8), and installed diarisation runtimes. Clone, Dubbing, Batch, Voice Conversion, Stories and Audiobook resolve untouched TTS controls through this shared contract; an explicit Production override still wins. Global plans cache the effective decoder tiers after applying their model choices. Dictation rebuilds its warm recognizer when the selected model changes. With only one diarisation runtime its individual family control stays unavailable. LLM selection remains explicit because it has no comparable local effort control.

Performance Settings presents each family as a discrete Fast/Balanced/Quality/Max control and identifies the effective local model, runtime, and decoding effort beneath it. A choice is persisted before any optional renderer-side synchronization and receives explicit applied or failed feedback, so a cold engine catalogue cannot make the control appear inert. Loading the clone controls does not delay this feedback; only the latest preset updates their draft settings. Families without an installed compatible target stay disabled, name the required engine, and link to its Models view; an engine with no comparable effort contract explains that limitation. The compact sidebar keeps the slider form of the same setting.

Settings > Models turns those tiers into one-click, target-aware model packs. Each pack previews its exact compatible models, installed size, remaining download and aggregate progress before starting the existing resumable installer. Pack tiers can be browsed before any engine is active; browsing does not change the saved performance profile or download models. The pack preselects the largest tier whose download fits the model disk (with the backend's free-space headroom), so a nearly full disk opens on a smaller pack instead of Max. The install/use button applies the selected tier. Fast installs the smallest local ASR and dictation set; Balanced selects the faster Whisper Turbo and Parakeet set; Quality and Max add Whisper large-v3 and local NLLB; on Apple Silicon they install its MLX build, which runs on the GPU instead of the CPU-only CTranslate2 copy, and the saved tier selects MLX Whisper (a Mac already on MLX Whisper stays on it). The saved tier is reconciled after every successful model download, so newly available engines become active without another selection or restart. Diarisation stays explicit because native audio.cpp setup and gated pyannote access require separate consent; LLM stays explicit because it has no common local performance target.

Backend startup was checked live after the lifecycle changes: OmniVoice loaded successfully and the performance-profile endpoint responded. This does not establish the cause of historical native crashes or verify recovery from every stall.

Presets manage only the CTranslate2 Whisper runtime (Faster-Whisper, its crash-isolated subprocess, and WhisperX). When another ASR engine is active, such as MLX Whisper or Parakeet MLX on Apple Silicon or an engine the user picked, a preset keeps it instead of switching to CPU Faster-Whisper. Crash-isolated Faster-Whisper receives the same ASR decoding preset with each transcription request. The parent snapshots the selected beam/best-of values; the child validates them before loading the model. Existing callers without decoding options retain their original defaults, and changing a preset does not require restarting the child.

## Reference transcription

Uploaded voice references use the selected ASR engine through the shared transcribe endpoint's reference mode. This skips word alignment, checks locally installed models before loading, and never enables LLM refinement. Dictation selection remains independent. Missing models leave the optional transcript editable and retryable; asynchronous results do not overwrite manual edits or a subsequently selected saved voice.

Reference mode fails closed if local installation cannot be verified, including unknown model selections and preflight errors. The loader rechecks the actual selected engine and every fallback immediately before loading, bypassing stale positive cache entries.

When dedicated GPU capacity is unavailable, the planner still considers installed
CPU-only candidates within the RAM budget. It does not assume GPU models fit.

## Long lists

Lists that grow without a bound mount only the rows in view once they pass 100 items: Recent takes and saved voices (Clone), the Projects list and grid views, dub projects and the Transcribe history. They share `components/virtual-list.tsx`, which keeps real `ul`/`li` semantics, measures rows so inline confirmations keep their height, and scrolls the active row into view. Shorter lists render every row. `VirtualGrid` (same module) does the same for the Projects grid: it measures its width, derives the column count with the CSS grid's rule (280 px minimum card, 12 px gap), and virtualises whole rows. The gallery and community catalogues (paged 60 and 100 at a time) and the batch job list (capped at 100) stay fully rendered.


### Building the local speech worker

Desktop packaging runs CMake with Git and a C++17 compiler to build the pinned speech runtime. Apple Silicon builds include Metal support. Windows ARM64 builds use MSVC’s feature probes with optional ARM instructions disabled so the worker runs across supported devices. Start with a fresh CMake build directory when changing compiler, target architecture or CPU policy. For a source checkout run the following from the repository root before starting the backend.

```sh
cmake -S native/speech-recognition -B electron/build/asr-dev -DCMAKE_BUILD_TYPE=Release
cmake --build electron/build/asr-dev --config Release --target vs-asr --parallel 4
cmake --install electron/build/asr-dev --config Release --component VoiceStudioAsr --prefix electron/build/asr
```

Without this worker the desktop picker offers the two Parakeet ONNX models. The worker reads one local model per process. VoiceStudio sends mono audio at 16 kHz over pipes and reuses the process for live partials. Files are limited to one hour per request. Custom imports are capped at 4 GiB. Only import models you trust.


## Local audio workflows

- Voice blending updates when the selected voices, blend ratio or profile list changes. Typing in the script leaves the voice list alone.
- Stories checks sound effects availability when the soundtrack editor is open and has effect cues. Closing it pauses checks and keeps the draft.
- Verified dubbing can batch compatible first takes on engines with native batching. Each cue still gets its own check and any needed retry. If a batch times out and inference stops within five seconds, the verified dub continues one cue at a time. Replacing a recording refreshes the speaker comparison and prevents reuse of takes made while the reference was changing. Fixed-seed takes remain serial.
- Music extension decodes and joins the source in a single worker call. The source buffer is released before export, and stereo samples stay interleaved to avoid extra copies.
- The model catalogue checks platform tags once per request and reuses the bundled licence registry and digest until the file changes. Licence acceptance is still checked per model.
