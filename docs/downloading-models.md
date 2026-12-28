# Downloading models — speed & troubleshooting

VoiceStudio downloads models from the Hugging Face Hub on first use. This page
explains how downloads are made fast, how to read the progress, and what to do
on slow or restricted networks.

Unknown or user-managed cache layouts are allowed through so existing manual
engine installs remain compatible.

## Download backend: legacy LFS by default (accurate progress)

VoiceStudio ships `hf_xet` (Hugging Face's chunked, parallel, dedup transfer
backend — the IDM/uGet-style fast path), **but currently runs with Xet
disabled** (`HF_HUB_DISABLE_XET=1`, set by the app). Reason: Xet's transfer
reports progress out-of-band and bypasses the byte-level progress hook, so the
download UI couldn't show real bytes/speed. Until a proper Xet progress hook
lands, the app forces the **classic LFS path**, which streams through the
standard progress reporter and gives accurate downloaded/remaining/speed.

To keep that path **fast** despite Xet being off, the app runs a built-in
**multi-connection (segmented) downloader on by default**. It keeps up to eight
byte ranges in flight, caps each range at 16 MB, and records in a resume manifest
what has arrived: about every two seconds while a range receives data, and when it ends or
its connection drops. The next attempt continues inside an unfinished range, so a
line too slow or unsteady to carry a whole range between two drops still
finishes, and killing the app costs only what arrived after the last record. A
network or temporary server failure that comes after new recorded bytes does not count towards the install's five attempts, so an
unstable connection keeps resuming; failures with nothing new still hand over to
the plain downloader. An origin without range support remains a single stream within the
accelerator. Before publishing the file, the accelerator checks its size and
supported content digest: Git blob SHA-1 for 40-character ETags (including the
Git object header), or SHA-256 for 64-character LFS ETags. A checksum mismatch
leaves any previously installed destination untouched and invalidates the
manifest, so a later retry fetches all ranges again rather than
trusting the rejected bytes. Ordinary connection failures keep the
recorded bytes for resume (cancelling an install removes them, see
[below](#cancelling-a-download)); cancellation is checked during verification
and before publication too. A checksum mismatch stops the install with a failure
instead of switching to an unverified plain transfer; retrying the install can
fetch the rejected ranges again. Other non-transient failures or the final attempt disable acceleration
for the rest of that install and lets plain `snapshot_download` take over. Adding a
free Hugging Face token (first-run setup, or Settings → Credentials) makes this
faster still — authenticated downloads get higher rate limits and fewer stalls.
To force the old single-stream path, set `OMNIVOICE_SEGMENTED_DOWNLOAD=0`.

The segmented downloader checks the initial destination and every redirect,
then pins each HEAD, body and range request to a validated public address.
Redirects returned only by GET or range requests use the same checks and
pinned transport; public hops retain range validation and content verification,
while a refused hop stops the install before any legacy-transfer fallback.
Changed DNS answers cannot turn a previously checked hostname into a private
network fetch, including when a connection pool or proxy is used. HTTPS keeps
the original hostname for certificate verification and SNI, and requests keep
their original Host header. System HTTP/HTTPS/SOCKS proxies and `NO_PROXY`
continue to apply to the original hostname; a configured local proxy remains
usable. Hugging Face redirects to public CDNs remain supported, without
forwarding the Hub token to those CDNs. Injected HTTP clients also keep their
default authentication and cookies on the original origin (including a secure
HTTP-to-HTTPS upgrade on default ports); an explicit Hub token remains authoritative on trusted Hugging Face HTTPS hosts.

DNS validation uses a finite connection-timeout budget (30 seconds by default),
including waiting for bounded resolver capacity. Cancellation does not wait for
a stalled operating-system resolver. An interrupted, timed-out or unavailable
check of a redirect target stops the install, including when another range
fails first; its unresolved result cannot enable a plain-transfer fallback.

Some networks cannot carry an address-pinned transfer: a VPN or proxy app in
TUN or fake-IP mode (Clash, sing-box, Surge) answers every lookup with
198.18.x.x addresses, and some resolvers only work through the proxy. When the
lookup of the Hub's own download URL returns only such addresses, or the lookup
of an already checked host does not finish, the install switches to the plain
downloader at once and logs the reason. That URL is the Hub client's own answer,
which the plain downloader fetches anyway, so nothing new is contacted. A range
whose lookup was cancelled because another range failed reports that range's
real error, which keeps the usual retry and fallback behaviour.

A redirect that the accelerator found pointing at a private address stops the
install instead of switching to a plain transfer. For an intentionally private model mirror, the existing
`OMNIVOICE_ALLOW_PRIVATE_URL_IMPORTS=1` opt-in permits private destinations;
that setting also permits private URL imports elsewhere in the app. Leave it
off for public model hosts. This policy is scoped to the segmented downloader
and does not block the app's unrelated local backend connections.
Hub metadata and plain Hugging Face transfers use the Hub client's transport;
the address-pinning guarantee applies to accelerated transfers. Ordinary
transfer failures after destination validation retain the documented plain-transfer
fallback. Within an
accelerated transfer, a working address is preferred only while fresh validated
DNS answers still contain it, avoiding repeated dead-family timeouts per range.

State is reported at **Settings → About** / `GET /system/info`:

- `fast_download.xet_installed` — `hf_xet` present (true)
- `fast_download.xet_active` — whether Xet actually drives downloads (false by
  default, because of `HF_HUB_DISABLE_XET`)
- `GET /system/info` reports `fast_download.xet_enabled` only when Xet
  is *active*.

The backend logs one line at startup, e.g.
`downloads: Xet disabled → legacy LFS (hf_xet 1.4.2 installed=True)`.

### Re-enabling Xet (advanced, opt-in)

Power users who want Xet's speed and don't mind coarser progress can set
`HF_HUB_DISABLE_XET=0`. With Xet active, the overall bar advances by file and
snaps to the exact total on completion (per-file *byte* speed isn't shown,
which is exactly why it's off by default). Xet needs a 64-bit OS (all supported
VoiceStudio platforms).

## Reading the progress

When a download starts you'll see, in order:

1. **Resolving** — the app fetches the file list and computes an exact plan:
   total size, how much is already cached, and how much will actually
   download (shown before any bytes move).
2. **Downloading** — one overall bar with the file count (e.g. `3/7 files`),
   total size, and — on networks where per-byte progress is reported — live
   speed and ETA.
3. **Done** — the bar lands on 100% at the true total size.

> Note: the exact total and "already cached / to download" split are known
> up front (a pre-flight resolve), so remaining is accurate from the start.
> Live per-byte speed appears once a file is large enough to stream over
> several seconds; very small/fast files may jump straight to done. The bar
> always lands on the exact total at completion. (If Xet is re-enabled,
> progress becomes file-granular — see above.)

## Advanced / opt-in tuning

These apply to every platform identically. Set them as environment variables (or
via **Settings → API keys / environment**). The segmented accelerator is **on by
default** (set its var to `0` to disable); the rest default **off**.

| Setting | Env var | Effect |
|---|---|---|
| Segmented accelerator | `OMNIVOICE_SEGMENTED_DOWNLOAD=0` | **On by default** (see above). Set to `0` to force the old single-stream legacy-LFS download instead of the parallel byte-range one. |
| Max parallel files | `OMNIVOICE_DOWNLOAD_MAX_WORKERS` (default 8) | Files fetched at once. Xet already parallelises *within* a file, so raising this rarely helps and uses more memory. |
| High-performance mode | `HF_XET_HIGH_PERFORMANCE=1` | Maximum throughput. Needs lots of RAM and bandwidth — can **hurt** low-RAM machines. Leave off unless you have headroom. |
| Spinning-disk (HDD) | `HF_XET_RECONSTRUCT_WRITE_SEQUENTIALLY=1` | Sequential writes; avoids parallel-write thrash on HDDs. Leave off on SSD/NVMe. |

## Restricted networks / mirrors (e.g. China)

**Automatic (the default).** When no endpoint is explicitly configured,
VoiceStudio picks one for you: it probes `huggingface.co` and the community
mirror `hf-mirror.com` in parallel (short HTTPS reachability + latency
checks — no geo-IP lookups, no third-party services; your device
language/timezone only decides which endpoint is probed *first*), prefers the
official endpoint unless the mirror is decisively faster, and remembers the
winner. The decision is re-tested only on the first-run system check, after a
network-classified download failure (the failed download retries once on the
new winner), when it's more than 7 days old, or when you press **Test again**
in **Settings → Models → Hugging Face mirror**. Use an endpoint you trust:
size and digest checks detect damaged transfers against the metadata supplied
by that endpoint; they do not independently authenticate its publisher or make
an untrusted mirror safe. Opt out with `OMNIVOICE_HF_ENDPOINT_MODE=manual`.

**Behind a proxy script.** If neither address answers directly, the desktop app
tries them through the proxy your computer names for Hugging Face, including one
from an automatic (PAC) script, and keeps using it while that works. Only model
downloads go through it, made by the app or by a voice engine it starts. A proxy set in **Settings → Network** or in the
environment always wins, and SOCKS4 proxies are not supported here.

**When both are blocked.** If neither address delivers a model you install,
VoiceStudio gets the same files from `modelscope.cn`. This covers the models
listed in `backend/config/model_files.json` (OmniVoice, VoxCPM2, most
faster-whisper and MLX models, Whisper large-v3 for PyTorch and the CosyVoice
GGUF files, among others). Every
file downloaded this way must match a SHA-256 fingerprint that ships with the
app, and lands in the same cache folder; files already there are kept. It
needs no account and never applies to gated models, to an endpoint you set
yourself, or with `OMNIVOICE_HF_ENDPOINT_MODE=manual`. Models that are not
listed still need Hugging Face or its mirror. Engine installs that bring their
own model, such as CosyVoice 3 and MOSS-SoundEffect, use the same list, and so
do MOSS-TTS 1.5, Supertonic-3 and VoxCPM2 when they get their model on first
use: once the engine reports that it cannot reach Hugging Face, VoiceStudio
fetches the files and starts it again. The small AudioSeal model behind the invisible
watermark is on the list too: it is fetched, from the first of these servers
that delivers it, when audio is first marked or checked. An `https` endpoint you
set yourself is asked first for it, then `huggingface.co`.

The automatic choice also applies when models load. With no endpoint
explicitly configured, the backend uses the picked endpoint as its Hugging Face
default, from startup and right after a new pick (such as the first-run check),
and engine processes it starts inherit it. A model load that needs a file from
the Hub then uses the mirror instead of failing on a blocked `huggingface.co`
(#4503). This does not count as an explicit choice: the next automatic decision
replaces it, and choosing a different endpoint in Settings asks for a restart.
The mirror never receives your Hugging Face token. If the automatic choice
moves back to `huggingface.co` during a session, restart the app before
downloading a gated model with your saved token.

This retry also applies to the model weights fetched by one-click engine
installation. It retries once only when a network failure selects a different
automatic endpoint; explicit endpoint choices stay fixed, and a full disk
stops the download immediately.

If an engine's live sidecar fails while fetching its first-use model weights,
an automatic endpoint change also restarts that sidecar before one retry, so
its Hub client reads the new endpoint. An unchanged endpoint or a non-network
engine failure does not restart it.

**Explicit (always wins).** To pin an endpoint yourself:

```
HF_ENDPOINT=https://hf-mirror.com
```

Set it in **Settings → Models → Hugging Face mirror** (quick-pick presets and
a custom URL — any explicit choice switches the panel to manual mode and is
**never** auto-switched), or as an environment variable before launching. On
first run, the setup wizard's network check reports which endpoint the
automatic selection picked, and still offers the mirror quick-pick when
nothing is reachable — the check is a warning, not a blocker, so an offline
or firewalled machine can still finish setup once models are available
(mirror, or [manual download](#manual-download) below). If a wizard download fails because the
**configured** mirror is unreachable, the same quick-pick (including
**Hugging Face (official)**) appears right next to the failed row — switching
applies to downloads **immediately** (no restart; only already-loaded engines
re-read the endpoint at startup), clears the retry cooldown, and retries the
failed download at once. Caveats:

- A mirror serves the **classic** download path, **not Xet** — you lose
  chunk-dedup and Xet's parallel fetch, but you gain reachability. On the
  classic path, per-byte speed/ETA **is** shown continuously.
- Russia and some networks have no official mirror; use a VPN/tunnel.
- A custom mirror URL must use `https://` (plain `http://` is accepted only
  for a local proxy on `localhost`/`127.0.0.1`) and must not contain a user
  name, password, query or fragment.
- Your Hugging Face token is sent only to Hugging Face, never to a mirror —
  including token checks and gated-access checks. Gated models (speaker
  diarization) therefore download from the official endpoint: in **Auto** mode
  they always do, even when automatic selection picked the mirror; with a
  mirror you chose yourself, the install fails with `HF_MIRROR_GATED` — switch
  to **Hugging Face (official)** to install them.

## Manual download

Use this when the app cannot finish a download itself. Models live in a standard
Hugging Face cache: one `models--<owner>--<name>` folder per model.

**Find the folder.** **Settings → Storage** shows the models folder, and can move it
to another drive. Use the shown folder as it is, except in two cases that need the
`hub` folder inside it: the default `~/.cache/huggingface` on macOS and Linux, and a
folder you set with `HF_HOME`. If models are already installed, the right folder is the
one that holds their `models--…` folders.

**Then add the model**, either way:

- **With the `hf` command** (`pip install -U huggingface_hub`). Finished files are
  kept, so repeat the command until it completes. Put the folder you found above
  after `--cache-dir`:

  ```
  hf download k2-fsa/OmniVoice --revision <revision> --cache-dir "<models folder>"
  ```

  `<revision>` is the version VoiceStudio has reviewed: the model's
  `runtime_revision` in
  [`backend/config/model_licenses.json`](../backend/config/model_licenses.json).
  If `huggingface.co` is blocked, set both `HF_ENDPOINT=https://hf-mirror.com` and
  `HF_HUB_DISABLE_IMPLICIT_TOKEN=1` first. Without the second, `hf` sends your saved
  Hugging Face token to the mirror. Models that need a token have to come from
  `huggingface.co` itself: remove both settings before downloading those.
- **From another computer** that already has it: copy the whole
  `models--<owner>--<name>` folder, with everything inside. Some models need others
  too: speaker diarization (`pyannote/speaker-diarization-3.1`) also needs
  `pyannote/segmentation-3.0` and `pyannote/wespeaker-voxceleb-resnet34-LM`, and
  downloading it needs a Hugging Face token with access to those repositories.

If you used `hf` and the model's folder already has a file named `voicestudio-revision`
or `refs/main`, an older version may be recorded there. Write the `<revision>` you
downloaded into `voicestudio-revision` (create it if needed, with no file extension) and
leave `refs/main` alone.

Restart VoiceStudio. If **Model Catalogue** still does not show the model as
installed, press **Install**: finished files are reused, not downloaded again. On a
computer with no connection, delete the file `voicestudio-installing` from the model's
folder instead (an interrupted download leaves it there), but only once every file is
in place.

Loose files saved from the website are not recognised. Engines that need their own
Python packages still have to be installed from Model Catalogue.

## Cancelling a download

The engine's **Weights** list in **Model Catalogue** lets you cancel an
in-flight install. The transfer stops at its next chunk (or before it starts,
if you cancel while it is still resolving; with the opt-in Xet transfer a file
already in progress may finish first), and the row shows *cancelling*
until cleanup finishes. Cleanup removes what that download wrote: partial
`*.incomplete` / `*.part` files, files it finished, and new snapshot entries.
Files that were already in the cache before you started (an earlier revision
or another model's files) are kept, so the model returns to its previous state.
On Windows, a file still held open is retried for a few seconds before it is
left in place, and nothing is removed while another install writes to the same
repository. Cancelling also clears the failure cooldown, so you can start
the download again immediately.

## Troubleshooting

- **Stuck on "Resolving…"** — the Hub is slow to return metadata, or you're
  rate-limited without a token. Add a token (see
  [docs/setup/huggingface-token.md](setup/huggingface-token.md)) and retry.
- **Very slow / stalling** — try a mirror (above), or a wired connection.
  High-performance mode only helps if RAM and bandwidth are plentiful.
- **"An error happened while trying to locate the file on the Hub"** — read the
  **Cause** at the end of the message. It names what stopped the download, for
  example HTTP 403 (a VPN, proxy, firewall or wrong token), HTTP 429 (too many
  requests; wait or add a token), a proxy that needs a sign-in, or antivirus
  scanning the secure connection.
- **"download finished but no model weights were found"** — the download was
  interrupted and left a partial snapshot. Delete the model in
  the engine's **Weights** list in **Model Catalogue** and install it again.
- **Out of disk** — model sizes are shown in the catalog; free space or change
  the cache location with `HF_HOME` / `HF_HUB_CACHE`. An install also keeps
  2 GB free on the model disk after the download, so it needs the download
  size plus 2 GB; the warning in Model Catalogue shows both numbers.

### Choosing models by hardware

The recommended model set considers available total system RAM and dedicated
GPU memory, leaving headroom for the system. Known Whisper variants that exceed
the estimated working-memory budget are omitted from the recommended bundle,
while lighter alternatives are offered. All supported models remain available
in the catalogue, including the required VoiceStudio TTS model.

Model rows and model packs show approximate working RAM and dedicated VRAM
for models with known estimates, beside their download sizes. Apple Silicon
uses shared memory, so the estimate is shown as RAM. These estimates are
advisory; actual utilization can vary with the engine, generation parameters
and other apps running on the same machine.
