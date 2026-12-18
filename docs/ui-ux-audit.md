# VoiceStudio desktop and web UX audit

18 December 2026 · v0.6.1 · local checkout based on `02c9d8641`

**Fix controls that cannot be reached first.** Most pages fit at normal desktop widths. The clearest failures appear when two sidebars, page actions and the account corner compete for the same space. A page can pass the document-width test while a button is covered or outside its panel.

## Implementation follow-up

- Compact headers move global shortcuts under **More actions**. Settings switches between its list and detail view on narrow screens, preserves search and scroll, and keeps Reset next to Appearance. When accounts are unavailable, Account redirects to General.
- Projects uses a labelled handoff icon when space is tight. Gallery wraps the three zone buttons. Workflow actions move into a keyboard-accessible menu. Batch keeps the job count and Refresh together.
- Voice cloning links to Dubbing. The editors group secondary options, Music has a creation shortcut, and the player carries titles between pages. API Activity distinguishes connection problems from a manual pause. Integration links can be copied in full.
- Media Inspector uses the same file selection and drop control as the audio tools. **Inspect** sends the file to the configured backend. The GitHub shortcut uses the configured repository and omits the count until one has been received.
- [Route layout checks](../electron/tests/route-layout-smoke.mjs) now wait for navigation to resolve. The shared fixture covers 65 routes. [Narrow workspace checks](../electron/tests/narrow-workspaces.mjs) sample pointer targets, traverse Gallery in both directions and exercise Duplicate and Delete availability without confirming deletion.

The findings below record the original conditions for regression testing.

## Fix first

| Priority | Reproduction and evidence | Recommended change | Acceptance check |
| --- | --- | --- | --- |
| 1 | At 960×720 in the desktop renderer, keep the sidebar expanded, select German and open Settings → Appearance. The reset button spans x=607–801. The language button starts at 754 and the bell at 784. A hit test near the right edge misses Reset. English and Arabic passed this check. | Move Reset beside the appearance controls. Reserve the top-right corner before laying out breadcrumbs and collapse parent crumbs first. | At 960px, clicking either end or the center targets Reset. Tab focus is visible across the whole button. |
| 1 | At 390×720 in the web build, Settings keeps a 176px navigation column beside the 48px rail. Only 166px remain. Appearance → Reset starts at x=404. Performance → Quick search and Choose interpreter run past the right edge. | On narrow panes, show the settings list or the selected page at full width. Keep an explicit Back control and preserve search and scroll position. Stack field actions under their inputs. | Open Appearance and Performance from the list and a direct URL. Reach all actions without horizontal scrolling and return to the same list position. |
| 1 | At 390px web width, Workflows → Duplicate extends to x=443 and Delete starts at x=451. Batch Dubbing → Refresh starts at x=401. All three sampled points on Refresh are outside the viewport. | Let the action row wrap independently of the canvas. Keep Run and Refresh exposed. Put Duplicate and Delete in an accessible menu, retaining confirmation. | With two workflows and a batch job, reach every action via keyboard and pointer. Panning the graph must not move its toolbar. |
| 1 | At 390px web width the Projects handoff button extends under the global controls. In Gallery, the My Imports tab starts under other actions before its tab strip is scrolled. Gallery already has a horizontally scrollable strip. | Use the available header width to switch handoff to a labelled icon. Move Gallery tabs below the title and scroll the active tab into view. | All three tabs can be reached in either direction with the keyboard. The active tab and handoff button remain fully exposed. |
| 2 | In Voice cloning, the Import .srt icon links to `/dub` without starting an import. The destination offers separate Original SRT and Translated SRT actions. | Open the appropriate subtitle chooser or label the shortcut as navigation to Dubbing. Preserve the user's voice draft. | Starting from a draft, activate the icon and cancel. The result matches the label and the draft survives. |
| 2 | Media Inspector requests an absolute host path and renders raw metadata. Its endpoint requires native access. A remote browser cannot inspect its own local file by pasting a path. | Offer an authorized native picker. In web sessions provide an explicit upload flow or explain the local-only restriction before entry. Show duration, codec, sample rate and channels first. Keep raw data in Details. | Check a valid file, unsupported input, cancellation and a remote session. No arbitrary host-path access is added. |
| 2 | The GitHub shortcut opens VoiceStudio-Labs/VoiceStudio and requests its count, while the bundled fallback shows 43,638. The previous branch used debpalash/VoiceStudio. A failed request silently displays an unrelated-looking exact total. | Keep the destination and live count tied to one repository setting. Show a star without a number when no verified count exists, or identify a cached count as stale. Confirm the intended public repository before changing links. | Click the link online and offline. The destination, number and tooltip all describe the same repository. |
| 2 | In Audio Cleanup, Audio Converter and Vocal Separator the file input clears after selection. The filename is hidden from assistive technology. The dashed target has no drop handler, unlike Voice Changer. | Share the file picker and drop behavior. Expose the filename as status text, support replacement and explain any disabled action. | Keyboard selection and file drop both announce the new filename. Replacing a file clears stale results. |

### Where to start in the code

All paths below are relative to [the Electron renderer](../electron/src/renderer/src/).

- **Header and settings** — [workspace-header.tsx](../electron/src/renderer/src/components/app-shell/workspace-header.tsx), [settings-page.tsx](../electron/src/renderer/src/features/settings/settings-page.tsx), [settings-nav.tsx](../electron/src/renderer/src/features/settings/settings-nav.tsx) and [globals.css](../electron/src/renderer/src/styles/globals.css). Settings has its own header, so a shared header change alone will miss it.
- **Workspace actions** — [workflows.css](../electron/src/renderer/src/features/workflows/workflows.css), [batch-page.tsx](../electron/src/renderer/src/features/batch/batch-page.tsx), [gallery-page.tsx](../electron/src/renderer/src/features/gallery/gallery-page.tsx) and [projects-page.tsx](../electron/src/renderer/src/features/projects/projects-page.tsx).
- **Import and file tools** — [clone-page.tsx](../electron/src/renderer/src/features/clone/clone-page.tsx), [tools-page.tsx](../electron/src/renderer/src/features/tools/tools-page.tsx), [audio-file-tool.tsx](../electron/src/renderer/src/features/tools/audio-file-tool.tsx) and [the native probe endpoint](../backend/api/routers/tools.py).
- **GitHub shortcut** — [github-star.tsx](../electron/src/renderer/src/components/app-shell/github-star.tsx) and [contactLinks.js](../electron/src/shared/utils/contactLinks.js).

## Cleanup by workflow

These are design recommendations. Preserve working shortcuts and existing local-first behavior.

| Area | What users encounter | Suggested cleanup |
| --- | --- | --- |
| Home | Some compact workspace descriptions end in ellipses at 640–960px. Music is in the sidebar but absent from the launch shortcuts. | Allow two lines for descriptions. Give Make Music a direct entry if it is a primary creation task. Keep recent work above secondary links. |
| Voice cloning, Design and Saved voices | The workspace name, pane name, active tab and voice selector can repeat the same context. Saved voices offers the same two destinations in its header and empty state. | Use the selected voice or current task as the main focus. Keep one prominent upload or record action in the empty state. Show Recent takes once when its pane is already open. |
| Gallery | A title, zone tabs, filter heading and category list compete before the first result. | Keep one title and a visible result count. Offer Clear filters when filtering yields zero results. Distinguish an empty library from a failed fetch. |
| Stories and Audiobook | Each editor repeats its name, links to its sibling, then presents cast, format and production controls before the script. | Name the side pane Project or Cast. Lead with the script and voice. Group format, loudness, cover and overrides under export options. Preserve the direct switch between editors. |
| Music creation and gallery | A new gallery says “Nothing here yet.” There is no action in the empty panel. The editor mixes musical controls with Seed and ABC score output. | Link to Make Music. Keep prompt, presets, lyrics and duration visible. Disclose advanced controls together. |
| Dubbing and Batch | Dubbing offers media, original subtitles and translated subtitles. Batch separates model readiness from queue actions. | Explain when to choose either subtitle type. Keep the queue count and Refresh reachable. Point a blocked job to the specific missing engine. |
| Transcribe | The unloaded state offers Settings, Fix, Start dictation, upload and recording together. | Name the missing capability. Give the applicable install or model-selection action priority and preserve a selected recording during setup. Keep dictation and file transcription clearly distinct. |
| Projects and history | Project types and library items form two lists. Backup and handoff compete with the title on narrow screens. | Keep project search and prior work prominent. Place handoff in a named secondary action. Preserve direct links to Dubbing, Stories and Audiobook when empty. |
| Tools | The picker opens a tool whose name repeats in both header and body. Voice Changer then says Convert. Voice Director says Parse. | Keep one page title, give the form a task-specific label, and use verbs such as Interpret direction. For comparison, keep both selected voices and the shared phrase visible. Explain unavailable sound effects before generation. |
| Calls, Workflows and API Activity | Calls can show two empty states at once. API Activity repeats its title and can show Paused while offering Pause updates after a failed fetch. | Use one Start call action. Distinguish an interrupted connection from a user pause. Keep Retry available and disable irrelevant actions until connected. |
| Integrations and detail pages | Long documentation URLs truncate. The meaningful action is often setup or copying a command. | Label links by destination, preserve the full URL on copy, and show platform-specific instructions first. Separate optional setup from required steps. |
| Pro and account | Pro and Support both surface purchase links. With cloud accounts unavailable, a direct Account URL rendered General in the test fixture. | Keep product comparison on Pro. Make an unsupported account route redirect explicitly or explain availability. Avoid implying sign-in is required for local work. |
| Persistent player | The fallback title and the type label can both read “Generated audio.” Music and effects can lose their identity after navigation. | Pass a prompt excerpt, track title or source filename to the shared player. Suppress a duplicate subtitle and keep playback position through navigation. |

## Settings cleanup

| Pages | Recommendation |
| --- | --- |
| General, Appearance, Pronunciation, Usage, About | Keep one visible heading per section. Move reset and import/export actions next to the settings they affect. Keep the version and build details in About. |
| Models and all six model families, Performance, Audio tools | Lead with the active engine, readiness and next action. Group download mirrors, Python paths, device diagnostics and advanced overrides separately. Explain what an empty model list means. |
| Network, Sharing, Credentials, Permissions, Privacy | Make local versus remote scope explicit before enabling sharing. Keep Test connection next to its inputs. Preserve separate diagnostics and analytics choices. |
| Storage, Logs, Diagnostics, Updates, Support | Separate routine cleanup from destructive resets. Distinguish runtime logs from guided self-checks. In web builds surface desktop-only updater limitations before actions. |
| API reference | Recheck the embedded reference after it fully loads, including keyboard escape and narrow-screen scrolling. The standard accessibility test excludes parts of the embedded Scalar UI. |

## Verification and limits

- Ran the repository's [route layout](../electron/tests/route-layout-smoke.mjs) and [accessibility](../electron/tests/accessibility-smoke.mjs) checks with temporary extensions to [the route list](../electron/tests/fixtures/routes.mjs). The 53 existing cases plus both Music views, API Activity and nine tool states made 65 cases. This includes a settings redirect, six model families and ten sample integration details.
- Document-width and runtime checks passed at 1440, 960 and 640px after adding temporary response fixtures for missing Music and API Activity endpoints. The DOM and accessibility-tree checks passed at 1440 and 640px. Those checks do not establish contrast, pointer reachability or complete screen-reader usability.
- Added separate geometry checks against the production web bundle at 1280, 640 and 390px. Sampled pointer targets at 10%, 50% and 90% of control width. A 390px browser is a narrow web stress case. The Electron window minimum is 960×640. The 640px desktop-renderer checks are additional stress tests.
- Checked 18 selected routes at 960px in English, German and Arabic with the sidebar expanded. The German reset overlap was independently reproduced. The automated renderer used Chromium on macOS with a simulated backend. No native Windows/Linux sessions, native phone apps, real installs, purchases, sign-ins, calls, audio generation or destructive operations were exercised. First-run setup was bypassed. A visual screenshot review was unavailable.
- Add the 12 missing cases and their fixtures to the shared suite. Assert that interactive targets are inside their visible pane and receive pointer events, test keyboard traversal, and wait for the intended page to mount before measuring. Repeat at 960px with expanded navigation and long translations, at 390px web width, and with a playing clip, populated projects and unavailable engines.
