# Planned speech generation and fixed SRT windows

POST /dub/plan/{job_id} resolves the same inputs as generation and counts new,
reusable and silent segments without synthesis, publication or recovery-file
mutation. Generation refuses, before any synthesis, a media cue of 0.05 s or
less that holds words (it cannot be spoken and would otherwise fail only after
the whole render). Under fixed windows, overlapping cues and cues past the end
of the source are refused instead. Each refusal names the cue numbers to fix.
Explicit regeneration takes precedence over reuse.

Completed natural takes are retained privately with integrity checks. Both
private checkpoint keys and upstream crash-resume require immutable model proof,
resolved voice content, synthesis settings and provenance policy. An active
interrupted-render journal takes precedence; a corrupt entry cannot be masked
by a second private copy. Existing explicit partial-render behavior is retained.
Read-only planning verifies recovery payloads without discarding invalid files.

The generation stream emits immutable completed-take audition URLs and saved /
reused counts. Auditioning a completed take never invokes TTS. Published tracks
and fingerprints remain atomic on error, cancellation or changed source cues.

The optional narration strategy accepts original caption cues separately from
speech blocks linked by source_ids. Every linked block must retain its original
SRT start/end envelope and blocks must not overlap. Narration audio, and
SRT-only audio once overflow rescue is opted in, is placed within those exact
windows, using pitch-preserving compression when needed. Later blocks never slide to compensate for an overlong phrase. Natural
cached takes retain every word; acceleration above 1.5x needs listening review.
There is no automatic text rewrite or promise of natural speech at any rate.

For ordinary Concise/Smart Fit, overflow rescue is opt-in: auto_fit_overflow
(default false) fits the entire take with pitch-preserving compression instead
of failing. Left off, an overlong take keeps the blocking timing error, and
Concise reports it as soon as that take is rendered rather than at the end of
a long job. Per-language speech manifests drive preview,
QC and clip export while subtitle exports retain the separate captions.

### Clone from each source slice

In Dubbing, open the timing controls and choose **Voice match → Source slice**
to clone each spoken cue from its own prepared source clip. This requires a
cloning-capable engine and a clean 3–15-second source window for each spoken
cue. Editing the cue range cuts that range afresh from the project's original
audio (isolated vocals when available). Only timestamped source words in a
recut window supply its reference transcript; otherwise the cloning engine
can transcribe the reference as needed. Target-language subtitles are not
used as the reference transcript. Source slice uses no pooled speaker
reference, saved voice, or default preset. The
mode does not change voice assignments; select **Per line** or **Consistent**
to return to them. Narration blocks continue to use **Consistent**.

If a clip is missing or unusable, Generation and individual auditions report
the cue instead of silently substituting another voice. Generation still renders
every cue that has its own clip, then lists each cue that does not
(`dub_source_slice_missing`). Those cues are never filled with silence or
another voice, so no track is published or exported until they are resolved.
The finished cues show **Audio ready** and are reused by the next run while
their inputs are unchanged (with RVC enabled they are rendered again). If no cue
has a usable clip, Generation refuses before synthesizing. Re-prepare the source,
edit the source cue or use a different mode. API clients can set
`voice_match: "source_slice"` on generation/planning requests and supply
`segment_id` plus the same mode and the cue start/end for a segment audition.

If a line about to be spoken uses a saved voice that has been deleted, generation
stops before any speech is made and lists those lines (`dub_voice_missing`)
instead of using the default voice. Lines that keep their existing audio are not
affected. A voice deleted while the dub runs stops it at the next line that needs
that voice. Choose another voice for the listed lines, then generate again.
