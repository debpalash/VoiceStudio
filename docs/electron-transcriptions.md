# Electron transcriptions

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

Open Transcriptions above the engine list, or through command search. Upload an
audio or video file or start dictation, then stop recording to transcribe.
Video uploads are decoded the same way as audio; a video without an audio track
fails with the backend's explicit no-audio error. The workspace
checks dictation readiness before recording/upload and again before transcription.
When no model is active, the workspace offers an installed model first or the
backend-recommended model to download after an explicit click. It shows install
progress, supports cancellation, and unlocks recording/upload when ready. If the
dictation engine is unavailable, use Settings > Models > Dictation to recover it.

**Settings > Models > Speech to text > Enable speech to text** turns the whole
capability off or on; it is on by default. While it is off, transcription,
dictation, dubbing transcription, voice conversion that re-speaks the recording,
and automatic reference transcripts do not run. Narration review skips the word
check and still checks the sound. Direct voice conversion (**Keep my delivery**)
needs no transcript and still works. Saving a voice still works, with an empty
transcript. OmniVoice needs one to speak with it, unless a transcript of that clip is
still saved: type what the clip says (clips up to 20 seconds), or turn speech to text back on
with a model installed. Requests to transcribe answer `409` with
`asr_disabled`; the live dubbing stream and the dictation socket send the same code
as an error event.
The app says it is turned off and offers a button to turn it on. Loaded recognizers
are released, one in use after it finishes. Downloaded models and the selected
engine are kept, so turning it back on restores the previous setup without a
download.

The history pane appears after the first saved transcript. When a search finds no matches, **Clear search** restores the history. Keyboard focus returns to the search field, or to the expand button when the pane is collapsed.

Results use the existing Tauri `omni_transcriptions` history format, shared reader
and writer, with the same newest-first 200-entry bound. Electron and Tauri have
separate browser storage origins; sharing the format does not migrate old data
between applications. You can search results, inspect available segment timings,
copy or export text, delete an entry, and send text to the cloning script.
The secondary pane is labeled **History** so its saved-result list stays distinct
from the Transcribe workspace and its recording actions.

Search looks through the original, cleaned and edited versions. Each matching
row highlights the matching passage. Escape clears the search. Hover over a row
or tab to its Copy button to copy the current version without changing selection.

Choose **Edit** to correct a transcript. **Compare** shows the original alongside
the draft. **Replace all** matches literal, case-sensitive text. **Copy** puts
the draft on the clipboard without saving it. **Reset** returns to the automatic
cleanup result, or the original if no cleanup ran. Choose **Save** or press
Cmd/Ctrl+Enter to keep changes locally for Projects, text exports and voice
cloning. **Cancel** leaves the stored version untouched.

For a selected result, **Save plain text** saves the full displayed transcript
without dates, language headers or timestamps. **Save SRT** saves UTF-8 SubRip
captions from the original recognition segments, preserving their real timings.
Cleaned text is not substituted into timed captions. If any spoken segment has
missing or invalid timings, SRT is unavailable and the page explains why; plain
text remains available. Desktop opens Save As; the web app downloads the file.
The existing **Export** action keeps its dated history format and metadata.
New REST and buffered-dictation results preserve an explicit recognition-timing
flag in history. The local GGUF models time their own captions: Whisper models by
segment, Parakeet and other word-timed models in sentence-sized lines. Models that
return text only, and Sherpa and basic Moonshine clip-duration spans, do not
qualify as subtitle timings. Older saved results without that flag keep their text and
history exports, but cannot export SRT; transcribe again with an engine that
supplies real segment timings to create timed captions.

The empty workspace now leads with Start dictation and Upload audio or video.
History-only search/export/clear controls stay hidden until a transcription exists,
and backend failures appear once with direct Retry and Dismiss actions.

Recordings capture the microphone without browser voice processing (echo
cancellation, noise suppression, automatic gain) and are used as recorded,
like an imported file. Playback uses Vidstack.
A file transcription keeps running when you leave the workspace: only Cancel
aborts it, the result is always saved to History, and a toast links back when it
finishes or fails while you are on another page. It also survives a window
reload: the request carries an `X-VoiceStudio-Request-Id`, the backend keeps its
answer for an hour (`GET /system/requests/{id}`), and the reloaded window shows
the job as running again and saves the result when it lands. If the connection
drops mid-job (the computer slept), the window collects the same kept answer.
Cancel also cancels the backend's work (`DELETE /system/requests/{id}`), not just
the wait. A decode call already running inside the engine cannot be
interrupted: faster-whisper stops at its next segment and speaker
identification at its next batch, but MLX Whisper, WhisperX and other
in-process engines that decode a file in one call finish that call first, so the next job can wait
for it. The response says so (`work_may_continue`). Kept answers exist only in
memory, only for transcriptions, bounded to 64 requests and 64 MB together. They are kept only for a caller that may
read them back: a Docker deployment with no API key or share PIN gets its result over
the live connection only, so a reload there loses the job. A job started on another
backend is collected when the window connects to that backend again. If the backend restarted before the job finished, the window says so.
While any work is running, the desktop app keeps the computer from idle sleep
(the display can still sleep, and closing a laptop lid still sleeps it), so a
long job is not frozen part-way.

In accurate mode, **Identify speakers** (off by default) asks `/transcribe` to
label who spoke each segment (API callers can also pass `num_speakers`). It uses
the same speaker model as dubbing. Labels appear in the segment list and in exports;
an export with cleaned-up text keeps that text and adds the labelled segments
below it. If the speaker model is missing or fails, the transcript is still
saved without labels and a warning explains why. Refinement settings,
native dictation and target-app delivery are described below. Cross-application
history migration remains separate parity work.

Electron installs Chromium permission-check and request handlers before either
the main window or recorder loads. Only the trusted VoiceStudio top-level origin
receives audio capture; camera, embedded-frame and foreign-origin requests are
denied. The operating system's microphone permission remains authoritative.

Voice-clone reference recording can also offer **Audio source → System audio**
(#4707). It is off by default: turn on **Settings → Models → Dictation → System
audio → Record system audio** (desktop app only; the browser UI has no such
setting and never offers it). While it is off the recorder has no source choice
and the main process refuses the capture. When on, it records what the computer
is playing, for example a video or podcast, instead of the microphone.
Microphone stays the default, and the choice exists only in the voice-clone
recorder (not dictation, Transcriptions or the consent recording). Electron
answers the renderer's `getDisplayMedia` with loopback audio and the renderer
drops the screen video before recording, so only sound is kept, on this machine.
Main allows that display capture only for one request right after the trusted
main frame arms it when you press Record; every other display-capture request,
and every camera request, is refused. Support follows Electron's loopback
capture (where it is unsupported, the setting and the recorder say so):

- **Windows:** supported.
- **macOS 14.2 or later:** supported through Apple's CoreAudio Tap
  (`NSAudioCaptureUsageDescription` in the app's `Info.plist`). macOS may ask
  for screen and system audio recording permission the first time.
- **Older macOS and Linux:** the option is shown but disabled, with the reason.
  Chromium does not list PulseAudio/PipeWire monitor sources as inputs, so on
  Linux make the **Monitor of …** source your system's default input (for
  example in PulseAudio Volume Control or your desktop's sound settings), then
  record with the Microphone source and **System default** input.

Dictation model settings now expose optional LLM cleanup, filler removal, self-corrections and technical-term preservation. Without any LLM, every dictated result is cleaned locally and deterministically before it is typed: hesitations ("uh", "umm", and in English "um"/"er") and English stutters on short words ("the the") are removed, all-caps output from the streaming models is sentence-cased, English "i" becomes "I", stray spaces before punctuation are dropped (French keeps its space before ? ! ; :), and pieces of Chinese or Japanese dictation join without spaces. **Text cleanup → Spoken punctuation** (off by default, English) turns "comma", "period", "full stop", "question mark", "exclamation mark", "colon", "semicolon", "new line" and "new paragraph" into the symbols; with a streaming model a command spoken on its own after a pause is dropped rather than typed. File transcription, MCP/CLI calls and voice-clone reference transcripts keep the words as spoken; only hotkey dictation is cleaned. The user's **Word replacements** list (see `docs/features/dictation.md`) is the exception: it applies to dictation, file transcription and saved reference transcripts alike. Upload/record transcription reads the saved master setting; if settings are unavailable, it safely keeps raw transcription. Raw text remains in history, with any refined text stored separately and available in an expandable section with Copy. Reference-audio ASR continues to use raw transcription. Cleanup failure notes reuse the shared Tauri status mapping.

Transcriptions now exposes microphone and mono/stereo selection using the exact
same RecordingInputs component as reference recording. Controls are disabled
during capture/processing and feed the existing recorder constraints. Browser
checks cover device/channel choice with a simulated device list; physical device
recording remains a native macOS/Linux verification gate. Windows shortcut and
target-insertion coverage is described below.

Recorder lifecycle guards now release microphone access granted after navigation
and cancel pending cleanup on unmount. A late cleanup result cannot start a
transcription or load a reference in a closed view. Two fail-before/pass-after
regressions cover delayed permission and delayed cleanup.

Transcription timing labels and text-export formatting are shared with Tauri.
Exports retain date/language context, use the same dated filename and confirm a
successful save; segment labels show both timing bounds
when available without inventing missing values. Shared Tauri tests and browser
checks of the downloaded file verify this behavior.

History supports Clear all with inline confirmation and cancellation. A failed
storage write preserves visible and stored history and leaves confirmation open
for retry. Individual deletion reads the latest stored entries before writing.
Browser checks cover cancel, failed storage and successful confirmed clearing.

Live Dictation now streams mono 16 kHz PCM through the shared Tauri AudioWorklet
and anti-alias capture graph. Record remains the separate clip-preview workflow.
Dictation checks the selected model is enabled and installed before requesting
a microphone; pause, stop and cancel preserve explicit session boundaries.
Live utterances enter history once, including repeated speech, and EOF summaries
avoid duplicate entries. Legacy fallback finals also finish normally. Failed
history writes retain visible text for copying. Leaving the page releases capture.

Verification includes eight controller tests, mocked browser controls and a real
installed Parakeet session using Chromium's prerecorded test input (no physical
microphone). The backend returned live speech and final history successfully.
The real Faster-Whisper upload check also verifies timed segments, text export,
Clone handoff, persisted history and deletion against the running local backend.
The production build emits the exact shared worklet asset. The recorder widget,
global shortcuts and target delivery are implemented; native Windows acceptance
passes, while physical microphone and macOS/Linux interaction remain release gates.

The tray now offers localized Start dictation and Stop recording actions backed
by a dedicated, non-activating recorder window. It captures the output target
before revealing the recorder, queues startup/stop events until registration,
and uses the shared native delivery helper. The main app frame cannot invoke
recorder-only output IPC. Cancellation/navigation/crash invalidate pending work;
sequence numbers reject duplicate deliveries. Clipboard fallback retains the
complete transcript and is labeled as copied, not inserted.

Native Windows smoke checks cover helper acceptance, pause/resume, no-speech,
cancel/reopen, main-frame output denial and saved transcript history. A separate
disposable target-app smoke verifies actual ordered insertion and clipboard
restoration. Native macOS recorder/insertion and Linux portal shortcut behavior
with a physical microphone remain unverified; WSLg verifies tray/watch behavior
and clipboard fallback where no desktop portal is available.

Windows cross-application insertion is now verified against a disposable second
Electron process: two utterances arrive in order and the clipboard is restored.
The test uses deterministic ASR and a fake microphone, but the real native target,
activation and paste path. It found a shared Tauri/Electron race between queued
paste consumption and the next utterance. The native operation now holds its lock
through the existing 300 ms clipboard-consumption window. The integration failed
before the fix and passed twice afterward; 19 helper and 16 Tauri tests pass.
macOS/Linux insertion and global shortcut/hold/portal behavior remain native
acceptance gates.

Global dictation now follows the saved shared backend mode: Hold stops on key
release (including release before microphone startup), while Toggle stops on the
next press. Settings > Models > Dictation exposes mode, key recording, save and
reset. Key recording reuses Tauri's parser and modifier/cancel behavior. The
accelerator is stored atomically in Electron userData; a failed save restores the
previous native binding. Disabled dictation unregisters the shortcut. Repeated
preferences refreshes do not reopen a declined portal permission request.

Windows native integration verifies the settings recording/save path, persisted
accelerator, real global key presses, early hold release, toggle and disable. It
uses a fake microphone and a no-speech response, so it does not type into arbitrary
apps. Native session and settings regressions total 19; Tauri's seven existing
key-recording tests still pass. Native macOS/Wayland interaction and restarting
capture while a previous session is still transcribing remain native verification
work. Windows behavior parity is verified with deterministic ASR and a fake mic.

Capture restart now matches Tauri's actual state rules: transcription remains
exclusive, while a visible completed/no-speech/error result accepts the next
shortcut immediately. A session-tagged phase report enables that decision in
main. Replacement retains an early hold release while old output cleanup finishes;
stale cancellation cannot dismiss the new session. The Windows restart integration
failed before this change and passes after it, alongside 17 session regressions.

Electron development now uses the renderer's same-origin WebSocket proxy even
when the preload supplies a backend URL; the packaged app scheme still uses the
trusted backend URL directly. Both paths have targeted coverage. A real native
Electron development run, with prerecorded microphone input and installed Parakeet,
returned live text and saved the transcript through the proxy successfully.
