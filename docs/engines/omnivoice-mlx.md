# OmniVoice (MLX)

Engine id `omnivoice-mlx`. Runs OmniVoice on Apple MLX through `mlx-audio` and
shares voices and profiles with the PyTorch `omnivoice` engine.

- Availability: Apple Silicon only, `mlx_audio` importable (`pip install mlx-audio`).
- Model: `OMNIVOICE_MLX_OMNIVOICE_MODEL` (default `mlx-community/OmniVoice-bf16`; a local snapshot path also works).
  The Model Catalogue installs the default at its reviewed revision `8fb0b75` and counts it as
  installed only when every file the loader opens is present (weights, text tokenizer, audio
  tokenizer config).
  Distinct from `OMNIVOICE_MLX_AUDIO_MODEL`, which selects the Qwen3-TTS `mlx-audio` engine.

## Install the MLX weights

The MLX runner needs its own weights: the PyTorch OmniVoice weights are not enough, and the
engine never downloads while generating. Install them before selecting the MLX runner, in one
of three ways:

1. Settings → Model Catalogue → "OmniVoice MLX bf16" → Install (recommended; pins the reviewed
   revision). These weights are **non-commercial**: the app shows the terms and you accept them
   before anything downloads, then press Install again. The two ways below fetch outside the app,
   so read [the terms](../model-credits.md) first.
2. From a shell, into the same Hugging Face cache VoiceStudio reads (`HF_HUB_CACHE`, else
   `HF_HOME/hub`, else the Hugging Face default):
   `huggingface-cli download mlx-community/OmniVoice-bf16 --revision 8fb0b754cad788aaefec690cd55c207e8a628f85`
3. A local snapshot folder anywhere on disk: set `OMNIVOICE_MLX_OMNIVOICE_MODEL` to its path.
   The folder must hold the weights, the text tokenizer files and `audio_tokenizer/`.

Then choose Settings → OmniVoice runner → MLX. If the weights are missing or MLX fails to
load, `omnivoice` keeps working on PyTorch: Settings says why and the backend log records it.
A request for `omnivoice-mlx` by name is not redirected; it fails with a message pointing to
the Model Catalogue.

## Behaviour
- Inline CMU pronunciations and reaction tags work as with PyTorch OmniVoice: mlx-audio uses
  the same text tokenizer and tag split.
- Long text: speech estimated above 30 seconds is rendered in pieces of about 15 seconds and
  joined, as PyTorch OmniVoice does. Without a reference clip, the first piece sets the voice
  of the others. In one pass, a cloned voice loses words from about 35 seconds on and can end
  in noise. Audiobook chapters saved before this change are rendered again.
- Seeds: a seeded single request runs alone and repeats. Seeded batches (dub, batch) repeat
  only with the same batch composition.
- Not listed on hosts without MLX (Windows, Linux, Intel Mac).
- Batching: `generate_batch` uses mlx-audio native `Model.generate_batch`; mixed voices in one call.
- One lock owns every model call. Reference tokens are cached in a 64-entry LRU keyed by (path, mtime, ref text).
- `speed != 1.0` is folded into the estimated `duration_s` (same rule as the PyTorch engine); an explicit `duration` wins.
- Concurrency: requests for `omnivoice-mlx` go through one batching broker. A single
  worker thread owns every model call; it drains whatever is already waiting (up to the
  batch cap) and runs it as one `generate_batch` pass. There is no timer or collection
  window, so a request that arrives while the worker is idle starts at once.
- Queue and batch settings (environment variables):
  - `OMNIVOICE_MLX_MAX_QUEUE` (default 32): the most requests that may wait. Only a full
    queue is refused. A waiting request that is cancelled (timeout, client gone) frees its
    slot at once, before the worker reaches it: it leaves the queue and its temporary
    reference file is deleted then, so cancelled items cannot pile up behind a slow render.
  - `OMNIVOICE_MLX_MAX_BATCH` (default 8): the most clips run in one batch.
- Unload: queued items reload the model lazily if the engine was unloaded while they waited.
- Request timeout: the per-request generation timeout counts the time spent in the queue.
  A timed-out request (including a streamed sentence on `/v1/tts/stream` or `/ws/tts`) drops
  its item and frees its queue slot if it has not started; a running
  item finishes, and the engine stays in use until it does (the broker thread holds the engine
  lease for every render), so a runner switch or eviction never unloads the model under it.
  An archetype or community preview waits on the same broker (not on a shared GPU worker); when
  its timeout fires, the preview cancels its broker item too, so a still-queued preview does not
  render afterwards or hold a queue slot. A clip already rendering finishes first, and the
  preview keeps its lease on the engine until it does; the lease is released off the event loop.
- Ignored options: `postprocess_output` and `denoise` are accepted but ignored (mlx-audio has
  no equivalent). The PyTorch engine applies both, so clip edges and leading/trailing
  silence can differ between the two runners.

## Queue full: HTTP 429

`omnivoice-mlx` requests are not subject to the GPU admission 429 that the PyTorch
`omnivoice` engine keeps. The only refusal is a full broker queue
(`OMNIVOICE_MLX_MAX_QUEUE`): every HTTP route (`/v1/audio/speech`, `/generate`, voice
previews) answers `429` with a `Retry-After` header (seconds, estimated from the current
backlog) and `X-OmniVoice-Retryable: true`. Retry the identical request after that delay.
A community preset preview that has to be rendered (not cached, not a canonical archetype) answers
the same `429` with `Retry-After`; it is no longer turned into a bare `503`.
Streaming `/generate` has already sent its headers, so it ends with an in-band error frame
carrying `retry_after` instead.
Background jobs (dub, batch, audiobook) have no HTTP caller to retry; a full queue fails
that item with the same message, so rerun it once the queue drains.

## Runner setting (PyTorch by default)

The engine id `omnivoice` is served by PyTorch unless you opt in to MLX.

- Setting: `omnivoice_runner` = `pytorch` (default) or `mlx`; the environment variable
  `OMNIVOICE_RUNNER` overrides it. Unknown values mean `pytorch`.
- API: `GET /engines/omnivoice/runner` reports the choice and whether MLX is usable;
  `POST /engines/omnivoice/runner` (admin) changes it.
- With `mlx`, `omnivoice` is served by `omnivoice-mlx` when that engine is available, its
  weights are installed and its last load did not fail; otherwise it falls back to PyTorch with
  a warning naming the reason (`unavailable`, `not_installed`, `load_failed`), also reported as
  `mlx_reason`. After a failed load, choose MLX again or restart to retry.
- Choosing `mlx` releases an idle PyTorch model (unless
  `OMNIVOICE_SINGLE_ENGINE_RESIDENT=0`).
- With `pytorch`, `omnivoice` never reaches the broker and keeps its admission 429.
  Requesting `omnivoice-mlx` explicitly always uses the broker, whatever the setting.
- Switching back to `pytorch` frees the MLX engine and stops its queue. Switching to `mlx`
  again builds one new MLX engine, shared by every route.
- Switching while an MLX request is still running: the engine stays loaded and its queue keeps
  running until that request finishes (the request holds a lease on it). Switching back to `mlx`
  in that window takes the same engine back instead of building a second engine and queue (the
  engine is moved from the cache to the retired list in one step, so no lookup can miss it); once
  the request ends and the runner is still `pytorch`, the engine is unloaded and its queue stopped.
- A preview queued behind a runner switch is bound to the engine it leased when it started, so it
  can never reload weights or start a queue on an engine that was already retired.
