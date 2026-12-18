# Electron projects

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

Open Projects from the sidebar, command search, or Dubbing header. Current dubbing work is saved where it is made: Dubbing's **Projects** pane tab saves it with a name or as a new copy, above the list of saved dubs. Projects use the existing backend `/projects` database and Tauri state format.

Opening a project asks before replacing the current draft. Active dubbing work and unresolved task recovery prevent switching. Deletion requires confirmation, removes only the saved project record, and detaches it from the current draft. It does not delete source media or generated audio.

Segment edits, selected language, source job, and available tracks are restored. Unexposed legacy options and per-segment metadata are retained when saving. Renderer reload preserves the active project identity. This does not recreate missing source media or imply an interrupted backend job is running.

Imported project bundles decode bundled media using local input protocols only.
A playlist or manifest disguised as a media file cannot make the importer's
FFmpeg conversion fetch a remote URL. Include the source media itself in the
bundle; importing a bundle does not authorize network-linked media downloads.

The library combines backend dubbing projects, local IndexedDB Stories and Audiobooks, saved
voice profiles, transcription history, generated takes, export history and completed longform
renders. **All projects** lists the work you open and keep editing (Dubbing, Stories and Audiobooks);
voice profiles, transcripts, History takes and exports keep their own lists under **Library**, so
generated takes never mix into the project list. A stable secondary sidebar filters each source and shows live counts; one search and the
list/grid switch operate without moving the workspace origin. At compact widths the global
sidebar becomes its icon rail, matching the other secondary-sidebar workspaces. The same work
is also reachable where it is made: Stories and Audiobook show their projects, Dubbing its saved
dub projects, and Clone, Home and Design the saved voices, each in the workspace's own side pane.

An empty project list links to the workspaces where that kind of item is made. A search with no results offers **Clear search** and keeps the current library filter.

Section tabs support arrow-key navigation (including right-to-left layouts), Home and End.
Switching tabs keeps unfinished project-name edits. Opening a saved dub asks for confirmation,
waits for its load before another selection, and rechecks running work before replacing the
draft. Returning to the controls tab, collapsing the pane or leaving the workspace cancels
a pending load so its response cannot replace newer edits. Editing the current dub while a
project loads also keeps those edits and asks for confirmation again before replacing them.

Opening a book or story restores its saved draft after confirmation; deletion detaches the draft
without removing generated media. Inline rename changes only the saved name: dubbing uses the
lightweight PATCH endpoint, and local books rename the latest durable record inside the serialized
write queue. Profile rows select the voice in cloning, transcript and take rows reuse their script,
take and completed-render rows preview through Vidstack, and export rows reveal the destination.

Verification: `electron/tests/projects-smoke.mjs` exercises the UI with a mocked project API; project-format unit tests check legacy round trips and malformed segments. A separate disposable fixture passed create/read/update/delete against the running backend.

Browser regressions verify project and library counts and profile/transcript filters alongside local book
save, unified-list rename, reload, confirmed open with original script intact, and deletion; dubbing
rename preserves unexposed options and updates the current save name. A disposable real backend
rename/read/delete round trip confirmed state preservation.

## Delete management

All projects offers shortcuts to Dubbing, Stories and Audiobook. Searching hides the shortcuts. YouTube links display the video ID while search and rename keep the original URL.

The toolbar shows the active category and the number of matching items. Switch between list and grid next to search.
Every row has a delete action in both views. Select individual checkboxes or use the
**Select visible** checklist icon beside search, then **Delete selected** to review the names before confirming. Changing the
search or category clears selection, so hidden items are never included. Cancel is focused first;
active dubbing/longform work blocks deletion. A failed batch keeps only failed items in the dialog
for retry; successful deletions are refreshed immediately and are not repeated.

- Saved dubbing, Stories and Audiobook projects: remove the saved record, detach the current
  draft, and keep source/generated media.
- Transcripts: remove stored text and update other open transcription views.
- Voice profiles and generated takes: use their existing deletion behavior, including removal
  of associated stored audio. Exported copies are unaffected.
- Export history and completed longform renders: remove library records only; files remain on
  disk. Active or unrelated jobs cannot be removed through the render-library endpoint.

The confirmation describes these consequences. Deletion cannot be undone. Backend metadata
routes are `DELETE /export/history/{id}` and `DELETE /longform/jobs/{job_id}`; both are idempotent.
Tests: `projects-page.test.tsx`, `transcript-deletion.test.ts`, and
`tests/test_projects_delete_management.py` use disposable data, not the user's library.
