# Electron voice gallery

> **Historical context:** this page was written while the Electron and Tauri apps
> coexisted. Mentions of Tauri helpers, pages, tests and regression results describe
> that migration period; the Tauri shell has since been removed and the shared code
> now lives in `electron/src/shared/`. Existing Tauri installs: see the
> [migration guide](electron-migration.md).

In **Community**, use **Filters** for packs and languages, **+** to submit a preset or voice, and the card menu to open a preset in Design. In **My Imports**, search saved clips locally by name, character, category, description or tag. Online video search runs separately.

A blue check beside a Community voice marks a VoiceStudio starter from the official gallery. A green briefcase indicates commercial use, amber indicates conditions, and a crossed-out briefcase indicates non-commercial use. A question mark means the licence is missing or unrecognized. Hover over or focus the licence to read the summary. It describes the listed item only. Check the full licence for attribution and other obligations. Model terms and voice consent apply separately.

Choose **Archetypes**, **Community** or **My Imports** at the top of Gallery. The preview ribbon moves during playback and settles when you pause. Reduced motion keeps the ribbon still. Archetypes use flags for accents. Community cards show the accent or language as text. Hover over or focus the voice details for age and pitch. Choose **Use** to select a voice. Saved Voices labels cloned and designed profiles separately, including profiles with the same name. In Design, choose **Hear demo** above the script to browse examples.

Archetypes and Community fetch more voices as you scroll. Search runs as you type, including voices beyond the loaded pages. The grid keeps only nearby rows and active previews mounted.

In Archetypes, search by name or open **Filters** for categories, age, gender, pitch, accent, language and whisper. Escape closes the panel and keeps the selected filters. The search field shows the result count. Reset clears search and filters together and returns focus to search.

**Voice → Text to speech** turns a script into speech with a gallery voice. Search
or filter the voices, listen, choose one, write the script and generate. Choosing
a voice saves nothing; generating adds it to your saved voices, as **Use** does.
Favorites are shared with Gallery. The page also lists the voices you used last
and your latest takes, which you can play, save or load back into the script.
If you start typing or pick another take while a script loads, your latest edit
or selection wins. A saved gallery sample works with a cloning engine even when
that engine cannot design new voices.

Star voices to keep local favorites; Favorites searches all matching catalogue
pages, including voices beyond the currently loaded cards.
Preview playback starts only on click and uses the shared Vidstack player.
Use voice asks the existing backend to materialize a reusable design profile,
then opens Voice Design with that profile's attributes and seed. The current
script stays intact. Navigating away cancels the frontend request and prevents
a late response from redirecting the user; the backend may still finish saving.

The catalogue and profile generation remain owned by the existing backend.
API wire types are shared with Tauri. No new required network service is added.
Community voices, local/search imports, inline trimming, and portable persona
bundles use the same backend contracts and keep network actions explicit.

Community filters by pack and by language on the backend (`/community/items`
`pack` and `lang`), and each page carries the catalogue-wide `packs` and
`languages` so the filters keep every option while one is applied. Items added
in the last 30 days (`added_at`, kept only as a real ISO date) show a New badge,
and an author credited by GitHub handle links to that profile, opened in the
system browser only when clicked. The search box filters all Community
voices by name, description, author or language, and a voice that arrives from
two sources or overlapping pages is listed once. **Open in Design** hands a
preset's attributes to Voice Design.

Verification: node electron/tests/gallery-smoke.mjs exercises categories, search,
pagination, real native playback of synthetic audio, saved-profile handoff, and
navigation during saving using mocked API responses. The running backend also
returned 1,126 catalogue entries and seven categories during development. The
live Community acceptance forces a temporary catalogue outage, retries in place,
then favorites and previews a real item before handing its attributes to Voice Design.
Separate real smokes cover upload, trim, persona import/export, and profile
materialization without retaining disposable profiles. The packaged Ubuntu app
also completed profile creation, native `.ovsvoice` Save As, bundle inspection
and cleanup against a reused installed runtime without downloading anything.
