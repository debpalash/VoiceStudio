# Electron batch dubbing

Open Batch dubbing from the cloning sidebar or command search. Add video files,
choose one or more target languages, optionally select a saved voice, and choose
whether to preserve background audio. Add to Queue submits through the existing
backend. Successfully submitted files leave the upload list; failed files remain.
The backend enforces ASR readiness and owns translation, generation and mixing.
The Electron setup sidebar accepts file picking or drag-and-drop, groups media,
languages and voice/audio choices into stable cards, and exposes the same Add Videos
action from the empty job view. Selecting videos there reopens the setup pane.
Add to Queue stays at the bottom of the pane while the file list scrolls.

Active, Completed and Failed views poll backend jobs. Progress shows backend stages
and percentages. Active jobs can be cancelled; finished records require an inline
confirmation before deletion. A finished video with lines the engine could not speak,
that still contain the original words after translation, or whose speech is longer
than their place in the video and is cut off there, is marked Needs attention
and lists them. Completed language outputs use the native save dialog.
Reloading the renderer reads existing jobs and never re-enqueues them. Jobs that
have not finished survive a quit, crash or update restart: each keeps a small
record beside its upload, and the next backend start queues them again in their
original order. A job that was mid-pipeline starts over, with its partial outputs
reset. A job that has finished, failed or been cancelled stays in its tab after a
restart, so its result can still be downloaded, retried or deleted; it is never
run again by itself. Its files stay on disk until the job is deleted.
Quitting while a batch or another task runs asks first (see `electron-runtime.md`). Native watch folders detect settled files through a capability-scoped
directory handle and stream multipart uploads directly to the selected local or
HTTPS remote backend. Remote uploads receive the scoped session from Electron main;
the renderer never handles it.

If the engine dies twice in a row while it is dubbing the same video, that video
is marked failed instead of starting again, so one bad file cannot crash the app
at every start. **Retry** runs it again. Quitting normally does not count as a crash,
and neither does a crash while the video was only waiting in the queue.

When the translator fails, **More info** on the job says how many lines it failed on
and its most common reason.

Verification: node electron/tests/batch-smoke.mjs uses mocked jobs to check file
selection, enqueue, progress, renderer reload, cancellation, export availability
and confirmed deletion. The enqueue unit regression covers partial failure and
language/voice fields. `tests/test_batch_queue_restore.py` covers what each kind of
job keeps across a restart. The native helper smoke verifies confined streaming,
authorization replacement, rename detection and revocation. Real
model-backed batches were run by hand on Windows and Linux on 2026-12-25 (four
videos, a cloned voice, the backend killed twice); no automated test repeats that,
and none covers a separate remote-machine transfer.
