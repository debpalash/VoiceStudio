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
  remain. Switch between Original and Audio Cleanup to listen. Save as always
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

In Voice Changer, enable Keep my delivery, select a voice with a saved recording,
put on headphones and choose Live Preview. A compatible voice conversion engine
must be installed. Speak in short phrases. The microphone sends up to three
seconds of speech at a time to your configured VoiceStudio backend. Playback
starts after conversion. On slower machines only the newest waiting phrase is
kept. This preview does not create history entries or a virtual microphone.
Stop recording or leave the tool to end the session. Use Convert for a saved take.
