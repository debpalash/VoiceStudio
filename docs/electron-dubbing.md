# Electron dubbing workspace

![Dubbing workspace with the Spanish preview and editable transcript](screenshot-dub.png)

[Compact laptop layout](dubbing/workspace-laptop.webp)

## Check generated dialogue

In the timing panel, expand **Advanced** and enable **Retake mismatched lines once**.
Freshly synthesized lines run individually through the [local speech checks](audio-quality.md#check-a-generated-take)
before mastering. Automatic casts are checked against the assigned speaker’s shared
reference, including comparisons against available references among the first
32 source speakers. The
first take keeps its line-specific reference. A mismatched line gets one retry
with the assigned speaker’s shared reference. Explicit source slices and manually
bound reference clips retain their chosen identity. Only lines with a voice
reference can be retried. A retry cannot introduce or worsen slot overflow.
If you change a cue’s duration before resuming a checked render, VoiceStudio
reviews a fresh take for that window. Reused audio stays unchanged and does
not count toward the completion score. Checking can increase render time.

## Start a dub

Open **Dubbing**. The title bar shows the current project beside the page name.
Select the project name (**Switch project**) to drop down the saved dubbing projects:
save the current one, search, open or delete. Choose a project and confirm to return to
its editor; the dropdown closes and focus returns to the project name. The setup sidebar
holds only project setup. **+ New project**
opens a clean import workspace. **Projects → Start creating → Dubbing** asks the same
question when a dub is open, while **Dubbing** in the sidebar returns to it.
On narrow windows, title bar actions show as icons.
If a dub is open, choose **Save and start new** to keep it in the project list,
or **Start without saving** to discard the current draft. If you leave Dubbing
during the save, the project still saves and the draft remains available.

Drop a recording into the main workspace, choose **Original SRT** or **Translated SRT**
for subtitles, or expand **Use link** to import a video URL. **See dubbing in
action** opens the original and dubbed demo players. The file wizard shows the
choices relevant to the material and waits for **Prepare project** before doing
any processing.

A URL project displays the video title after download. Turn on **Download
available captions** under the link options to try the published subtitles.
During longer imports the progress indicator switches from the video transfer to
**Downloading captions…** while subtitle files arrive. VoiceStudio uses the
selected or reported spoken language, or an identifiable
original track. When several languages are available and the original is
ambiguous, it transcribes the audio locally.

Once the source is ready, the picture and transcript share the editor. Drag
their divider to give either pane more room. The waveform spans both panes.
On a smaller screen, **Project setup** opens the source, language and cast
controls. **Next** below the picture opens the next incomplete step. In Project setup,
use **Skip to audio generation** when the source, target text and voices are
ready, or **Next: Generate audio** below the picture: both open the generation
review, and nothing is generated until you confirm there. If generation cannot
start, a message says why. After the current audio is generated, use **Skip to
export** to open the export controls. Neither shortcut skips an unfinished
requirement.

On wide screens, choose **Layout → Review** to show the optional review pane.
It starts hidden and the app remembers your choice. Install missing Argos
language pairs from the translation panel and check progress in Notifications.

The Transcript toolbar is one row. Type a cue number in the field beside the
title and press Enter to jump to it. The search icon (or Ctrl+F, Command+F on
macOS) opens the transcript search in a slim row above the cue list; Enter and
Shift+Enter move between matches, and Escape or the icon closes and clears it.
A modal editor keeps its keyboard focus while it is open. In a narrow pane the
title and button labels give way to icons. Undo and redo are icon buttons;
**Paste Translation** and **Glossary** open from the **More actions** menu, which
stays lit while either panel is open. While the panels are docked the checked-lines
count shows in the Review panel only. The translator picker and
**Translate** float in the transcript's bottom-right corner, above any action
footer, so they stay in reach while you scroll; the picker opens upward.

Select a cue to seek to its position. Open its options to change timing, speaker,
voice, volume, speed or direction, or to audition the line. On a wide screen the
controls open in the row. A narrow window opens a panel with the cue text and
time. The voice menu supports search and keyboard selection inside that panel.
Escape closes the panel and returns keyboard focus to its cue.

The generation plan shows which takes need recording. With OmniVoice, whether
downloaded by the app or chosen from a local folder, editing one line can reuse
the other saved takes on macOS, Windows and Linux, and a dub that was interrupted
keeps its finished lines. VoxCPM2, Qwen3-TTS, CosyVoice and IndexTTS 2.5 do the same
once installed from Model Catalogue. If the model files cannot be verified or have changed,
every line is spoken again. After
changing the project's **Speed** or **Style**, **Regenerate changed** includes
cues that inherit that setting. Changing **Steps** or **CFG** queues the spoken
lines for new takes. Older takes recorded without an effective speed refresh
on their first incremental render.

After generation, play the selected language in **Preview** and choose **Export**. Native
MP4 exports use three-letter audio language tags so media players can identify
the tracks.
**Verify** checks the mix shown in Preview. If the mix changes during the check,
open the latest preview and run **Verify** again.

## Reproduce the live verification

Use a fresh project, a working video downloader, an installed English-to-Spanish
translator and a configured local TTS engine. The public videos and upstream
caption offerings may change.

| Source | Exercise | Check |
| --- | --- | --- |
| [Me at the zoo](https://www.youtube.com/watch?v=jNQXAC9IVRw) | Import through **Use link** with captions enabled and the spoken language on Auto. Translate to Spanish, review the word for elephant trunks, generate, play and save the MP4. | With ambiguous English and German captions the project should transcribe English. Listen to each exported cue, including the last one. Compare the track against the target script using the quality check. |
| [AWS for the Haters in 100 Seconds](https://www.youtube.com/watch?v=ZzI9JE0i6Lc) | Import with captions enabled, translate, narrow the window and open a cue. Edit the line, close with Escape and reload. | The original English captions populate the timeline. Check focus returns to the cue and the edited text survives reload. |
| Exported Spanish SRT | Import subtitles alone, select Spanish as their target language, assign a saved voice and prepare a natural script. Compare the script to its cues, export the script, generate and reopen the saved project. | The assembled speech plays without a source video. Voice and timing are accessible in the compact cue panel. |
| Four-cue video with original audio and a Spanish dub rendered with the verified local OmniVoice checkpoint | Change one cue, leaving the other generation inputs as they were. Reopen the plan, generate again and export a video with both audio tracks. | The plan shows one new take and three reused. Inspect the MP4 with `ffprobe -v error -show_streams output.mp4` and confirm the original audio and a second track tagged `spa`. |

For the live Electron smoke, start a backend using an isolated
`OMNIVOICE_DATA_DIR` and `OMNIVOICE_PORT` with models already configured. In
`electron/`, build with `bun run build` and start the renderer with
`bunx --no-install vite --config tests/renderer-smoke.vite.config.mjs`
using the same backend port. Set `VOICESTUDIO_UI_URL` to the printed renderer
origin, then run `node tests/dub-live-youtube.mjs` with those three variables.
The test uses a fresh Electron profile and chooses a temporary export destination.
The smoke uses FFprobe from `PATH` to check the exported Spanish audio track.
Set `VOICESTUDIO_QA_FFPROBE` to use another installed FFprobe executable.
Set `VOICESTUDIO_KEEP_SMOKE_ARTIFACTS=1` to keep the MP4 under the printed
directory name in the configured temp folder.

## Prepare media and subtitles before starting

Opening a saved dub asks before replacing the draft and warns when selected media
or subtitles are waiting to be prepared.
In translation review, editing a cue fills in the active language and preserves
the original text and other translations. An intentionally cleared translation
stays empty when you switch languages and return.
Batch generation keeps that cue silent when it reuses the translation.
If a translator returns an empty result for a spoken cue, review or retry that
cue before reusing the translation.

Local-file preparation offers **Keep music and ambience**, initially on (as
before) and remembered for later uploads. Choosing voice only skips both Demucs
and its HQ stereo extraction;
the dub replaces the original voice without a background bed. API callers that
omit `separate_background` keep the existing separation default. Cache identity
includes the separation choice so stems cannot leak between modes. URL ingest
keeps its existing behavior. Existing prepared projects are not reprocessed.

### External audio separation for API clients

On `POST /dub/upload`, set `external_stems=true` to skip Demucs and keep the
44.1 kHz stereo `audio_hq.wav` extract alongside the 16 kHz mono `audio.wav`.
If HQ extraction fails, preparation logs the failure and retains `audio.wav`.
After the upload task reports `ready`, run your separator on that extract and
write its WAV output into the job directory. Attach the vocals and optional
background with `POST /dub/stems/{job_id}` before transcription or rendering.

The route requires administrator access. Send the bare filenames in `vocals`
and `no_vocals`. Both WAVs must resolve inside the job directory and match the
source duration to within one second. A rejected attachment leaves the current
audio available. With vocals only, rendering uses the existing speech-only
export behavior. VoiceStudio keeps the attached files with the job and leaves
them out of the shared preparation cache.

### Forking a prepared job for API clients

`POST /dub/fork/{job_id}` with `{"job_id": "<new id>"}` creates a second job
over the same prepared media, for example to render the same video in another
voice. Nothing is uploaded, extracted or separated again. The new job shares
the source's video, audio and stems and starts with no transcript, voice
references or renders of its own; the source job is not changed. The new id
uses letters, digits, hyphens and underscores, up to 64 characters.

The route requires administrator access and a source that has finished
preparing and still has its media; a subtitle-only job has none and is refused.
A new id is in use (409) while its directory exists, or while an upload, a fork
or a delete of that id is still running. Media in the source's directory are
hard-linked into the new one, so the fork takes almost no extra disk space and
each job keeps its files when the other is deleted; the thumbnail is copied.
Where the volume cannot hard-link, the files are copied and the reason is
logged. Deleting the new job, or clearing history, while it is being created
cancels it: the fork stops at its next file and removes what it made. The
delete leaves that directory to the fork, so a directory is never removed under
a running fork, and a job that takes the id afterwards is left alone. Because
linked files are shared, a client that changes a stem later must replace the
file (write a new one, then rename it over the old) and never rewrite it in
place. A fork is not added to the shared preparation cache.

### Guided preparation

The source card guides local preparation through file selection, SRT choice,
source and target languages, optional background separation, script style,
and a final summary. Selecting files does not start ASR, separation or TTS.
SRTs are validated before media upload. Failed/rejected preparation retains the
selected files and current question in the same window; a confirmed handoff or
Clear consumes them. A reload requires selecting local files again.

An SRT declared in the target language skips ASR and translation. Its text is
registered under that target without changing the separately chosen spoken
language. Source-language SRT skips ASR and requires target text before voice
generation. Voice choice is deferred until after material import. Subtitle-only
imports use the same choices without media extraction or separation; a saved
voice is needed to generate speech because subtitles contain no voice reference.

### Clone from an original and a translated SRT

From **Voice cloning**, choose **Dubbing** to open the subtitle workspace. Select the
original recording, choose the source and target languages, and use the two
separate **Original SRT** and **Translated SRT** file inputs. With a recording,
either subtitle file can be selected first. A translated SRT by itself is
also supported and skips translation; a pair needs a recording.
If you choose the wrong field for a subtitle-only project, clear the pending
file and select it in the correct field before preparing the project.
Use one translated cue per source cue, in the same order with overlapping
timestamps. Within each file, keep cues in time order without overlaps. Cue numbers can skip values in numbered, blank-separated SRT blocks.
Review both filenames before preparing the project. If you reload after media
preparation, reselect both SRTs to continue with the existing recording.

For source subtitles, VoiceStudio cuts a reference from the original audio
for each eligible line (3–15 seconds). Other lines can borrow the speaker's
best clip. Paired SRTs start with every cue assigned to **Speaker 1**. Check
the speaker assignments before using those clips. Target-only imports keep
existing references and do not extract new clips. Choose a saved voice in
the editor if the reference is missing or belongs to someone else. You can edit a line, audition it and regenerate it
individually. Once the language has a dubbed track, each line’s **Regenerate
this segment…** button renders that line and keeps the take; the headphones
audition is not saved, and **Play generated audio** replays a saved take. Open the line’s **More** menu and choose **Choose take for clip export** to
audition and select a recording, or save a single one as a WAV file with its
**Save as…** button. Each cue and language keeps up to four recent takes
plus your selection. The choice survives reopening the project. Choose **Follow latest
render** to export the line’s current render again. **Per-segment clips (.zip)** in
Export downloads the chosen clips together. If a saved selection is damaged or
its recording is missing, ZIP export stops. Reopen the line’s take picker and
choose a recording or **Follow latest render** to resume. Mixed audio and video exports use the
published track.

On the first render, the local engine can take time to load. The API continues
answering health checks while it checks engine availability. Fitting speech to
a shorter subtitle window uses FFmpeg from Settings → Audio tools.

The five indicators now follow material → target text → voice/script → audio →
listen/save. A chosen natural-script preference is saved but consolidation is an
explicit operation after target text is ready. The target language and dialect sit
open in the inspector's Text pane; the translator, its quality and its refinement
chips are at the top of the translator picker beside the Translate button; the voice
assignment board is in the Cast pane.
Settings → Review mode adds a dismissible note above the transcript when a dub
finishes, naming lines that run over their time. Transcription and translation get
no banner: their next step is already the Translate button or the Audio step's Generate.

Before generation, an inline plan checks saved takes without synthesizing speech
and displays new/reused counts. The primary action distinguishes Generate,
Continue and Assemble saved audio. After a current full track is published,
Listen and Save replace the generation prompt. Projects generated before these
completion records count their audio as current while every spoken line has a
saved take and the incremental check reports no changed line, so they open ready
to save without another assembly pass. Saved tracks and cue auditions remain
playable when the speech engine is unavailable. A cue without a saved take
needs a ready speech engine. Continuous live TTS preview is a separate opt-in
control. Forced regeneration retains its scope-confirmation dialog. A backend
without the plan route still generates without the counts.
Editing the draft closes an open review for selected cues so stale cue IDs
cannot be submitted.

Background playback/export is disabled for subtitle-only projects and for projects
that explicitly skipped separation, even if a legacy export setting requests it.
New imports initialize export background consistently and exclude the original
voice track by default. Legacy projects with unknown separation keep their prior
behavior. Native Save opens a destination dialog; Cancel does not complete export.
An optional “I have listened” marker is tied to the audio revision and is never
required for saving. Narration timing warnings prioritize larger delays and
recommend listening to the assembled result rather than automatic regeneration.

Subtitle-only speech and consolidated narration use fixed SRT windows. Each clip
starts at its cue/block onset and finishes by its original end, without borrowing
the next gap, overlapping the next block, or accumulating drift. Audio that is too
long is fitted with pitch-preserving time compression; rates above 1.5× are shown
as quality warnings so the user can shorten the text and regenerate only that
block. Short speech leaves silence at the end of its window.


![Bundled original and dubbed samples in the default dark theme.](media/electron/dubbing.png)

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

The idle workspace includes an original/dubbed demo comparison with compact
player controls. Sync playheads aligns positions without starting both videos.
Sample transcript edits are retained per language while the demo is mounted;
they do not regenerate the prerecorded audio. Edit on the dubbed card imports
that sample video into the normal upload/transcription and editing workflow.

Open Dub from the cloning sidebar or command search. Upload or drop audio/video, or explicitly submit a video URL;
preparation completes before transcription starts. The editor shows source text,
editable translated text, and per-segment voice/timing controls. Translation uses
the selected Settings > Models > Translation provider. Choose a target language,
translate, review the text, then generate. Completed tracks can be previewed and
exported through the native save dialog.

The import card can clear a pasted URL and its cookie attachment before ingest.
A loaded source shows as one file row: its name (full name on hover), length and
size, and a **File actions** menu with Change file, Use link and Remove video
(Remove audio for audio sources). While it is preparing, the main pane previews
the file and shows the current stage. Spoken language (Auto by default) and the
speaker count sit directly under it, with Import .srt as a secondary action.
Remove returns to the import card, with its file and URL options, discarding the transcript and edit
history while retaining production settings. It stays available after an
interrupted or failed run, and asks for confirmation when transcript edits or
segments would be discarded.

Segment rows scan as compact source/translation pairs: speaker, voice, fit state,
selection and timestamp stay visible, while row actions reveal on hover or keyboard
focus. Inset hairline separators preserve the reading rhythm; source text and metadata
stay dimmed until the row is active, while the translation remains the visual lead.
Clicking a translation turns only that row into a growing editor. Advanced
voice and timing controls remain folded behind the speaker header, which also
moves the line to another speaker or a **New speaker**; **Set speaker...** in the
selection bar does the same for several lines. A line that followed its old
speaker's voice takes the new speaker's voice, while a voice picked for that line
stays. See the [multi-speaker walkthrough](dubbing/multi-speaker-guide.md). When a workspace
also opens local controls, constrained or scaled windows automatically use the main
navigation rail so the transcript keeps the available width; expanding it remains an
explicit temporary override.
When several targets are selected, the language picker beside the Transcript title
switches the
active language in one click while preserving every target for Translate All and
Generate. Persisted provider error pages are discarded and restored to the source
dialogue with a retryable error state. Restored errors stay attached to the affected
language, preserving its warning badge and issue-navigation stop when switching targets.

The transcript toolbar counts flagged segments and offers Previous issue / Next
issue controls. They wrap through tight-fit and overlong lines, translation errors
or Fast fallbacks, generated-audio overflows, and QC verification flags in transcript
order. Each jump selects and scrolls to the row, including rows outside the visible
part of a long transcript. Keyboard focus stays on the control so Enter or Space
can continue the review. Translation-error badges and navigation use the active
language's saved failures, so a successful translation into another language does
not hide them. Pasted replacements and edits to saved translations clear that
language's error while keeping failures in other languages. The count follows
edits and the active transcript; zero means no recorded flags, not that ungenerated
speech has been verified. Navigation is disabled while a job is running or awaiting
recovery.

Long projects virtualize transcript rows, so only the visible editors are mounted.
The transcript toolbar stays above that scroll container, and both transcript
views share it, so jumping to a line works the same in either. Expanded rows, resized inline notices and dismissed errors
retain their correct virtualized positions.

The folder beside the project's name in the title bar (**Switch project**) opens the saved dub projects, newest first, and the name itself opens that project's save and Create Story actions; on windows narrower than 64rem, **Project setup**, beside the page name, opens and closes the controls (wider windows always show them as a panel). Selecting a project and confirming opens it in place (it waits while a dub is running); the Projects workspace remains the place to save, rename and delete.
Video previews are written atomically with MP4 fast-start metadata and are
immutable per generated-track revision. The renderer warms the current target in the
background, reuses one Vidstack player while switching tracks, preserves the playhead
and playing state across Original/Dub changes, and uses byte ranges on subsequent
playback. Extension-derived native MIME hints select Vidstack's native provider
immediately for common MP4, WebM, Ogg, MOV and MKV sources; URL imports use the
backend's normalized MP4 type even when their display name has no extension. The media endpoints
also answer metadata-only `HEAD` requests, including after backend restart, without
reading the source body or starting a preview mux. Local NLLB batches scale with available accelerator memory while
bounding batch multiplied by beam count.

Fresh dub segments use the existing watermark worker before they enter recovery
storage or the published track, keeping API requests responsive while marking runs.
Recovered segments retain their existing mark and are not marked a second time.

The backend remains responsible for separation, ASR, speaker cloning, translation,
TTS, fitting, mixing and export. When the vocals were separated, each line starts on
detected speech and ends after its last spoken sound (#3419): a sigh, breath, footstep
or rustle before a line no longer sets its start, and trailing breaths and silence are
trimmed from its slot. Whispered lines keep the energy-based start. Without separated
vocals, the transcription timestamps are kept. Electron reuses Tauri's speaker binding and
segment generation helpers. A stream close without a terminal event is a failure,
not success. Cancellation aborts the HTTP stream and requests backend task/job
cancellation. Edits, target language, track metadata and task IDs persist locally across reloads.
A generation publishes its track only once it finishes: cancelling it, or importing or
re-transcribing subtitles while it runs, keeps the previous track (the latter asks for a new
generation). Fresh segment speech enters the cache behind segment previews and partial
regeneration only when its track is published, together with its fingerprint; a new track starts
without the previous track's QC marks, and a dub that finishes as cancellation arrives reports
done. If the app or backend stops mid-dub, the segments that had finished are kept as recovery
copies inside that job's folder (one set per track language, at most 1 GiB). The next eligible
generation removes copies older than 7 days; publication or deleting the job removes them too.
The next generation of the same job reuses a copy
only when its text, voice reference audio, engine and effective checkpoint (including
environment overrides, CosyVoice's actual weights directory and local model files), language, steps, guidance, speed, seed, watermark setting, mastering and
effect preset are all identical, and only after the audio verifies; anything else, or any problem
reading the copies, renders the segment normally without an error. Recovery copies never count as
cached speech: previews and partial regeneration still see a segment only after its track is
published. Recovery currently supports in-process OmniVoice and CosyVoice selected
through a local weights directory, when their load-time checkpoint and file snapshot
can be verified. Hub repository names, sidecars and engines without that proof render
normally; a display name or configured folder alone is insufficient.
If different weights load after recovery has begun, the render stops before publication;
retrying renders the new checkpoint without mixing old speech into the track.
Subtitles imported, or a dub published, during transcription replace its result, and
imported cues keep their matched voice references: each transcription writes its references to
its own folder.
Interrupted preparation/generation offers Resume, which reads the existing task
and replays its stream; generation is never resubmitted just because the UI reloaded.
Interrupted or cancelled transcription offers an explicit Retry against the
existing prepared media, without uploading or preparing the source again;
Discard starts over. Retry appears in the recovery banner while a draft keeps
that interrupted or cancelled run; a reopened project whose transcription never
finished shows the same Retry transcription in its empty editor instead. ASR restarts from the
beginning because its backend stream is request-scoped, not a replayable task. Batch language runs and advanced QC controls remain in `electron/PARITY.md`.

Verification: `node electron/tests/dub-smoke.mjs` against the development renderer.
The test mocks backend jobs and never uploads or generates user media. It
generates a 4-second VP9/Opus MP4 with ffmpeg (CI has it) so the video transport and
layout checks run; set `VOICESTUDIO_TEST_VIDEO` to use another local MP4. Without ffmpeg
the video checks are skipped.
These checks establish UI wiring, not a completed real model-backed dubbing run.
`node electron/tests/native-translation-agent-smoke.mjs <agent>` separately launches the packaged
app with isolated data and verifies that the detected CLI returns complete, ordered translations
for real time-budgeted segments without a backend or source checkout. Codex, Claude Code and
OpenCode pass on the current Windows host; Pi remains gated on a host where it is installed.
`uv run python scripts/smoke_dub_url_captions.py` separately verifies the live
public downloader without loading speech models or touching app data. The current
smoke downloaded a browser-safe MP4 and one original-language caption track, then
parsed 165 usable cues.

A disconnected preparation or generation stream retains its existing task for Resume or Cancel. Editing and new jobs remain disabled until that task finishes or cancellation is confirmed; reconnecting never creates a replacement generation. A task already absent from the backend counts as cancelled. A task the backend settled while the stream was down ends with that outcome on Resume and frees the workspace: when the backend process dies mid-task (an out-of-memory kill, a crash), the restarted backend marks the task failed, and its replayed stream ends with that failure instead of stopping without a terminal event. If the backend cannot confirm cancellation, Change file explicitly abandons the unreachable local recovery record so the workspace cannot become permanently blocked.

The setup sidebar is an inspector: below the project guide and the merge-into-sentences
row, an icon tab bar (Source, Text, Cast, Timing, Voice) shows one pane at a
time, with no accordions; an Export pane is added only while there is no preview. Each pane is a flat sheet of small-caps sections and dense
control rows; arrow, Home and End keys move between tabs (reversed in right-to-left
languages). It adapts to its own width: in a very narrow sidebar the tabs and timing
modes show icons alone (their names stay in tooltips and for screen readers), format
tiles fill as many columns as fit, and wrapping rows replace clipped ones. The inspector follows the
guide: when the next step settles on a new one (source, text or voice), its
pane opens, while a running job's temporary step moves nothing. Choosing a guide step
opens its pane; choosing the audio step while audio is next opens the generation review. The Cast tab appears once speakers are known and shows their count;
Timing steps aside while a merged script is in use. Before media is loaded, the main workspace presents the
three actual steps—upload and transcribe, translate, generate—and hides inactive
generation actions.

Import .srt replaces the current segment text and timings after source preparation.
The backend retains voice references only where their timing overlaps the new cues.
A new cue with no retained reference gets its own clip cut from the original
audio (3–15 seconds), and every cue whose speaker has a clip starts with that
speaker's voice from the original audio rather than the default voice.
Malformed, overlapping, or duration-clamped cue counts remain visible in the sidebar.
Timestamp millisecond fields longer than three digits are skipped and counted as
malformed, rather than truncated; one- and two-digit millisecond fields remain accepted.
Failed imports preserve the current edits. Generated track buttons clear on successful
replacement to avoid presenting older audio as the new subtitles' output.
Ruby pronunciation guides in SRT/VTT captions are excluded from the spoken text
in Dub and Stories: `<ruby>read<rt>reed</rt></ruby>` speaks only "read".
Nested annotation containers and fallback parentheses are excluded too; unchanged
Dub subtitle exports retain the original ruby markup. An unclosed annotation
ends at the enclosing ruby or cue boundary, so it cannot hide the next cue.
URL import runs only after clicking Ingest; it uses the backend's existing yt-dlp
pipeline. URL imports (here and in the voice gallery) accept only `http://` and
`https://` links and refuse addresses on this computer or the local network,
including redirects to them. Live streams and upcoming premieres can't be
imported until the recording is available. Voice-gallery clips download the
audio track and cut the clip on this computer. To import from a media server on your own network,
set `OMNIVOICE_ALLOW_PRIVATE_URL_IMPORTS=1` for the backend (for example in
`~/.config/omnivoice/env`) and restart. Uploads accept common audio and video
file types only; a playlist or manifest renamed as a video is refused. Explicit cookies.txt selection is available under URL sign-in options; optional caption downloads are available.

Translation quality uses the existing backend Fast, Autofit and Cinematic modes.
The choice persists in the working draft and saved project (`translateQuality`),
including legacy project imports. New media preserves the user's quality choice.
If the backend reports that no LLM is configured, the UI selects Fast and shows
an inline explanation with a link to LLM settings. It does not silently claim
that Cinematic or Autofit completed. Browser fixtures cover this fallback and
reload persistence; real LLM-backed quality passes remain unverified.

A regional dialect is a prompt instruction, so only an LLM-backed translation
can act on one. A neural machine-translation engine has a single code per
language — NLLB's `por_Latn` is Portuguese with no European variant to select —
so asking it for Portuguese (Portugal) returns whatever its training favoured.
The backend reports whether the dialect was applied, and the workspace shows an
inline explanation beside the translator when it was not, with a link to LLM
settings. The selection is never silently discarded. The notice describes the
last translation, so switching to an LLM-backed engine and translating again
clears it.

Portuguese (Brazil) and Portuguese (Portugal) are separate target choices; both
write the Portuguese track with that dialect, and a plain Portuguese target
means Brazilian. NLLB, Argos and Google write Brazilian Portuguese, so a
Brazilian request counts as applied and a European one shows the notice naming
the variant the engine wrote (`dialect_used` in the response). See
[Supported Languages](languages.md#regional-variants).

Translating is one split control at the end of the Transcript toolbar (the footer below the
transcript keeps only progress, multi-language generation and partial redos): the
**translator picker** on the left names the chosen
translator (with a dot in its accuracy tier's colour; a Transcript pane under 40rem shows just the
icon and dot) and opens downward, and **Translate** on the right runs it. The picker lists every translator as a radio choice: the installed Codex, Claude
Code, OpenCode and Pi CLIs, then the offline, online and LLM engines (Argos, NLLB, Google, DeepL
and others), each with a typical-accuracy bar, tier (Best, Great, Good, Basic) and percentage.
These are rough guides from `dub-translator-rating.ts`, not measurements of the user's text; a
test fails when a backend engine has no rating. Ones not yet installed are shown disabled. The
top of the picker is icon-first: for an engine, Fast, Autofit and Cinematic quality tiles and
refinement chips (Suggest shorter lines, and Auto glossary and Reflect pass for the LLM
provider), which stay open while toggled, beside a gear that opens translation settings. Its
scrollbar shows only while the list scrolls. Choosing a
translator selects it without starting a run; choosing an engine also makes it the app's
translation engine. Dubbing presents Agent and the active Google, Argos, NLLB
or API engine as separate translator choices;
Fast, Autofit and Cinematic remain quality choices for engine translation. The selected agent receives the ordered
dialogue, glossary, dialect and per-segment speech budget as untrusted data, returns a strict
id-preserving translation, and never receives repository or filesystem write access. A script
longer than 20 lines goes to the agent in batches of about 20, each with the four lines before it
(already translated) for continuity, so progress is the lines that are really back: the
translation dock counts them, shows a percentage and the time left at the pace so far, and lists
every line as done, in progress or waiting. Before the first batch returns the bar sweeps rather
than sitting empty, and a note appears only once the agent has printed nothing for 30 seconds.
If a batch fails, Retry with the same agent, language, instructions and glossary sends only the
lines that had not come back; a cancelled run starts again from the first line.
While the dock is on screen the Dubbing footer does not repeat its status and Cancel. Google,
Argos, NLLB and configured API translators run from the same Translate button. Every translate entry point honors the chosen translator. Agent translations use the same reviewable segment fields and, during generation, reuse the
bounded measured-speech loop to rewrite only timing misses before rerendering. Timing-fit provenance
is stored per target language, so every translated track keeps that behavior after language switches
and draft reloads. Cancelling Dubbing also terminates the local agent process tree.

Export options open from the preview's **Export** button as a dropdown, with Play,
the listened check and an Audio only switch for the preview above them; the guide's
Export step opens it too. Without a preview they sit in the inspector's Export pane.
Replacing a project's subtitles with **Import .srt** is explained under the Source
pane's **Advanced** disclosure, which is closed until opened. Formats are icon tiles (file type plus a short name; the full name is
the tile's label and tooltip). Users can select included video
tracks and the default track, background mixing, burned subtitles, dual layout and
karaoke (disabled with dual layout). Audio supports WAV or MP3 with bitrate choice;
SRT/VTT/ASS sidecars and per-language stem/segment ZIPs use the existing backend.
SRT and VTT leave out blank lines inside a cue, because players end the cue there.
**Save plain text** exports the selected transcript as UTF-8 TXT: the complete
ordered nonempty cue text, with line breaks between cues and no timestamps, cue numbers,
headers or subtitle markup added. Before any dub exists, it saves the current
edited transcript; after generation, the selected language uses that track's
stored text just like SRT. No new transcription or speech generation is needed.
Desktop uses native Save As, and the web app downloads the same bytes; canceling
the save leaves the transcript and export choices available for retry.
Paired iOS and Android exports offer the same TXT format for generated tracks.
The archived v0.3.8 Tauri SRT405 report is separate; this does not establish a
legacy fix or a reporter migration retest (#4127).
The backend compresses ZIP exports into a temporary file and sends the download
in chunks, so a long project does not require holding its entire archive in memory.
Each ZIP is built from a snapshot of the files taken when the download starts, so
a regeneration finishing mid-download cannot mix old and new audio.
Each download is explicit and targets the selected language. Export errors retain
all choices for retry. Native save filters match the encoded file format.
Settings -> Performance -> Video export sets how video exports are encoded. The
encoder is software (libx264) by default on every OS; "Hardware when available" is an
opt-in that uses NVENC, Quick Sync, AMF or VideoToolbox when the bundled ffmpeg lists one,
and retries the export with libx264 (logging why) if the hardware encode fails. "Maximum
resolution" (Original, 2160p, 1440p, 1080p, 720p) only ever scales a video down, keeps its
aspect ratio and even dimensions, and re-encodes instead of stream-copying when it applies.
Live previews always use software encoding.
Browser fixtures verify MP3/SRT/TXT downloads, UTF-8 transcript bytes, query options and failed-export retry;
unit tests cover video/package parameters. Real rendered exports, batch presets
and native save dialogs remain unverified or incomplete.

Timing options now match Tauri: Lip sync (the default), Concise, Smart Fit and Stretch Video.
Voice matching offers per-line references or one consistent reference per speaker.
Across the setup sidebar, explanations sit in info tips beside the control they
describe (style instructions, export format, background, burned-in and karaoke subtitles, and the
save destination); warnings and status notes are one line with an icon. Voice
controls are one row per slider, with Reset as an icon in the section header. The
Timing pane is a toolbox: the modes and voice match are icon buttons explained by
their tooltips, and automatic fitting is a switch with an info tip.
Manually selected saved voices use their stored reference recording and transcript
on every segment, including designed voices and clones with style instructions.
A locked voice uses its locked take; legacy instruction-only voices still use
their description and seed without a reference recording.
These choices persist in working drafts and projects and are sent to generation;
existing defaults remain Strict slot and Per line. Interrupted generation retains
its submitted timing strategy. Completed output retains that strategy separately
from current controls, so changing the next render's settings does not change the
export capability of existing audio. Stretch Video output disables incompatible
subtitle burn-in and directs users to sidecar exports instead. Browser fixtures
verify persisted settings, request values and the export guard; actual timing and
voice consistency across a real multi-speaker render remain unverified.

ASR retry browser coverage includes stream interruption, reload with zero automatic
requests and successful explicit retry. Cancel releases recovery only after the
backend acknowledges it. A real mid-ASR disconnect remains unverified.

Spoken-language and speaker-count hints are available in the Source pane's
Advanced section. Automatic detection remains the default. Explicit language hints reach
both local uploads and URL ingest; speaker counts (1?20) reach transcription and
persist through retries, drafts and projects. Browser checks exercise selection,
reload and retry; unit tests inspect both file and URL request bodies. These are
hints to the existing backend, not a guarantee of diarization accuracy.

Cookie exports are selected explicitly for one import, limited to 1 MB and sent
only over HTTPS or the local desktop transport. Selection clears on submission;
contents never enter the persisted dubbing session. Tauri and Electron share size
and transport validation constants/helpers. Browser fixtures verify oversized
rejection, request contents and absence from local storage; the Tauri cookie tests
remain green. No real authenticated website download was performed.

URL Advanced options include downloading available captions through the existing
yt-dlp pipeline. When usable cues are returned, Electron chooses the closest
source-language track, normalizes its timing and opens it directly in the editor.
Missing or malformed tracks fall back to the normal ASR path without another user
decision. The downloader skips automatic translations. Real caption downloads
are verified by the isolated public-URL smoke above. Authenticated sites still
require a user-owned cookies export for native acceptance.

Downloaded WebVTT NOTE comments are excluded as complete blocks. Spoken cue lines beginning with NOTE, NOTEBOOK or WEBVTT remain dialogue; rolling-caption timing remains available for the existing transcript cleanup.

Production overrides expose steps, guidance, speed and global voice direction,
matching the existing Tauri generation request. Defaults remain 16 / 2 / 1 with
no direction. Values persist in drafts and projects; Reset clears only these
overrides. Browser checks verify reload followed by the exact generation values,
including zero guidance. Engine-specific audible effects remain unverified.

Saved Smart Fit override values now survive project import and draft recovery and
reach generation only when Smart Fit is selected. Other timing strategies omit
those parameters. Unit tests cover round-trip preservation and request routing;
the speed limits now have a panel (below).

**Smart Fit speed limits (#2896).** With Smart Fit selected, the Timing section
shows two sliders: *Fastest speed* (`audio_rate_cap`, 1.0 to 2.0, default 1.5) and
*Slowest speed* (`min_audio_rate`, 0.5 to 1.0, default 0.85; 1.0 stops short lines
being slowed to fill their slot). Both are sent as `fit_options`, validated by the
API (out-of-range values return 422), saved with drafts and projects, and leave
the defaults untouched until moved. Changing one re-mixes rendered lines without
re-synthesizing them.

The backend validates `fit_options` before synthesis: `max_audio_only_rate`,
`audio_rate_cap`, and `video_slow_cap` must be finite and at least 1;
`gap_guard_s` must be finite and nonnegative. Invalid overrides return HTTP 422.
Omitted or null values retain the server defaults; a zero gap guard and
`allow_video_retime: false` remain explicit overrides.

Real export verification: `tests/test_smart_fit_export.py` passes all 43 tests
with the installed app-managed FFmpeg/ffprobe explicitly supplied. Its seven
integration cases render synthetic video/audio through retiming and the backend
export endpoint, then probe output durations and fitted subtitle bounds. This
proves those backend export paths with real codecs; it does not prove a complete
Electron upload ? ASR ? multi-speaker synthesis run. The broader targeted export
suite passed 73 tests before the codec paths were supplied (seven skipped then).

Export format, bitrate, track selection, background mixing and subtitle choices now
persist in the working draft and saved project. Legacy Tauri export preferences
populate the panel rather than merely being retained as unused data. Browser
checks verify format/bitrate/background/dual-layout recovery after reload; project
tests verify legacy disabled tracks and background preferences.

Each segment now exposes volume (0?2), optional speed and a direction note within
its existing voice disclosure. Empty speed follows global speed. Segment gain
reaches generation separately from shared TTS fingerprint inputs, matching Tauri;
zero is preserved for muted segments. Browser checks cover edits, reload and
request values; backend audible mixing is not established by these UI fixtures.

Segment rows support insertion, deletion, cursor-aware splitting and merging with
either neighbor. Merge/split uses Tauri's shared attribution bookkeeping, so speaker,
voice, direction, gain and target language survive moving words across a boundary.
Undo and redo retain the latest 50 edit states and reset when a new source, subtitle
file, translation or project becomes the editing baseline. The toolbar and
Cmd/Ctrl shortcuts expose the same operations; Cmd/Ctrl+Z in any other field (glossary,
translation notes, segment Start/End) stays that field's own undo. Unit and browser regressions cover
the full insert/delete/merge/split/undo/redo sequence and merge-to-split attribution.

The transcript has two views, labeled directly below its toolbar: **List view**
edits the lines, and **Timeline view** draws the same lines as a timeline that
runs down the page. Each line is a block as tall as it is long, with its text
inside, its start and end times beside it and its length at the end. A silence
of 0.3 seconds or more shows to scale as a labelled pause, and a line that
starts before the previous one ends carries an overlap warning. Click a block to
select the line and seek the preview; double-click it or press Enter to edit its
text in List view. Drag a block's top or bottom edge to change when the line
starts or ends, or its grip to move the whole line; edits stop at the
neighbouring lines and at the end of the media, and each drag is one undo step.
The source waveform (when available) and the playhead help place each edge.
Cue edits change playback and dubbing timing. With the other Voice match
modes they do not recut previously extracted voice-cloning reference clips;
with **Voice match → Source slice** the next generation cuts the edited range
afresh as that line's reference (see `docs/dub-audio-generation.md`). The chosen view is remembered on
this device.

**Segment timeline** under the preview shows every line on one horizontal
timeline over the source audio's waveform, for a prepared recording. Drag a
line's edges to take in a word its clip missed, drag its middle to move it, and
play a line from its block; zoom in and out or fit the whole recording. The
button beside the review controls shows or hides it, and the choice is
remembered on this device.

Segment checkboxes now enable one bulk edit surface without changing the selected
line. A single operation applies a saved voice, per-segment target
language reset/override, or deletion to the selection and records one undo step.
Select all and Clear keep large transcripts manageable while generation is idle.

The resizable Project setup pane groups source, target and casting. A prepared file appears as a compact source row. Automatic cast matching is the default, so its overrides start folded. Each section keeps its main choice in view and folds the rest under Advanced: the dialect, translation style prompt and Merge into sentences under Dub into, and automatic fitting and Voice match under Timing. An Advanced group starts open when one of its options is already in use. The source row's settings are one line each with an icon (spoken language, SRT language, background); the dub language is shown only in the Dub into step. Voice chips sit in an even two-column grid instead of requiring horizontal scrolling; preset names that open with an emoji show no second icon. How to cast (drag a chip or press Enter on a speaker) is behind the info button beside Voices, and each speaker is one row with its voice picker. Segment rows show the original text only when it differs from the editable text, retaining source comparison after translation without duplicating every unmodified transcript.

Below 40rem of workspace width, Dubbing stacks its controls above the editor with controls limited to 40% of the available height. Both regions retain independent scrolling.

Global speed/quality changes preserve explicit Dubbing production steps, including settings restored from projects. Unset steps continue to follow the backend's current preset.

NLLB resolves explicit FLORES language/script codes, unambiguous ISO-639-3 codes and common short aliases, including Traditional Chinese. Unsupported or script-ambiguous source, target or per-segment languages are rejected before model loading instead of silently translating to English.

### Track lanes

**Tracks** in the Segment timeline's header adds three lanes under the lines,
scrolling and zooming with them. The choice is remembered on this device.

| Lane | What it plays | When it is empty |
| --- | --- | --- |
| Original voice | The voice separated from the source | The source was not separated |
| Dubbed voice | The generated voice track of the previewed (or edited) language, one clip per line | That language has not been generated |
| Background | The separated music and effects | The source was not separated |

Switching Tracks on sounds like the preview did just before: previewing a dub
starts with **Original voice** muted, previewing **Original** starts with
**Dubbed voice** muted, and **Background** is muted when the dub preview leaves
it out. The mix follows a preview switch until you change it.

Once every lane has loaded, the lanes replace the preview's sound and follow its
play, pause, seek and speed. The preview's own mute and volume control stays
yours and applies to all lanes. If a lane that should be heard is unavailable,
the preview keeps playing instead; you can still unmute the other voice to hear
it over the preview. Each lane has mute and solo. This is listening only:
exports are not changed. Click a clip to select its line; double-click it, or
press Enter, to play that line. Arrow keys, Home and End move between clips.

Clips cannot be dragged: a clip is where the rendered speech is, so change a
line's timing on the line track above and regenerate. A dub that retimes the
video has a different length from the source, so its lane and the source lanes
play separately: pick the language or **Original** above the picture.

### Speech integrity and timing

A failed, empty or unreadable speech segment stops generation before a new track
replaces the previous output. When the failure identifies a segment, the notice
shows its row number; select it to jump to that row in the transcript.
Partial regeneration repairs missing or corrupt
segment caches, including missing clips outside the requested changed-line list;
it does not substitute silence and report completion. Auto speaker references
exclude oversized clips when selecting a shared fallback, so short lines reuse a
usable reference from their own speaker.

New segment caches retain the full generated speech in every timing mode. Strict
Slot removes edge silence and fits the complete clip to its original start/end
with pitch-preserving speed adjustment. Very long or short translations can still
sound unnaturally fast or slow; shorten or expand the translation for natural
pacing. Legacy clipped caches require regeneration once, because fitting cannot
recover discarded words. Explicit legacy Trim and Off options retain their
respective clipping and overlap behavior.

Concise and Smart Fit stop on unresolved overflow rather than publishing cut-off
words. Shorten the translation, choose Strict Slot, or allow Stretch Video before
retrying. Camera-cut segmentation uses nearby timed word boundaries when available
and skips cuts inside speech that cannot be assigned safely. This improves phrase
timing; it does not promise phoneme-level lip sync or correct inaccurate source
transcripts automatically.

### Mirror source delivery

**More → Mirror source delivery** writes short delivery words into the Direction
field of segments that have none, based on how the original speaker said each line.
It never touches a direction you typed, and the whole pass is one Undo step.

For every segment it measures the separated vocals (the mix when no vocals exist):
loudness, speaking rate, pitch level, pitch movement and how much of the line is
voiced. Each line is then compared with the same speaker's usual delivery, and only
clear departures become words from the same taxonomy as typed directions. Lines
close to the speaker's norm get nothing.

| Measured against the speaker's norm | Word |
| --- | --- |
| Louder and faster, with higher pitch when pitch is comparable | urgent |
| Louder and higher or more animated overall | energetic |
| Quieter and lower or flatter overall | calm |
| Much louder and slower | announcing |
| Mostly unvoiced and quieter | whispered (nothing else is added) |
| Noticeably faster / slower | quick / slow |

Emotion is never inferred; add it yourself in the Direction field.

A speaker with at least three measured lines gets a personal baseline, including
pitch. Otherwise lines are compared with all measured lines pooled together, and
pitch is only used in that pooled case when the whole file has a single known
speaker. Fewer than three measurable lines produce no suggestions. Analysis runs
locally with no model download. A line longer than a minute is measured from its
first minute.

The same analysis is available as `POST /dub/prosody-mirror/{job_id}`. It only
reads the job and never changes it. The request is rejected when the segments
together cover more than twice the track length plus one minute (typically
duplicated or overlapping segments).

### Preserve sound outside dialogue

Background-preserving previews and audio/video exports keep the original stereo
sound outside dialogue intervals, including audience reactions, music and ambience.
Inside those intervals, they mix dubbed speech over the separated background, with
10 ms transitions contained within the dialogue boundaries. Each generated language
stores its source intervals; older tracks use their saved project intervals.
Retimed modes also retime this background to follow the video. Ordinary Strict Slot
and Concise modes keep the original background timeline.

Original media and a complete separated background are required. A missing or failed
background mix stops export rather than silently exporting speech alone. Explicit
speech-only export remains available. The preserved bed is cached locally and rebuilt
when source files, dialogue intervals or the language's retiming plan change.
Separation can still affect sounds overlapping dialogue; exact isolation from a
single mixed recording is not guaranteed. Correct dialogue boundaries matter.

### Custom translation style

Choose an agent from the **Translate** button's menu, then fill in **Translation
style prompt** in the inspector's Text pane. Describe tone, audience, formality, humor, idiom handling
and how freely the dialogue should be adapted. For example: “Conversational Bengali
for a young adult audience. Preserve jokes, adapt idioms naturally, keep names and
numbers unchanged, and avoid stiff literal phrasing.”

The optional brief is saved with the project and restored after reopening. It applies
to every selected target language and subsequent agent timing rewrites, using either
a local CLI agent or the configured LLM. Meaning, timing, glossary and structured
output requirements remain in effect. Clear the field to restore the default style;
changing the brief does not retranslate existing segments until you run translation.
The field accepts up to 5,000 characters and is locked while work is running.

### Translation activity footer

Translation and timing rewrites use the same footer area as Repair Agent. It opens
with live CLI stdout/stderr in **Logs**; **Translations** shows original text beside
validated translated output. Details start open and can be folded with the arrow
and resized; both choices are remembered. The status, language, elapsed time,
progress bar and Cancel action stay visible either way. While a request runs, the
footer shows how many segments were sent and when output last arrived. Output from each language stays available
until dismissed, the app reloads, or translation starts in another project. Logs are bounded to the
latest 250,000 characters per run and are not saved into project files.

The counter tracks validated returned segments, not estimated progress. With several
languages the bar advances as each one finishes; for a single running request it only
shows activity. A CLI may
stream logs while withholding its translation JSON until completion; API-backed
translation currently returns one response, so its count updates when that response
arrives. No fabricated percentage is shown. Errors remain visible, with Retry for
failed translation work in the same project. API retries use failed segments when
available; an incomplete CLI response requires retrying that language. Cancel stops
the active translation and prevents late results from applying.

While a dub job runs, the arrow beside its status opens the current segment and
line, elapsed time, timing passes and each language of a multi-language run. The
panel stays as you left it.

### Reviewing a dub

Outside text fields, the keyboard drives a review by ear: **↑ / ↓** select the
previous or next line and seek to it, **Space** plays the selected line, **L**
loops it, **O** switches between the original and the dub, **,** and **.** step
the preview speed (0.75×, 1×, 1.25×, 1.5×), and **R** marks the line checked and
moves on. Loop and speed also sit beside **Edit** under the picture, and the
shortcuts are listed in the keyboard cheatsheet (**?**).

Every line has a check mark at the end of its header (and of its block in
Timeline view). The count beside the cue-number jump shows how many lines are
checked; clicking it goes to the next unchecked one. Marks are kept on this
device per project and language, and editing a line's words clears its mark.

While a line's text is being edited, a bar under the field estimates how long
the words take to speak against the time the line has (grey fits, amber is
tight, red runs over). The pace comes from the project's own planned lines when
it has them, otherwise from the language's usual rate; it is an estimate, and
the measured fit after generation is what counts.

In the Cast pane, a speaker's **…** menu renames it (a display name kept on
this device; casting still follows the detected speaker) or merges it into
another speaker, for a voice the detection split in two. Merged lines take the
other speaker's voice, and only lines whose voice changed need new takes.

Timeline view draws the source audio's loudness down the left of each block
once the source is prepared, so an edge can be placed against where the words
start and stop. The Glossary panel links to the pronunciation dictionary
(Settings → Pronunciation), which decides how a term is said rather than how it
is translated and already applies to every dub. The background level is set in
the Export options.

### Line fit and duplicate ASR context

In Timeline view a stripe on each line shows how its dubbed speech fits: green
fits, amber is tight (or fits only by stretching the picture or slowing the
audio), red overflows with the overrun in seconds, measured once a take exists
and estimated before.

After transcription, repeated chunk context is removed only when at least three
matching words form a substantial prefix at matching timestamps for the same
speaker. New words beyond that context remain. Stale segment boundaries are aligned
to their own word timestamps only when those prove that the speech is disjoint.
Existing translations/renders do not become correct merely by editing source text:
changed lines must be translated and regenerated. Preserve the prior project when
repairing an older transcript.

Video watermark exports and visual-context keyframes resolve FFmpeg through the
app’s shared media-tool resolver, including its bundled binary. They do not
require a separate system FFmpeg installation.

### Unreadable source file

If preparation says the media file is damaged or incomplete, VoiceStudio could
not read its container header or FFmpeg rejected the input data. Check that the
original file plays with sound in a media player. A file can have its expected
size while its beginning is filled with zeros after an interrupted download or
copy. Wait for the transfer to finish, ensure the storage drive has enough free
space, and download or copy a fresh file before uploading again. Repeatedly
uploading the same damaged file cannot restore its missing header.

A file with no audio track, an empty file, an unsupported file type or a
damaged file is shown as a note on the file row (for example "No audio track —
choose a video or audio file with sound") instead of a failure banner: choose
another file with Change file. Real failures keep the banner with Open docs and
Copy diagnostic.
Uploads also check that the data drive has room for the source copy. If the drive fills during a copy, VoiceStudio removes the partial job
file and asks you to free space in Settings → Storage before retrying.

A dub that has segments offers **Create Story** in the project's own
dropdown (the project name in the title bar), which carries its speakers and
lines into the Stories editor: one character per speaker, one line per segment,
each character keeping its saved Cast voice. Auto-clone voices are matched by
speaker name against saved profiles; designed-voice presets, deleted profiles
and unmatched auto-clones fall back to the cast default rather than a reference
that would dangle. A merged row is split back onto the speakers its attribution
bookkeeping records, so a merge spanning two speakers becomes two lines instead
of one in the wrong voice, while a merge within one speaker stays a single line.
The dub itself is not changed. Loading replaces the current Stories script, cast,
pending import and previous render output, and asks first when there is something
to replace; it is unavailable until saved profiles load or while a Stories or
Audiobook render is running.

Upload job IDs are reserved before writing, so a duplicate upload cannot replace
or delete an existing source. Disk preflight checks the source copy size; smaller
recordings do not require an arbitrary 1 GiB reserve. Failed or cancelled audio
extraction removes its partial WAVs. The original user file outside the job
directory remains unchanged.

Extraction publishes each WAV only after FFmpeg succeeds, preserving completed
audio if a later import fails validation or runs out of space.

Cancelling an upload waits for its copy worker to stop before closing the input
and clearing the reserved job, so the same upload can be retried safely.

Use **Use link** in the source's File actions menu to replace it with a URL. **Cancel**
closes the URL form without changing the source; changing the source also closes
the form. URL ingestion waits until any pending cancellation finishes.

## Recovery checkpoints for speech generation

Valid TTS takes are atomically saved with integrity checks in a private
`.speech-checkpoints` directory inside the job. They survive render failures,
cancellation, source replacement and app restart without overwriting the
published track's segment cache or fingerprints. Default Generate Dub retries
reuse exact matching takes; explicit segment regeneration still requests new
speech. Keys include the track language, engine, resolved reference content,
seed, text, synthesis controls and generation preferences. Corrupt checkpoints
are cache misses. Saved natural speech can be fitted into strict slots without
resynthesis. A take synthesized with a duration hint is not reused as natural
speech. Watermarking occurs before checkpoint persistence; RVC conversion is
followed by watermarking again.

With automatic overflow fitting disabled, Concise timing validates a
fresh/recovered line immediately and reports its stable segment ID before
generating later lines. Terminal events carry saved
and reused speech counts, and the UI explains how to retry when speech exists.
No partial final track is published. This cannot recover provisional files
already discarded by older builds.

### Automatic overflow fitting and completed-take auditions

Timing → **Automatically fit long phrases** is off by default (opt-in). When
enabled and Concise runs out of its cue and available gap, or Smart Fit exhausts
its configured limits, the mixer fits the **entire** take with pitch-preserving
audio speed-up. It does not rewrite the subtitle or cut off words; very dense
cues can sound fast. Left off, an overlong line keeps its blocking timing error
so it can be resolved manually. Existing Strict Slot and Stretch Video choices retain their timing
semantics. Subtitle-only jobs retain their flexible audio timeline.

Completed spoken rows turn green during rendering. **Play
generated audio** auditions that completed take immediately, without another
TTS call or waiting for the final track. The audition is the complete take before
final timing adjustments. These immutable per-render files survive a later error
or cancellation and are separate from published tracks and incremental render
fingerprints. Editing the text/voice or generation settings hides the stale
ready state; the corresponding take remains on disk until the job is deleted.
The ready indicators remain available in the current app session; task-stream
recovery replays them if a render is still running after a reload.

API: `DubRequest.auto_fit_overflow` defaults to `false` (opt-in). A
`segment_ready` task event carries `segment_id`, `language_code`, progress counters and a relative
`preview_url`. GET this URL to audition a finished WAV. Preview paths validate
both opaque tokens and job-root containment; they never point into mutable
published-track caches. On filesystems supporting hard links, auditions reuse
the existing WAV storage; other systems copy it.

A `dub_timing_overflow` error event carries `speech_s` and `room_s` in seconds:
the line's speech as it was measured, after any fitting its timing mode had
applied, and the time it was allowed. The difference is how far the line ran
over when it was measured, not an exact amount to change it by: Smart Fit
accepts speech up to 20 ms longer than `room_s`, and a line whose text or cue
changes is measured again.

### Project guide and generation review

The project guide replaces the dismissible stage banner. It tracks five steps:
source/script prepared, target language and cast assigned, target text available,
current audio generated, and audio exported. The steps are one row of icons
(a check once done, a ring on the next step, a spinner while it runs) with a
one-word label each; the full name and state are in the tooltip and accessible
name. The header shows the next step, its how-to in an info tip, and progress as
n/5. A blocked audio step shows its reason as one warning line. Once the
target text is ready and only casting is left, **Skip to audio** beside
Continue opens **Review generation** directly with each line's current voice;
the Voice step stays available for anyone who wants it.
It highlights the next action and links back to the relevant controls. Target text requires every spoken line,
not merely one translation anywhere. Text availability does not claim a human
review. A prior track or partial take does not certify a current final render;
the guide compares the completed request with the editor's current inputs.
Changing text, voice, synthesis settings or timings makes the audio step pending.
Native export is completed only after the save result confirms a file path;
cancellation and changes made during the save cannot complete the wrong revision.

The primary generation action now opens **Review generation** before submitting
a synthesis task. It shows how many segments need new speech and how many have
compatible saved audio, including checkpoints from failed runs. When everything
is reusable, it explicitly describes an assembly-only run. Explicit regeneration
and fast-preview quality are identified separately. Generation starts only after
**Start generation**. Errors checking the plan block that action; changing the
inputs discards old counts and checks again. Final assembly still covers the
complete track. Agent Fit may perform its existing adaptive follow-up passes.
Batch languages whose text still requires translation say so instead of giving
invented reuse counts.

`POST /dub/plan/{job_id}` accepts the same `DubRequest` as generation. It resolves
the same per-segment inputs, references, synthesis defaults and checkpoint
integrity checks without calling TTS, submitting a task or publishing audio/job
metadata. Its scratch directory is outside the job and removed on completion.
The renderer shares one request builder for planning and execution. Counts
reflect current files/settings; the normal execution path validates compatibility
again. The local engine may initialize while inspecting its settings.

### Actionable errors and very short spoken cues

Media-backed cues containing speech with a duration of 50 ms or less must be
corrected before synthesis. Previously these cues were replaced with silence,
then the assembler rejected that intentional placeholder as missing speech,
after generating the rest of a long project. Planning now returns their stable
IDs/times in `issues`; generation rejects them before engine resolution or task
submission. Empty intervals remain intentional silence. Subtitle-only narration
retains its flexible timing and supports very short input cues.

A persistent notice above the transcript identifies each affected cue by number,
text, timestamp and duration. **Go to segment** opens its editor. **Join with
next/previous** is offered for adjacent cues with compatible speaker, voice,
language, direction/effect and gain settings. It retains both phrases and uses
the existing undoable merge operation. Reviewing the generation plan is blocked
until these intervals are corrected. The resulting combined take is synthesized
while compatible takes for other cues are reused.

Assembly errors include stable segment IDs. The renderer preserves the last
identified generation error across draft/project reloads, with a revision marker
so editing that segment clears the stale message. Successful generation and
explicit dismissal clear it too. When planning finds every take reusable, its
primary action says **Assemble saved audio** rather than **Start generation**.

Local validation of the blocking-cue recovery included a real 39-minute job:
one new joined-cue take, 1615 reused takes, a complete track and a native MP4
export. Both source phrases were retained, and the original media/SRT were not
overwritten. The project guide reached 5/5 after the native file save.

### Review, playback and export destinations

Blocking cue/generation failures are red and take priority over orange quality
warnings. Warnings include verified timing drift, measured acceleration above
1.5× and remaining fit overflows; they do not prohibit playback or export.
The expandable notice gives each cue's number, text, precise times, explanation
and suggested remedies. Locate opens the editor; regeneration opens the plan
for that cue only. Both transcript views use the same severity colors.

The preview opens the rendered target language when one is
available. Choose **Original** or a language beside **Export** to compare tracks
at the same playhead. Cue edits keep the selected track playable while you
prepare a new render. Each published mix refreshes the player even when it
reuses all speech takes. Audio and subtitle-only projects use the audio player.
Saved copies of the same source use the timing of the mix currently published
for that source, including when another copy has rendered it again.
Windows at least 64rem wide dock the workspace into five panels: Project
setup, Cast, Preview, Transcript and Review. **Cast** holds the speaker-to-voice
board that the stacked editor keeps as a setup tab: a card per speaker (a coloured
number or initial, the editable name, lines and speaking time, a bar for their
share of the talking, and a voice picker), then every voice as a draggable tile
with its own icon: the source speaker's voice, the default, saved profiles (voices
from the Gallery once **Use voice** saves them) and the design presets. **Review** shows how many
spoken lines are checked as a bar beside its name, then three icon tiles with counts: lines that
need attention (the transcript notice's problems), lines not translated into the
target language, and lines not yet checked. Its list starts on the first tile
with anything in it; choosing a line opens it in the transcript and moves the
playhead there, and an empty list says so. The starting arrangement follows the
video's shape, with the cast above setup on the left: a wide video puts the
picture across the top with the script below it and Review down the right, a
tall or square one stands the picture in a column beside the script with Review
under the script. Opening a
video of the other shape switches it, until you arrange the panels yourself.
The **Layout** button in the title bar holds every arrangement, each drawn as a
small thumbnail of its panels: **Match the video** (the automatic choice above),
**Wide picture**, **Tall picture**, **Script first** (the script in the middle,
the picture over Review on the right) and **Picture first** (the picture across
most of the window, the script and Review along the bottom). A fixed choice
stays whatever video opens, and is remembered on this device; picking any
choice replaces an arrangement made by dragging, and none is marked while yours
is in use. Hovering a panel's header
tints it; drag the header onto another panel's left, right, top or bottom edge
to split there, onto its centre to trade places, or onto the window's edge to
span that side. While you drag, the panel dims and the place it would land is
outlined; on release the panels glide to their new places. Escape cancels a
drag. Alt+Shift+Arrow moves the focused panel
to that side of the window. Every divider between panels resizes with the
pointer or the arrow keys (Shift for bigger steps). The arrangement is saved
on this device until a Layout choice replaces it. A panel with nothing to show (setup closed,
no preview yet) steps aside and returns to its place.

Narrower windows keep the stacked editor: the picture and transcript share a
resizable divider. Drag the divider or focus it and use the
arrow keys; double-click or Home restores its fitted width. A tall editor
stacks the picture on top at its 16:9 height, up to under half the editor, and
a narrow editor keeps the picture at the full width of the frame, up to 40% of
the editor.
When the window is at least 60rem tall, the Project setup inspector shows every
pane stacked (Source, Text, Cast, Timing, Voice) under its own heading; the
guide's steps above them jump to a pane. The guide (the next step and the five
steps) stays at the top of Project setup while the panes scroll underneath it. Each
stacked pane names itself once, so a first section with the same title drops its
repeated heading;
shorter windows keep the tab bar with one pane at a time. **Edit** below
the picture focuses the line at the playhead. It skips an interval whose cue
was deleted from the draft and keeps an active narration script in its own
language. The monitor and transcript jumps use the selected track's recorded speech timing when
available. A line beneath the editable source intervals marks fitted playback
times when they differ. Original playback uses the source cue timing. The Project
setup panel keeps the source, languages, cast, generation and delivery controls
in view after rendering (on a narrow window, **Project setup** reopens them). Running work shows progress and **Cancel**
below the transcript. The setup pane's audio-only option plays the saved mix
without building a video preview.

Short imported cues stay within the available space between neighbouring
cues when you edit their timing.

Verification checks the selected preview language and keeps its cue marks
with that language. Switch the editor to that language to review its marks.

Native Export asks for a filename and folder. A confirmed save shows the full
path and **Show in folder**; Cancel never records a destination or completes
export. The current window shows the confirmed destination. Saved projects retain export completion for the audio revision and omit the local destination path.
Browser downloads use the browser's normal destination controls and do not
claim to know its local path.

### Optional natural narration script

It is one row under **Advanced** in the Text pane's Dub into section: **Merge into
sentences** with an info tip, a Compare icon (subtitles beside the script) and an
on/off switch. Advanced starts open when the script is on. Until target text is ready the switch is unavailable and
its tooltip says why. After target text is ready, turning the switch on consolidates subtitle
fragments into speech blocks without a model call or rewriting words. Blocks
stop at voice/speaker/delivery changes, pauses of at least 1.2 s, and phrase
boundaries; a 25 s / 500 character limit bounds joins (an already longer single
cue is retained). Each block links its original subtitle IDs. Edit, split,
merge, time, audition and regenerate blocks through the existing editor.

Subtitles are retained as a separate caption snapshot, including translated
text, imported markup and cue timings. Turning the switch off restores
that editor; preparing again resumes the edited script when its source is
unchanged. A language change returns to the subtitle editor. New SRT imports
clear the old script. Script state persists in drafts and saved projects;
the row's Save icon exports a versioned `.dub.json` with captions, blocks,
source IDs, voice bindings and, after generation, actual audio positions.

Narration requests carry `timing_strategy=narration` plus `caption_segments` and
`caption_segment_ids`. Missing/invalid caption snapshots are rejected. TTS uses
natural durations and consistent voice references, with full-quality synthesis
also for per-block regeneration. Assembly trims speech padding, measures the
remaining samples and fits each full take inside its own original start/end using
pitch-preserving compression. Strong acceleration (>1.5×) is a review warning;
there is no hidden 8% cap that pushes subsequent blocks. Metadata keeps the
original script window separate from actual audio positions. A changed timing
contract invalidates the old complete-track marker without invalidating natural
speech caches. Original subtitle text and timing remain unchanged.

Per-language narration metadata and render manifests keep audio previews,
per-block clip export and QC aligned with speech blocks, while SRT/VTT and
burned subtitles continue to use captions. Failed/canceled renders preserve
the prior track. Preparing a script never renders or overwrites prior audio;
the old track cannot be mistaken for a newly generated narration preview or
export. Translation and source-cleanup actions return to or require captions.


### Compare subtitle windows and remove a saved project

Compare SRT and script opens a two-column view: the exact source cues and their
original text on the left, the grouped speech block on the right. Both show times;
the last rendered audio interval is listed separately. Navigate by block number,
Back/Continue or Next issue, and locate a block in the editor. A mismatch is red;
Restore SRT times restores windows without changing words, voices or subtitle
cues. Requests whose source-linked windows differ from the original SRT or overlap
are rejected before synthesis. JSON script exports use version 2 with the fixed
window timing contract.

The project dropdown’s list has a visible delete action per saved project,
with confirmation, running-job protection, double-submit protection and retry on
failure. This removes the saved project record only; media, voice profiles and
rendered audio remain. Deleting an open saved record detaches its ID while leaving
the current draft available. The general Projects library retains its existing
delete actions.
