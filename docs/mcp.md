# MCP server — let agents speak in your voice

VoiceStudio ships an [MCP](https://modelcontextprotocol.io/) server so AI agents
(Claude Code, Cursor, …) can synthesize speech, generate songs, clone voices,
transcribe audio, and list your voices — locally, in a voice you choose per
agent. The server is **mounted on the running backend** at `/mcp`, so there's
nothing extra to start once VoiceStudio is open.

## Tools

| Tool | What it does |
|---|---|
| `generate_speech` | Turns text into WAV by default, using the agent-bound voice unless `profile_id` is supplied. An omitted `language` uses the profile language; explicit `Auto` overrides it. In `files` or `both` mode, `format="opus"` or `"ogg"` provides Ogg/Opus at both `audio_url` and `output_path`; ffmpeg must be installed. Optional `paragraph_gap_ms` (0–5000) and `trim_engine_silence` add narration pauses ([Paragraph gaps](expressive-speech.md#paragraph-gaps)); `[pause 800ms]`, `[slow]`, `[fast]`, `[emphasis]` and `[spell]` in the text work too. |
| `generate_music` | Generates a complete 48 kHz stereo song or instrumental locally with ACE Music v1 Flash from `prompt` and optional `lyrics`; `duration` is 1–600 s, `seed` repeats a take, `score` plans an ABC score first and `direction` adds genre, mood, instruments, bpm, key, language or singer direction. The WAV is returned in the configured output mode. Requires ACE Music installed and its model terms accepted in the Music workspace; a call waits for the render and can take minutes on a small GPU. |
| `clone_voice` | reference audio (base64, or a `ref_audio_path` under the base path) → new voice profile. Returns a `profile_id` for use with `generate_speech`. |
| `describe_voice` | Maps free text to design attributes (gender, age, pitch, style, accent) and reports words it could not map, without saving anything. |
| `design_voice` | Creates a **design** profile from a matching description, saves that description on the profile, and returns its `profile_id` for `generate_speech`. Its stable, fixed-seed identity sample renders while saving, or on first use if the engine is not ready. Descriptions mapping to no attribute are refused. |
| `transcribe` | audio (base64, or an `audio_path` under the base path) → text (646 languages). |
| `list_voices` / `list_personalities` / `list_languages` | enumerate what's available. |
| `check_health` | backend status + active GPU device. |
| `list_engines` | TTS / ASR / LLM engines: which are available, which is active, why one is not, and what each can do. A capability that is not listed is not supported. The full inventory with disk use and diagnostics stays at `GET /engines`. |
| `search_gallery_voices` | Search the local voice gallery by `query` / `category` (`limit` 1–100). Gallery entries are not profiles; save one as a profile in the app to speak with it. |
| `list_projects` / `get_project` | Saved studio projects (`limit` 1–200) and one project's detail. A `state` over about 20 KB is replaced by `state_omitted`. |
| `list_history` / `get_generation` | Recent generations (no audio bytes; text clipped to 500 characters, `limit` 1–50) and one take with its full text. |
| `list_dub_history` | The 30 newest saved dubbing jobs, without segment data. |
| `start_dub_prep` | Starts a dub without blocking: ingests a video or audio file from `media_path` (confined to the base path, streamed rather than buffered) and returns `job_id` and `task_id` at once. It only prepares the job (audio extraction, optional speech/background separation); transcription, translation and rendering continue in the app. |
| `list_jobs` / `get_job_status` | Poll background jobs: `status` is `pending`, `running`, `done`, `failed` or `cancelled`, and `error` explains a failure. Pass `start_dub_prep`'s `task_id`. Cheap and never waits. |

Every tool carries MCP annotations (`readOnlyHint`, `destructiveHint`,
`idempotentHint`, `openWorldHint`) and a title, so clients can auto-approve the
read-only ones. No tool is destructive, and all stay on the local backend
(`openWorldHint: false`). `generate_speech`, `generate_music`, `clone_voice`,
`design_voice` and `start_dub_prep` create data and are not read-only.

There is no MCP translate tool: the backend's translate route defaults to an
online provider, which would break local-first, so translation stays in the app.

## Resources and prompts

| Resource | Content |
|---|---|
| `voice://{profile_id}` | One voice profile. |
| `voices://all` | All saved voice profiles (as `list_voices`). |
| `languages://popular` | Popular language codes and how to address the rest. |
| `engines://installed` | Engine inventory (as `list_engines`). |
| `projects://recent` | The 30 most recently updated projects. |
| `history://recent` | The last 20 generations. |

| Prompt | Arguments | What it asks the agent to do |
|---|---|---|
| `narrate_script` | `script`, `voice`, `style` | Pick a voice, narrate with paragraph gaps, report ids and paths, not audio. |
| `dub_video` | `media_path`, `target_language`, `source_language` | `check_health`, `start_dub_prep`, poll `get_job_status`, then hand the job to the app. |
| `clone_voice_from_sample` | `sample_path`, `name` | Transcribe the sample, `clone_voice`, then verify with a short render. |

Tool results that come from the library (projects, history, gallery, jobs) pass
through the same secret and home-path scrubber as backend errors.

`list_voices`, `list_personalities`, `transcribe`, and `check_health` return
JSON-encoded text in their MCP tool responses. The `voice://{profile_id}`
and `history://recent` resources also return JSON text; recent history
contains at most 20 items. Parse the returned text with a JSON parser
(for example, Python's `json.loads`). A missing voice returns a JSON object
with an `error` message.

## Output mode and file inputs

An LLM agent pays for every byte it receives in context, and a WAV as base64
is a lot of bytes. Two environment variables move the audio out of the
conversation and onto disk, where an agent can hand it to a player or another
tool by path:

| Variable | Values | Effect |
|---|---|---|
| `OMNIVOICE_MCP_OUTPUT_MODE` | `resources` (default) · `files` · `both` | `resources` returns `wav_base64` inline (the original contract). `files` returns `audio_url` (the render served at `/audio/<audio_id>.<format>`, on the address the agent used for `/mcp`; send the same PIN or key to open it) and, when a base path is set, `output_path` — the requested format written into that directory. `both` returns everything (the inline data is always WAV). |
| `OMNIVOICE_MCP_TIMEOUT_S` | seconds (default: follows the backend) | How long a tool waits on the backend. Unset, each tool waits as long as the backend itself would, plus 30 s, and never less than 120 s. `transcribe` follows the larger of `OMNIVOICE_ASR_TRANSCRIBE_TIMEOUT_S` (300 s by default) and the uploaded audio duration times `OMNIVOICE_ASR_TIMEOUT_REALTIME_FACTOR` (default 2, 0 disables scaling), with queue time included. Both file and base64 uploads are probed locally; unknown duration uses the floor. Remote MCP hosts should have ffprobe installed and matching ASR settings; an explicit MCP timeout remains authoritative. `generate_speech` follows the backend's queue wait (`OMNIVOICE_GPU_QUEUE_TIMEOUT_S`, 1,800 s by default) plus the larger of `OMNIVOICE_GENERATE_TIMEOUT_S` and `OMNIVOICE_CPU_GENERATE_TIMEOUT_S`, plus 1 s per 40 characters past 1,200. `generate_music` waits for the same queue timeout plus the music route's 900 s render budget and 15 s per requested second. The agent then gets the backend's own timeout error instead of an empty one. Set this to use one fixed wait for every tool. On a machine that hasn't downloaded the OmniVoice model yet, the first `generate_speech` also downloads it (about 2.3 GB) inside the backend's budget: install the model first (first-run setup, or Model Catalogue) or raise `OMNIVOICE_GENERATE_TIMEOUT_S` before the first call. |
| `OMNIVOICE_MCP_BASE_PATH` | a directory | The **security boundary** for file-shaped traffic. `transcribe(audio_path=…)`, `clone_voice(ref_audio_path=…)` and `start_dub_prep(media_path=…)` read only from inside it (relative paths resolve against it, absolute paths must already lie within it, symlinks are resolved before the check), and files mode writes only into it. With no base path configured, path arguments are refused with a reason. |

`generate_speech(format="wav")` remains the default; `format="ogg"` and
`format="opus"` both encode **Opus inside Ogg**, with `.ogg` and `.opus`
extensions respectively and `audio/ogg` HTTP media type. The backend converts
the saved WAV on demand for the URL, even if no base path is configured;
repeated URL fetches reuse a bounded in-memory Opus cache rather than loading
and transcoding the WAV again. Changing the WAV invalidates that cache;
deleting it makes the URL return 404.
With a base path the MCP process also transcodes the file. These compressed
formats require ffmpeg on the backend (and on the MCP host if it writes a file).
The tool checks the backend URL before reporting success; missing encoders or
conversion failures return an error instead of labelling WAV bytes as Opus.
`format` must be one of `wav`, `ogg`, `opus` and compressed output requires
`files` or `both` mode. In `both`, `wav_base64` is the original WAV even if
the URL and file are Opus.

Input files are opened through confined, no-follow descriptors after path
validation, so replacing a checked file or parent directory cannot redirect a
read outside the base path.

Set them on the **backend's** environment for the mounted `/mcp` endpoint
(the launcher, a service file, Docker `-e`), or on the server entry's `env`
when running `python -m backend.mcp_server` standalone. The base path must be
visible to both the backend and the agent. If they run in different containers
or filesystem namespaces, mount one shared directory at the same path in both;
`output_path` is reported in the backend's namespace. The agent's working
directory is suitable only when that shared mount exists. With this setup,
`OMNIVOICE_MCP_OUTPUT_MODE=files` keeps every render out of agent context while
still returning a path the agent can use.

## Connecting

### Streamable HTTP (modern clients)

Point your client at the mounted endpoint:

```
http://localhost:3900/mcp/
```

This local HTTP connection supports consumption tools without an administrator
key, including clone and design profile creation. Editing, deleting or importing
saved content requires administrator access. An HTTP connection, including one
through the stdio shim below, does not inherit the bridge's local operator rights;
see [API authorization](api-auth.md#admin-routes-and-server-mode).

Keep the trailing slash: `/mcp/` works on every VoiceStudio version. Current
backends also answer bare `/mcp` directly (every Streamable HTTP method —
`POST`, `GET` for the event stream, `DELETE` — with no redirect, whether or not
the backend also serves the web UI); older Docker and source builds returned
HTTP 405 for bare `/mcp`, so existing configs using it work once you update. Use the backend's real port if you moved it with
`OMNIVOICE_PORT`.

The desktop app exports ready-made client configurations for the current
backend address, all using `/mcp/`, under **Integrations**: Claude Code (`.mcp.json`), Cursor
(`.cursor/mcp.json`), Codex CLI (`~/.codex/config.toml`), and a generic
Streamable HTTP + stdio card under **Model Context Protocol**. For Codex CLI
the exported table is:

```toml
[mcp_servers.voicestudio]
url = "http://127.0.0.1:3900/mcp/"
http_headers = { "X-OmniVoice-Client-Id" = "codex-cli" }
```

This follows the [Codex MCP configuration](https://developers.openai.com/codex/mcp):
a `url` key selects Streamable HTTP and `http_headers` adds static headers.

**Hermes Agent** ([Nous Research](https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp))
connects with no extra VoiceStudio setup. Add the server to
`~/.hermes/config.yaml` and restart Hermes:

```yaml
mcp_servers:
  voicestudio:
    url: "http://127.0.0.1:3900/mcp/"
    headers:
      X-OmniVoice-Client-Id: "hermes"
```

Any MCP client that speaks Streamable HTTP works the same way; the desktop app
has no Hermes-specific card because the generic **Model Context Protocol** card
already covers it. Bind the `hermes` client id to a saved voice under
[per-agent voices](#per-agent-voices).

To bind this agent to a specific voice, send an
`X-OmniVoice-Client-Id` header (e.g. `claude-code`). See
[per-agent voices](#per-agent-voices).

### Sharing with other devices

Open **Settings → Sharing & Remote Access** on the host. Each MCP switch
takes effect on the running share and persists across restarts. Neither
switch starts a share or changes its startup preference. Turn both off to
keep sharing the web UI while using MCP only locally on these listeners.

**Offer MCP over LAN share** is on by default for existing clients.
Turn on **Local network** to start the PIN-protected share.
Use the displayed LAN address and share port with `/mcp/`, and send the shown
access PIN as `X-OmniVoice-Pin`. Use the following HTTP example **only on a
trusted LAN**: HTTP sends the PIN and MCP traffic without encryption, so a
network observer could capture and reuse the PIN. On an untrusted or shared
network, use an encrypted tunnel or HTTPS (for example, Tailscale Serve or a
TLS reverse proxy) instead.

A reverse proxy must enforce its own authentication: loopback requests with an
accepted Host bypass the sharing PIN gate, so forwarding `/mcp/` through a
local proxy does not make the share PIN an access-control boundary. HTTPS
encrypts the connection but does not replace that proxy-side authentication.

```toml
[mcp_servers.voicestudio]
url = "http://192.168.1.50:3901/mcp/"
http_headers = { "X-OmniVoice-Pin" = "123456", "X-OmniVoice-Client-Id" = "codex-cli" }
```

If you see several addresses, use one on the same network as your MCP client.
VoiceStudio lists detected VPN tunnels last, even when a VPN owns the default
route. The first QR code follows that order. All listed addresses remain available.

VoiceStudio admits its current LAN addresses to the MCP DNS-rebinding guard
only while both LAN sharing and its MCP switch are on. Turning MCP off
blocks MCP on the share port without changing the PIN or closing the web UI.
Overlapping enable/disable requests are serialized so a listener or temporary
MCP allowlist cannot be left behind by competing lifecycle changes.
The same PIN protects both ordinary API requests and MCP sessions.

The PIN grants consumption access, including clone and design profile creation,
as ordinary API clients can do. Editing, deleting or importing saved content
remains administrator-only. For administrator access, send
`Authorization: Bearer <credential>` over HTTPS or an encrypted tunnel, subject
to the backend's desktop/server-mode policy. The bridge preserves the HTTP
caller's actual peer and credentials for consumer checks, and HTTP loopback
re-entry still requires administrator proof for admin operations. Forwarded
address headers cannot substitute for the real peer. A missing or broken
transport context never counts as a local stdio session.

**Docker, a hostname, or a manually bound server:** the MCP SDK rejects
non-localhost Host headers by default (DNS-rebinding guard). Set
`OMNIVOICE_MCP_ALLOWED_HOSTS` to a comma-separated list of host patterns the
agent connects from (e.g. `host.containers.internal:*,192.168.1.50:*`).
Keep this on a trusted LAN or behind TLS (Tailscale Serve, a reverse proxy
with HTTPS) — the MCP transport has no additional authentication by default,
so don't expose it on the open internet.

**Offer MCP over Tailscale** is off by default. Start private Tailscale Serve
and enable the switch to use the displayed HTTPS address followed by `/mcp`.
VoiceStudio admits this node's MagicDNS name while its Serve share is active
and removes its temporary entries when you stop sharing. A background share
is detected again at startup. Use private HTTPS and restrict access to
trusted devices. Never publish MCP through Funnel. VoiceStudio skips
automatic registration if it detects Funnel on that hostname.

If VoiceStudio cannot read Tailscale status, enabling MCP leaves your
previous choices intact. Retry once Tailscale responds. You can still turn
MCP off. Stopping VoiceStudio's background share leaves private foreground
sessions started outside VoiceStudio under their original owner's control.

If you previously set `OMNIVOICE_MCP_OVER_TAILSCALE=1`, it remains the
default until you save a Tailscale choice. The switch also recognizes an
active Serve address already allowed by `OMNIVOICE_MCP_ALLOWED_HOSTS`.
Turning it off blocks MCP requests to `.ts.net` hosts and leaves the file
intact. You can remove the old MagicDNS entries after enabling the switch.

For remote clients, configure `OMNIVOICE_API_KEY` and
[`OMNIVOICE_MCP_REQUIRE_API_KEY=1`](#require-a-bearer-key-for-remote-mounted-mcp),
then send the key as a Bearer header. Sharing alone does not require that key.

### stdio (clients that only speak stdio)

Use the bundled shim — it proxies stdio ↔ the mounted HTTP endpoint. Drop
this into your client's MCP config (`docs/mcp.json` is a template):

```json
{
  "mcpServers": {
    "omnivoice": {
      "command": "python",
      "args": ["-m", "backend.mcp_shim"],
      "cwd": "/path/to/VoiceStudio",
      "env": { "OMNIVOICE_PORT": "3900", "OMNIVOICE_CLIENT_ID": "claude-code" }
    }
  }
}
```

For a backend elsewhere, set `OMNIVOICE_HOST` (and `OMNIVOICE_PORT`), or
`OMNIVOICE_URL` with the full base URL when it uses https or a reverse-proxy
path prefix (e.g. `https://gpu-box/voicestudio`). Set `OMNIVOICE_API_KEY` when
that backend requires an [API key](api-auth.md); the shim sends it as a Bearer
token, and refuses to start if that would send it over plain http to another
host. The shim
needs a VoiceStudio source checkout (it runs with that checkout's Python
environment, e.g. `uv run python -m backend.mcp_shim`).

The shim forwards `OMNIVOICE_CLIENT_ID` as the `X-OmniVoice-Client-Id` header,
so the per-agent voice binding works the same as the HTTP path. It waits for
the backend to be up, relays JSON-RPC, and exits cleanly when the client
closes.

The direct local stdio server is `uv run python -m backend.mcp_server`. Its MCP
configuration uses `backend.mcp_server` in `args` and speaks stdio directly;
confirmed stdio sessions retain local operator access and may use the configured
backend key. The `backend.mcp_shim` configuration above forwards to HTTP and
retains HTTP authentication requirements.

## Hermes: speak every reply

Hermes can read replies aloud through VoiceStudio's [speech API](agentic-voice.md).
This works independently of MCP and its per-agent voice settings.

1. Keep VoiceStudio running with a speech engine set up and a saved voice.
   `tts-1` below uses the engine that is active in the app.
2. In **Edit voice profile**, click **Copy voice ID**. Alternatively, open
   [the local voice list](http://localhost:3900/v1/audio/voices), find your
   profile by name and copy its `voice_id`. Skip entries marked `openai_alias`.
3. Merge this block into `~/.hermes/config.yaml`, replacing the voice ID.
   If you set `OMNIVOICE_PORT`, replace 3900 in the voice list URL and `base_url` with that port.

```yaml
tts:
  provider: "openai"
  openai:
    model: "tts-1"
    voice: "<your VoiceStudio voice id>"
    base_url: "http://localhost:3900/v1"
    api_key: "not-needed-locally"
```

[Hermes](https://hermesagent.com/docs/user-guide/features/tts) checks for
credentials when it prepares speech, even with a local URL. Keep the
placeholder for VoiceStudio's default local settings. It keeps Hermes from
using an OpenAI key from your environment. If you set `OMNIVOICE_API_KEY`
in VoiceStudio, use that key instead.

Restart Hermes. In the [CLI](https://hermesagent.com/docs/user-guide/features/voice-mode),
run `/voice tts` to toggle playback. In Hermes Desktop, turn on **Read replies
aloud** in the composer. Send a short message to check the voice.

## Claude Code: speak the final reply

A [Stop hook](https://code.claude.com/docs/en/hooks#stop) can read the final
assistant message after each turn, including any code and sensitive text in
that message. It sends the message to your local VoiceStudio instance. Use
headphones if others are nearby. No MCP connection is required.

Keep VoiceStudio running with a speech engine set up; the script (`tts-1`) uses
the engine that is active in the app. Install Python 3 and put
`ffplay` on your PATH. Save the following as `~/.claude/speak.py` and replace
the [voice ID](#hermes-speak-every-reply). The script uses only Python's
standard library. It shares a lock file beside the script across sessions so
one reply finishes playing before the next starts. The file holds no text
or audio. If VoiceStudio uses a custom port, set `OMNIVOICE_PORT` in the
environment that launches Claude Code.

```python
import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import wave
from contextlib import closing
from pathlib import Path

text = (json.load(sys.stdin.buffer).get("last_assistant_message") or "").strip()
if not text:
    sys.exit(0)

headers = {"Content-Type": "application/json"}
if os.environ.get("OMNIVOICE_API_KEY"):
    headers["Authorization"] = "Bearer " + os.environ["OMNIVOICE_API_KEY"]

def speak(chunk):
    body = json.dumps({
        "model": "tts-1", "voice": "<your VoiceStudio voice id>",
        "input": chunk, "response_format": "wav"
    })
    # Allow for model loading, queueing and synthesis. Never follow redirects.
    with closing(http.client.HTTPConnection("127.0.0.1", int(os.getenv("OMNIVOICE_PORT") or 3900), timeout=7200)) as client:
        client.request("POST", "/v1/audio/speech", body, headers)
        response = client.getresponse()
        if response.status != 200:
            detail = response.read(2000).decode("utf-8", "replace")
            raise RuntimeError(f"VoiceStudio HTTP {response.status}: {detail}")
        audio = response.read()
    with wave.open(io.BytesIO(audio), "rb") as wav:
        duration = wav.getnframes() / wav.getframerate()
    subprocess.run(
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-i", "pipe:0"],
        input=audio, timeout=duration + 30, check=True
    )

# SQLite releases the lock even if the hook process exits unexpectedly.
with closing(sqlite3.connect(Path(__file__).with_suffix(".lock"), timeout=7200)) as lock:
    lock.execute("BEGIN IMMEDIATE")
    while text:
        end = min(len(text), 4096)
        if end < len(text):
            space = text.rfind(" ", 2048, end + 1)
            if space != -1:
                end = space
        speak(text[:end])
        text = text[end:].lstrip()
```

Merge this entry into `~/.claude/settings.json`. Use the absolute path to the
script. On Windows you can use `py -3` in place of `python3` and forward
slashes in the path, for example `C:/Users/you/.claude/speak.py`. Restart
Claude Code, check `/hooks` and ask for a one-sentence reply. The hook runs
[in the background](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background)
so you can keep working. Remove the hook to turn playback off.

```json
{
  "hooks": {
    "Stop": [{
      "hooks": [{
        "type": "command",
        "command": "python3 -I \"/absolute/path/to/.claude/speak.py\"",
        "async": true,
        "timeout": 14400
      }]
    }]
  }
}
```

## Per-agent voices

Each agent identifies itself with a **client id**. Bind a client id to a voice
profile so different agents speak differently — "Claude Code in Morgan, Cursor
in Scarlett". Voice resolution precedence on every `generate_speech` call:

1. an explicit `profile_id` argument, else
2. the calling agent's binding, else
3. VoiceStudio's default voice.

Manage bindings over the loopback REST API (the Settings UI uses these):

```bash
# list
curl localhost:3900/api/mcp/bindings
# bind claude-code → a voice profile
curl -X PUT localhost:3900/api/mcp/bindings \
  -H 'Content-Type: application/json' \
  -d '{"client_id":"claude-code","label":"Claude Code","profile_id":"<voice-profile-id>"}'
# remove
curl -X DELETE localhost:3900/api/mcp/bindings/claude-code
```

Prefer a [consent-verified](../docs/competitive-analysis.md) voice profile for
any agent that speaks as you.

## How tools reach the backend

The mounted `/mcp` tools call VoiceStudio's API in-process, independently of
its bind host and port. An HTTP caller keeps its actual peer, destination origin
and recognized credentials, so consumer authentication, trusted-network rules
and cookie CSRF checks apply to the delegated call too. The bridge does not grant
HTTP callers local administrator rights. A confirmed stdio session remains a
local operator. An unconfigured server retains its documented anonymous
consumption policy; an unconfigured desktop does not grant remote consumers
implicit loopback access.

A standalone `python -m backend.mcp_server` calls the backend over HTTP at
`OMNIVOICE_BIND_HOST` and `OMNIVOICE_PORT`. Set `OMNIVOICE_API_URL` only to send
tool calls somewhere else, such as a reverse proxy. HTTP/SSE callers forward
their own recognized API-key, administrator-session and PIN credentials, never
the MCP process's configured operator key. Only a confirmed local stdio session
may use that configured key. Credentials are forwarded only to HTTPS or
loopback HTTP destinations; redirects are not followed. Unrelated cookies and
headers are not forwarded. A remote or unresolved MCP caller also carries a
reducing-only consumer marker: a separate backend must validate that caller's
credentials rather than lend it the bridge's loopback, trusted-network or Docker
host-loopback identity. If the backend configures both an API key and a share
PIN, delegated requests need both; the API key does not replace the separate
PIN gate. Direct trusted clients and in-process callers whose real
peer is trusted keep their normal access. An explicitly unconfigured server keeps
its normal consumption policy.

Native MCP clients should send `Authorization: Bearer <credential>` for an API
key or administrator session. Legacy `?api_key=` remains a master-key-only query
credential, with the original precedence over cookies; URL credentials can
appear in proxy/access logs, so prefer the header. Browser cookie calls must
carry their existing allowed `Origin` and `X-VoiceStudio-CSRF: 1` proof. The
bridge forwards that proof for the destination to verify; it does not invent
proof or turn an ambient cookie into local administrator access.

## Require a Bearer key for remote mounted MCP

Set `OMNIVOICE_MCP_REQUIRE_API_KEY=1` on the VoiceStudio backend along with
an existing [`OMNIVOICE_API_KEY`](api-auth.md#api-key). The additional gate is
off by default. When on, it checks the Bearer header on every HTTP request to
the mounted MCP transport, including the bare `/mcp` path. A remote request
that reaches the mount gets 503 if no key is configured, or 401 with
`WWW-Authenticate: Bearer` if the Bearer header is absent or not accepted.
The outer API-key gate can reject first, also returning a Bearer challenge
on these opt-in MCP routes. Existing Host, origin and PIN checks can still
reject a request before the mount. PIN, trusted network, cookie and query
credentials do not satisfy the additional MCP gate. A short-lived admin
session is not accepted by it either: this is the existing operator API
key, not an MCP-only credential.

A direct loopback caller using a loopback Host, and the standalone stdio
transport, are unchanged. A remote Host through a loopback proxy still
requires the key. Use authenticated, private HTTPS (for example Tailscale
Serve) and a proxy that preserves and validates the expected Host; do not
rewrite network requests to a loopback Host or expose MCP on the public
internet. The MCP SDK Host checks still apply. The setting does not enable
sharing, alter LAN PIN handling, or grant any tool additional privileges.

## Disabling

Set `OMNIVOICE_MCP_DISABLE=1` to skip mounting `/mcp` entirely.
