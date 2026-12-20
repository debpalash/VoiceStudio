# Electron voice design

![Voice design in the default dark theme. Demo workspace.](media/electron/voice-design.png)

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

Open **Voice → Design** or use command search. Describe the voice, then use the
Auto, Male, or Female controls below the prompt. Expand **Details** to adjust
age, pitch, style, accents, and the seed. Expand **Starting points** to choose a preset. The list closes after selection.
Write a script and synthesize. When a faster render is available, the lightning
button beside the voice controls opens the timing comparison. The existing Tauri category, conflict
resolution and seed helpers build the request; clone references are never forwarded.
A seed stays fixed while adjusting traits, and New seed creates another identity.

Enter a profile name and press Enter or click **Save**. **Save as voice profile** stores the seed and validated attribute state using the existing
backend profile endpoint. Choose the voice above the script to open the saved
designs in a popover. Use the pencil to edit a profile. Expand **Details** in the editor for transcript, style and description. Keyboard focus moves to the current design or the first saved voice.
Generation uses the shared lifecycle, cancellation, progress and Vidstack output player.
Local natural-language trait extraction calls the existing deterministic mapper;
manual choices cancel queued or running mappings. Personality and demo starting points,
the collapsed recipe summary, language and production controls, profile editing and persona
export use the same established controls as the Tauri workflow. Native verification and any
remaining release gates are recorded in `electron/PARITY.md`.
