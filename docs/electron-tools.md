# Electron tools workspace

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

Expand **Tools** in the sidebar to open a tool directly. On the compact rail,
select the wrench to open the same menu. Choose **All** for the card grid.
Use Back and Forward to revisit individual tools.

- Voice Director parses direction into instruction, translation hint, rate bias,
  tokens and taxonomy using the existing direction service.
- Match Duration submits translated text, a positive time slot and target
  language to the existing fitting service. Invalid durations block submission.
- Media Inspector accepts a file from the picker or a drop. **Inspect** uploads
  the selected file to the configured VoiceStudio backend, which may be remote.
  The backend probes a temporary copy and removes it after inspection.
  Review duration, codecs, sample rate and channels, then expand **Details** for
  stream metadata. The native path endpoint remains separate.
- Compare Voices reads the same script with two voices.
- Voice Changer replaces the speaker in an audio or video recording.
- Sound Effects generates a sound from a text description on supported hardware.
- Audio Cleanup reduces background noise and short clicks, trims quiet edges,
  and levels speech. It softens quiet breaths and room reflections between
  phrases while keeping internal pauses. Strong echoes overlapping speech may
  remain. **Remove mains hum** is off by default in Tools and Voice → Clone.
  Turn it on before cleanup (or send `remove_hum=true` with `POST /tools/audio/cleanup`)
  to detect persistent 50/60 Hz electrical hum and its
  harmonics before applying narrow filters, leaving neighbouring pitches and
  recordings without detected hum alone. Switch between Original and Audio Cleanup to listen. Save as always
  exports the cleaned WAV.
- In Voice → Clone, choose Audio Cleanup below an uploaded or recorded sample.
  The selected version is used for saving or cloning. Switch back to Original
  at any time before saving. Both versions share the same transcript and
  direction. Cleanup runs on the configured VoiceStudio backend without an extra model download. With a remote backend, choosing Audio Cleanup uploads the original clip to that server. Decoded audio must be under 512 MiB.
- Audio Converter exports the first audio track as WAV, MP3 or FLAC.
- Vocal Separator defaults to two WAV files in a ZIP, vocals.wav and
  background.wav. Choose **4 × WAV** for vocals.wav, drums.wav, bass.wav and
  other.wav instead. Both modes use
  the Demucs package and cached htdemucs weights. Once the package is installed,
  download the weights by running Dubbing with
  **Keep music and ambience** enabled. The separator never downloads weights.

Choose or drop an audio file and run the tool, then select **Save as…** to keep the
result. The original file stays unchanged. You can leave an audio tool while it
runs and return to its result during the same session. Leaving Voice Director,
Match Duration or Media Inspector cancels its pending frontend request.
LLM-backed operations follow the configured backend routing. Errors stay compact
with expandable diagnostics. No new processing engine or network dependency is added.

The tools browser smoke verifies request fields and results with mocked responses.
Settings > Audio tools exposes the existing app-managed media bundle installer,
status/progress, system-copy selection, restore, and yt-dlp update/restore actions.
Downloads start only through an explicit action. Custom executable selection still
needs the Electron native path-authorization bridge.

The existing checksummed installer successfully installed ffprobe in the development
app data directory. A real probe then read two streams and a four-second duration
from an MP4 fixture. No system-wide binary or application version was changed.

Custom FFmpeg/FFprobe executables can be selected from Media tools in the desktop app. The native picker validates the selected executable with `-version`, then issues the same one-use path capability used by Tauri in the backend-advertised data directory. Cancelling leaves the current tool unchanged. Browser-only sessions do not expose the native picker.

The live Windows conversion smoke now exercises the complete Tools > Voice Changer path with the selected
Faster-Whisper and OmniVoice engines: upload, ASR, saved-profile conversion, returned waveform and
Vidstack playback-clock advancement. The fixture uses an existing clone profile and does not change
the user's engine selections.

Tools > Voice Changer lists saved Voice Design profiles as well as clones with reference
audio or a locked take. Search by the saved profile name, select it, and upload or
record the source clip. Designed voices use their saved sample and instructions;
legacy designs without a sample fall back to their saved instructions and seed.
A ready TTS engine with cloning support is still required. Conversion transcribes
the source and synthesizes its text in the selected voice. Match duration adjusts
the overall length; it does not preserve the original performance's pitch, pauses,
or expression. The result has the same Download action as Clone and Design takes:
in the desktop app it opens the native save dialog for the WAV file and records the
file in export history. The result is also saved to History.

**Keep my delivery** (#3421) converts the recording itself instead: only the voice
changes, and the source's timing, pauses, rhythm and intonation stay as recorded.
Nothing is transcribed, so source language and Match duration do not apply. It
needs CosyVoice 3 installed (Model Catalogue → Engines); it does not have to be the
active engine. The target voice needs a reference recording: a clone, or a design
with a saved sample. Clips longer than about 28 seconds are converted in pieces
split at pauses; sources over 10 minutes are refused. Voices without a recording
(designs with no saved sample) are hidden while it is on. The default (off) keeps the transcribe-and-re-speak behaviour.

**Video voice swap** (#3750): drop an MP4, MOV, M4V or MKV file instead of audio and
Convert swaps the voice in it with Keep my delivery, which is always on for video.
The soundtrack is extracted, vocals and background are split when the Demucs model
is installed, the vocals are converted in the same pieces, the background is mixed
back at its original level, and the file is remuxed with the picture stream copied,
not re-encoded. The original file is never modified; the result plays in the tool
and downloads in its own container (MP4 after the fallback). Nothing fails for a recoverable reason: without Demucs the
whole soundtrack is converted (the result says so); if the remux fails it retries
with a compatible AAC re-encode into MP4, and if that fails too you get the
converted audio with a message. Other containers (AVI, FLV, WMV, TS and similar)
are refused with the supported list; WebM is still read as audio. Video uploads
may be up to 4 GB and the soundtrack up to 10 minutes, checked before separation. If
the background cannot be mixed back, the result keeps the converted voice only and
says so. Only the 10 newest swaps are kept in the outputs folder; the result is not
added to History.

Media-tool installation retries temporary filesystem locks for up to four seconds,
including Windows locks after the executable probe. It preserves the existing installation in a sibling backup
until publication succeeds and attempts to restore it if publication fails. If
rollback also fails, the previous installation remains in `.media-backup-*/previous`;
the error includes that recovery path. Persistent locks surface their original
error; no system binaries or user media are deleted. The same behavior applies to
yt-dlp overlay updates, and restoring the tested version reports failed cleanup.
Dubbing background preservation and long export filter graphs support both legacy
`-filter_complex_script` and modern FFmpeg `-/filter_complex` file arguments.
If FFmpeg rejects the legacy option before processing, VoiceStudio retries once
with the modern spelling; filter contents stay in a file to avoid Windows command
line limits. Actual decoding/filter errors are reported without retrying.

### Preview a voice from the microphone

In Voice Changer, enable Keep my delivery and select a voice with a saved
recording. A compatible voice conversion engine must be installed. For
headphone monitoring, select your input and output devices before choosing
Live Preview. Speak in short phrases. The microphone sends up to three
seconds of speech at a time to your configured VoiceStudio backend. Playback
starts after conversion and can overlap conversion of the next phrase. On slower
machines only the newest waiting phrase is kept. The live voice is delayed by
capture and inference. This works for conversational monitoring and routing, with
possible gaps on slow hardware. No preview takes are saved to history.

For calls, install a virtual audio device for your OS first (for example VB-CABLE
on Windows, BlackHole on macOS, or a PipeWire/PulseAudio virtual sink on Linux).
Before starting Live Preview, choose **Refresh** to grant microphone access
and list devices, select your actual microphone as Input device and the virtual
cable's playback endpoint as Output device. Choosing a specific output reduces the maximum capture block to 1.2
seconds for lower latency. In your conferencing, recording or streaming app, select the cable's
recording endpoint as its microphone. VoiceStudio sends only converted frames
to that endpoint. Use a separate physical output for the other app to avoid an
audio loop. The control uses the Chromium output device API and requires the
installed virtual device to advertise an audio output. VoiceStudio does not install
or configure OS audio drivers. Live Preview stops automatically when the window
is hidden. When you select a specific output for a call, enable **Keep microphone
active when hidden (for virtual cable)** before starting Live Preview if you
need to switch apps or minimize VoiceStudio. Changing output resets that choice.
Stop the preview before changing the devices or hidden-mode setting. Choose
Live Preview to begin. Stop recording, leave Voice Changer or close the window
to end the session. Use Convert for a saved take.

### Singing voice conversion (RVC)

Voice Changer also converts isolated singing vocals with an optional, manually
provisioned local RVC engine. The singing control appears only after the local
configuration and runtime import check pass. It uses pitch-aware conversion of the recording itself, keeping the
performance and melody without transcribing lyrics. Start with an isolated vocal
stem (use Vocal Separator on a song if needed), enable **Singing voice conversion
(RVC)**, upload the vocals and choose Convert. The resulting WAV appears in the
tool and in History. You can mix the instrumental stem back in your audio editor.

This mode requires an already-provisioned `rvc-python` Python package in the
backend environment and a compatible, trusted trained RVC voice model (`.pth`),
with its optional retrieval index (`.index`). Set `OMNIVOICE_RVC_MODEL` to the
absolute model path and optionally `OMNIVOICE_RVC_INDEX` to the index path in the
backend environment; restart the backend. Provision the three base files
`hubert_base.pt`, `rmvpe.pt` and `rmvpe.onnx` in the installed package's `base_model`
directory following [rvc-python setup](https://github.com/daswer123/rvc-python).
VoiceStudio checks the files and imports the inference class before showing the
control, without instantiating it or loading a checkpoint. RVC-Python 0.1.5 and
its dependencies (including fairseq) have Python and NumPy compatibility
constraints. VoiceStudio does not supply an installation recipe or guarantee
compatibility with its managed Python environment; this is an experimental
integration for a working operator-provisioned environment, and a real model
conversion has not been verified here. The mode uses RVC v2 on CPU, with `OMNIVOICE_RVC_PITCH` (semitones, default 0) and
`OMNIVOICE_RVC_F0_METHOD` (default `rmvpe`) available for manually configured
pitch control. Singing uses the trained RVC voice set by the backend operator.
The voice profile selector is hidden for this mode. `OMNIVOICE_RVC_ENABLED` is
required only to apply RVC automatically in dubbing. Singing and dubbing share
one dedicated conversion worker so transcription can continue even if a
conversion stalls. Singing asks you to retry if that worker is busy. Dubbing
waits up to one second for a free worker and checks for cancellation while
waiting. It resamples converted speech to the track’s sample rate.

If conversion fails, dubbing keeps the original speech and shows a warning.
The next partial render retries segments skipped because the worker was busy
or timed out. After fixing a model or recording problem, regenerate the
affected lines explicitly. Unaffected takes stay in place.

Singing accepts isolated vocals up to 64 MiB and ten minutes. No RVC model or dependency is bundled or
installed automatically, and no model download occurs in the conversion path.
