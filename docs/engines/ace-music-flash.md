# ACE Music v1 Flash

[ACE Music](https://acemusic.ai) generates original songs or instrumental
tracks in the desktop app. It runs locally under VoiceStudio’s backend.
The tool has no voice cloning, audio upload or cover controls.

The editor scrolls independently. Duration, Advanced and Generate stay at the bottom of the workspace, with the latest take above them.

## First track

1. Choose **Make Music** from Home or the Music menu. Read **Model terms**, then choose **Install**.
   Review the licence dialog. If prompted, choose Install again after accepting.
2. Choose Jazz, Synthwave, Ambient or Soul to load a prompt, then edit it.
   Click the selected preset again to restore your previous custom prompt.
   The tempo is a suggestion to the model. On wide screens the description and lyrics
   sit side by side. Narrow windows put lyrics below the description.
   For an instrumental, include “instrumental” and leave the lyrics blank.
   For vocals, describe the singer and add your own lines. Use the buttons to insert section tags such as
   `[Verse]` and `[Chorus]`. Both fields together allow 4,096 characters.
3. Set a target duration from 1 to 600 seconds. Open **Advanced** to reuse a seed or enable ABC.
   Leave the seed blank for a new variation. The ABC option asks
   the model to plan a score internally before rendering.
4. Choose **Generate**. Play or save the finished stereo 48 kHz WAV.
   Actual duration can vary. The take is also saved in local history.

## Shape a song

Open **Direction** for genre, mood, instruments, BPM, key and language.
Open **Singer** for personality, age, vocal range, style, gender and accent.
These optional instructions count toward the 4,096-character limit along with
the description and lyrics. For example, try a playful alto with a warm,
breathy delivery. The engine interprets these requests. It does not measure
a singer’s age or guarantee the same voice on another take.

**Cover & details** lets you name the song, choose a cover color, credit an
artist and enter an album, year or playlist. These fields stay out of the
render prompt. Give tracks the same album or playlist name to group them.

## Music gallery

Open **Music → Gallery** to play, star or save songs created on this backend.
Search by title, lyrics, artist, prompt or vocal direction. Choose a collection,
filter favorites, sort alphabetically or switch between covers and a list.
The bottom player follows the filtered order. Playing audio continues in
the global player when you leave the gallery.

Choose **Lyrics** in the player to read or export the lyrics alongside the
library. For a song without saved lyrics, paste the words or choose **Transcribe**
to draft them using the configured speech-to-text engine. If the model is
missing, choose **Install speech-to-text model**. The notification bell shows
progress and lets you cancel or retry even after you leave Gallery. When
installation finishes, choose **Transcribe**. Singing can be hard
to recognize. Review the text before choosing **Save**. Drafts stay in memory
while the gallery is mounted. Saving attaches text without changing the audio.

New WAVs store the submitted lyrics, including section markers, in an ID3
lyrics tag. The library reads its saved lyrics first and checks the WAV if
they are missing. Saving reviewed lyrics or editing credits updates both.
The embedded VoiceStudio field includes the prompt, model, seed, settings,
credits and musical and vocal direction. The cover is a record illustration
using the selected color. Anyone who receives the original file can read its tags.

Edits to older tracks stay in the library and tagged exports. Their original
files remain unchanged because older playback links lack access controls.
If tagging a WAV export fails, Save delivers audio without the tags.
Before rolling back to an older server, move tagged music files out of its
output folder. Older servers serve files from that directory without credentials.
Remote music generation, playback of new music WAVs and music exports require the same
credentials as the library. If writing history fails, the result can still
be exported from Make Music. Clearing history also removes these recovery files.
If the recovery file cannot be created either, Make Music offers the original
WAV only. It can contain private tags. Keep that copy private.

Use **Save as…** in Make Music or Gallery to export WAV, MP3, FLAC or M4A.
The last three require FFmpeg. For a private copy, select **Strip lyrics and
all song metadata** before saving. This leaves the library original intact.
The sung words remain audible. The option applies only to that audio export.

**Details** opens a side panel with the prompt, seed and related takes.
The pencil edits credits. **More actions** contains JSON export and deletion.
On narrow screens, close the panel to see the grid again.
**Singer** lets you reuse just the vocal direction in the current draft.
**Make Music** in the panel restores
the full draft including seed. Clear the seed for a fresh variation. **Undo**
returns to the previous draft. Reusing settings does not start a render.

Earlier tracks keep their original prompts. Lyrics and singer settings that
were never recorded cannot be recovered from those prompts.

The list includes older tracks still in local history. Star tracks to protect them
from automatic history pruning. Clearing history also clears the gallery.

## Switching tabs

You can leave Music while a track renders. Open **Notifications** to check
the install or active generation, cancel a render or return to **Make Music**. Return to see your draft, settings and finished audio, or
choose **Cancel** to stop the render. Sound Effects, A/B Voice Comparison
and Convert also keep running across tab changes. Keep the app open until
the job finishes. Drafts and running jobs live in the current window.

## Runtime

The optional installer uses Python 3.12 in a separate environment. Apple
Silicon uses the 4-bit MLX language model and MLX audio workers (about
7.8 GB of weights). Intel Macs lack a compatible PyTorch build.
On an NVIDIA or AMD GPU with an accelerated PyTorch build the released
weights (about 12.5 GB, including the 4-bit language model) run on PyTorch:
the captured-graph runtime loads that INT4 language model directly, and the
DiT and audio decoder are its audio workers. On Linux with an AMD GPU the
installer takes the ROCm build of PyTorch. On a small GPU the audio stage
runs in low-VRAM mode: the DiT and decoder take turns on the card and the
text encoders wait in their file mapping, so an 8 GB card is enough. CPU-only
hosts — and hosts whose PyTorch has no Triton — use the BF16 Transformers
language model on PyTorch, which is much slower. If the captured-graph
runtime fails, VoiceStudio retries the song on that baseline and logs why. Allow extra space for
dependencies and temporary files.

The size beside the model name covers weights only. A fresh installation
checks for 18 GiB free on Apple Silicon or 28 GiB elsewhere, including
5 GiB of headroom. On Linux with an AMD GPU the installer needs more room
for the ROCm PyTorch wheel: about 54 GiB, also when repairing an existing
install, which stays in place until its replacement works. If space runs short,
the warning shows the additional space needed. Choose **Open Storage**, free
space on the drive holding VoiceStudio’s data, then return to ACE Music and
choose **Retry**.

VoiceStudio starts the language model and audio stages in sequence.
It skips the optional speculative drafter. Generation runs offline.
No separate ACE server, account or API key is required.

The desktop backend exposes `GET /api/music/status` and
`POST /api/music/generate`. The latter accepts `prompt`, optional `lyrics`,
`seed`, `duration`, `score`, `direction`, `credits` and `parent` (original track ID).
It returns a local audio URL, ID, seed and duration. History exposes the
saved settings under `music`. Administrators can replace credits with
`PUT /api/music/tracks/{track_id}/credits`. Agents connected to the mounted
[MCP server](../mcp.md) can generate songs with the `generate_music` tool,
which calls the same route and returns the WAV in the configured output mode.

## Terms and upstream

Review the [Community License and acceptable use policy](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/24af681c6be59f85cca8213a898de2e0b854ea04/LICENSE)
before use, including restrictions on training, hosting and commercial use.
The [upstream software](https://github.com/ACE-Music/ACE-Music-V1-Flash/tree/929bfb7546387d5b4a5ef3135612af0c768a3977)
has a separate Apache 2.0 licence. VoiceStudio does not bundle the model weights.

## Extend and remix

Open a track's **Details** panel in Gallery. **Extend track** keeps its original
audio and joins a freshly generated section with a half-second crossfade. Edit
the description or lyrics for the new section and choose its added duration.
Extended tracks are limited to 600 seconds. The new section is generated from
the instructions; the model does not infer a musical continuation from the
original waveform. Automatic history cleanup defers eviction of a source
track while its extension is running.

New tracks generated with the **ABC** option retain the generated notation when
the score can be recovered. If the notation is unavailable, the finished audio
is still saved.
**Remix track** uses that notation as the score for a new performance. Change
the musical direction or singer and generate with a fresh seed. This control
is available when a saved score exists. Both operations create separate takes
in Gallery.
