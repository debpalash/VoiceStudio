# VoiceStudio: CosyVoice Engine

CosyVoice is an optional multilingual TTS backend for zero-shot voice cloning
and instructed speech. A one-click install runs it in its own
environment and process; an existing source installation keeps
running in-process.

## Downloaded weights and an available engine are different states

The Model Catalogue tracks model weights separately from engine runtime
availability. A downloaded
`FunAudioLLM/Fun-CosyVoice3-0.5B-2512` cache means the model files reached the
machine. It does not prove that the VoiceStudio backend can import and run
CosyVoice. The catalogue download and managed engine install select the same
reviewed CosyVoice 3 revision and runtime files (about 5.4 GB), including the
BlankEN model and tokenizer. Preflight totals and the transfer omit the unused
RL checkpoint, alternate flow ONNX export and batch speech tokenizer that share
the upstream repository; previously the catalogue fetched about 9.8 GB. Existing
cached files and user-managed model directories are not removed or rewritten.
This download reduction does not diagnose or fix speech-quality problems.

For an existing source installation, the same Python interpreter that runs
the VoiceStudio backend must import:

```python
from cosyvoice.cli.cosyvoice import AutoModel
```

It then loads the directory named by `OMNIVOICE_COSYVOICE_MODEL`, or defaults
to `pretrained_models/Fun-CosyVoice3-0.5B`. That path must resolve to the usable
model directory, not only the parent Hugging Face cache directory.

## One-click install

Click **Install** in **Model Catalogue → Engines → CosyVoice**. VoiceStudio
gives CosyVoice its own folder under the data directory and its own Python
3.11 environment, and runs it there in a separate process. The install:

- clones a reviewed CosyVoice commit and the Matcha-TTS code it depends on;
- downloads the CosyVoice 3 weights (about 5.4 GB).

It differs from upstream's own setup:

- **PyTorch 2.7.0.** The CUDA 12.8 build on an NVIDIA GPU, the CPU build on
  Linux ROCm build on a ROCm host, the CPU build on other Windows and Linux
  machines, and the regular build on Apple Silicon.
  Upstream's 2.3.1 exists only for CUDA 12.1 and cannot run on RTX 50-series
  GPUs. On Linux ARM64 (for example DGX Spark) only torch takes that build
  and torchaudio installs the plain 2.7.0 wheel, because PyTorch publishes
  its ARM64 torchaudio 2.7.0 without a `+cu128` or `+cpu` label.
- **Leaner dependencies.** No TensorRT, DeepSpeed or GPU onnxruntime, and no
  third-party package index. Upstream uses them for extra speed on Linux;
  synthesis works without them. On Windows x64 PyWORLD installs from its
  published wheel and needs no compiler. Elsewhere it requires one: Xcode
  Command Line Tools on macOS, Visual Studio Build Tools with C++ on Windows
  ARM64, or the distribution’s C++ build tools on Linux. Without one, the install stops
  with "no C++ compiler found" and names the tools for your system; install
  them and click **Install** again to resume. SoX is not needed.
- **Patched dependencies.** Where upstream pins a release with a published
  security advisory (diffusers, hydra-core, lightning, modelscope, onnx,
  protobuf, transformers), the install uses the fixed release. Healthy installs
  from before 0.6.3 keep working with Python 3.10 and transformers 5.10.1, whose
  known flaw is in the `transformers serve` command that VoiceStudio never
  runs. To move one to the fixed release, uninstall CosyVoice in
  **Model Catalogue → Engines** and install it again.
- **No text normaliser.** Upstream's (wetext) downloads its data from
  ModelScope on every model load, and ModelScope rate-limits those
  downloads, so a normaliser could half-download and fail silently. The
  one-click install leaves it out, and CosyVoice reads text as written:
  spell out numbers, dates and symbols where the pronunciation matters.
- **Only the weights CosyVoice 3 loads.** Not the RL and TensorRT variants
  that share its repository.

Nothing it installs touches VoiceStudio itself or any other engine, and
**Delete** in the same row removes only that folder. An existing source
installation keeps working as it is. The button is not offered on Intel
Macs, where PyTorch 2.7.0 has no build.

CosyVoice 3 has no built-in voices. With no reference clip, the one-click
install speaks in the voice of upstream's own sample prompt; a source
installation uses the model's first built-in speaker, if it has one. An instruct only steers the delivery
of a reference voice, never its timbre, so Voice Design (a voice from a text
description such as "adult male") is not offered for CosyVoice; use OmniVoice
or VoxCPM2 for that, or clone a reference clip.

## Source builds and existing installations

The upstream CosyVoice project recommends its own Python 3.10 Conda environment
and SoX. The one-click install above gives CosyVoice that separate
environment. Installing upstream dependency pins into VoiceStudio's
shared backend environment can also conflict with other engines.

Existing source installations remain usable when the VoiceStudio backend's
interpreter can already import `cosyvoice.cli.cosyvoice.AutoModel`. Keep a
working installation in place. Before starting VoiceStudio, set
`OMNIVOICE_COSYVOICE_MODEL` to its usable model directory through the source
checkout's environment or project `.env` file.

For upstream setup details, read the
[official CosyVoice installation guide](https://github.com/QwenAudio/CosyVoice#install).
Those steps create a standalone CosyVoice environment. Prefer the managed
one-click installer above for the Electron app.

## Diagnose an unavailable engine

Include these facts in a support question or bug report:

1. The exact VoiceStudio version.
2. The full reason under **Model Catalogue > Engines > CosyVoice** after
   selecting **Re-check**.
3. The CosyVoice lines from **Settings > Logs > Backend** immediately after
   that check.
4. On Windows, the output of `where.exe sox` in PowerShell.

These facts distinguish a downloaded-model state from a missing Python runtime,
missing SoX executable, or incorrect model directory. Do not delete a model
cache or reinstall dependencies until the log identifies which state failed.

The public report that exposed the misleading installed state is
[Discussion 1631](https://github.com/debpalash/VoiceStudio/discussions/1631).


On hosts without CUDA, the managed sidecar normalizes the LLM, flow and vocoder
weights to float32 to match upstream CPU inputs. CUDA keeps its selected
precision. This prevents the CPU Float/BFloat16 matrix mismatch; it does not
establish that every reported installation or speech-quality problem is fixed.

### Repairing missing runtime imports

The managed recipe includes gdown, wget and pyarrow, and builds pinned PyWORLD
source that no longer needs `pkg_resources`. Its final check imports the dataset
processor and Matcha utilities as well as AutoModel. If an older installation
needs repair, choose **Install** to reuse the available weights. If only the
weights are missing and the import check passes, the download resumes in
the existing installation without requiring `uv`.

A repair that requires Python 3.11 builds a separate environment and installs
the dependencies again. Allow space for both copies. VoiceStudio switches
only after the new installation passes its checks. A failed upgrade leaves
the old environment in place.

If an external `OMNIVOICE_COSYVOICE_DIR` setting pins the managed installation,
remove that setting and restart VoiceStudio before choosing **Install**.
Otherwise the setting would override the repaired installation on restart.

Older versions of VoiceStudio may not recognize an installation created or
rebuilt with Python 3.11. If you roll back and the engine becomes unavailable,
run **Install** in that version to rebuild it with its own dependencies.
User-managed environments are not rewritten. Do not downgrade setuptools merely
to restore `pkg_resources`.

### Speech context with newer Transformers

The managed sidecar loads Qwen in float32 before applying the trained checkpoint,
then preserves upstream's explicit precision choices. It also includes cached
prompt tokens in incremental attention masks: a one-token mask in newer
Transformers otherwise hides the text and voice context and produces unrelated
or garbled speech. Existing Transformers 4 environments and legacy cache tuples
remain supported; full masks are left intact.

A real CosyVoice 3 CPU check with Transformers 5.10.1 now reproduces the complete
89-word English input, verified with an independent local speech recognizer.
A tiny randomly initialized Qwen regression checks cached versus full-context
decoding without downloading any model in CI. This does not certify every
language, voice reference, or GPU configuration.
