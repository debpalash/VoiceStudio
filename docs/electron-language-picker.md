# Language selection

## Change the interface language

Open the **globe** in the upper right, even during setup. Search by native name,
English name or language code. For example, type `Bengali` or `bn` to find Bengali.
Use the arrow keys and Enter to choose a language, or Escape to close the menu.
You can also go to **Settings → General → Language**.

The interface switches immediately and remembers the choice on this device.
Your project text, voice and dubbing languages stay the same. The desktop app
and [phone apps](mobile.md#change-the-app-language) include the translations
for offline use. The web interface loads the selected language from your
VoiceStudio server.

![The globe opens a searchable menu in the top-right corner of VoiceStudio](assets/interface-language.png)

There are **50 interface languages** and **51 choices** because Chinese has
separate Simplified and Traditional options. Arabic, Hebrew, Persian and Urdu
use a right-to-left layout.

Afrikaans, Arabic, Bengali, Bulgarian, Catalan, Chinese, Croatian, Czech,
Danish, Dutch, English, Estonian, Filipino, Finnish, French, Galician,
German, Greek, Gujarati, Hebrew, Hindi, Hungarian, Indonesian, Italian,
Japanese, Kannada, Korean, Malay, Malayalam, Marathi, Nepali, Norwegian
Bokmål, Persian, Polish, Portuguese, Punjabi, Romanian, Russian, Serbian,
Slovak, Spanish, Swahili, Swedish, Tamil, Telugu, Thai, Turkish, Ukrainian,
Urdu and Vietnamese.

## Choose a language for speech

The Electron language picker shows a representative flag (or globe), localized name,
native name when different, and language code. Search matches all names and codes,
the representative flag's country name/code, and flag emoji,
ignores case and accents, and runs locally without a typing delay or network requests.
The selected value remains the existing canonical language name in projects and requests.
Portuguese is offered as Portuguese (Brazil) and Portuguese (Portugal); a value saved as
plain "Portuguese" shows as Portuguese (Brazil) and is not rewritten. When the selected
model cannot render the chosen variant's accent, the picker footer says so (the engine's
`rendered_dialects`); see [Supported Languages](languages.md#regional-variants).

![Responsive language picker with supported choices first](assets/language-picker.png)

The screenshot uses fixture model metadata: supported languages are listed and the
unsupported ones wait behind **Show all languages**.

## Selection and accessibility

The popup adapts to one, two or three columns. Auto and up to four recent enabled
choices (under **Recent**) lead the list, followed by the languages the selected model
supports. Unsupported languages are collapsed behind a single **Show all languages**
row (with a count); it is an ordinary list row, so Up/Down reach it and Enter expands
or collapses it without closing the popup. Search still finds unsupported languages,
listed after the supported matches with a model-specific disabled explanation. A saved
unsupported choice keeps the section expanded so the current value stays visible.
Regional or script variants of one language (for example Portuguese (Brazil) and
Portuguese (Portugal)) are grouped under that language's name. Recents stay on this
device and never override model support.

Opening focuses search. Up/Down follow reading order across enabled choices and the
Show all languages row; Enter
selects and Escape cancels. Alt+Left/Right also navigate, respecting RTL; ordinary
Left/Right and Home/End keep their native text-editing behavior. IME confirmation
does not select a language. Closing restores focus; Tab exits the popup.
The list exposes selected/disabled states, result counts, positions and total size.
Virtualization keeps the active option mounted even when scrolled outside the viewport.

## Model compatibility

Clone, Design, Stories, Audiobook, Batch Dub and dub segment output pickers use
the selected TTS model's declared language names. Source recordings, translation
targets and existing dub track navigation remain independent of TTS; the shared
search surface improves those pickers too. A saved incompatible language stays
visible with a warning rather than being silently changed. Known incompatible local
requests are checked before clone/design, long-form, batch and dub synthesis;
engine-side validation remains authoritative.

Finite engines use their adapter's language declarations. Native OmniVoice adapters
use the bundled language vocabulary. Each curated MLX-Audio model declares the
languages its model card documents (`MLXAudioBackend.CURATED_MODEL_LANGUAGES`, with
sources in the code): CSM, Dia, Chatterbox and MeloTTS-English are English-only,
Qwen3-TTS covers 10 languages and OuteTTS 1.0 covers 23. The same list drives the
picker and the synthesis guard. Kokoro reads its tables from the installed package
(including `dict(...)` declarations) without importing MLX or loading weights, and
falls back to its declared set if those tables cannot be read. Only a custom
MLX-Audio repo is explicitly unknown, which is not a claim of universal support.
Loading and failed discovery have separate labels. No models are
downloaded or switched by selecting a language. Auto retains each engine's existing
automatic/default behavior; it does not add support for another language.

## Maintenance and validation

The picker's virtualized menu lives in the renderer
(`features/clone/language-menu.tsx`); ranking and the recent/supported/collapsed row
layout are pure functions in `lib/language-search.ts` with unit tests. The classic
shared `SearchableSelect` is unchanged for its other consumers. `language-codes.json` mirrors `LANG_NAME_TO_ID` and is guarded
by a backend parity test. User-facing labels live in both Electron locale trees.

Run picker, language-options, TTS-language and affected generation unit tests;
`tests/test_engine_language_options.py` with `HF_HUB_OFFLINE=1` and an empty cache;
Electron typecheck and locale checks. `electron/tests/language-picker-smoke.mjs`
checks browser layout, flags, the collapsed unsupported row, focus return, disabled
selection, active-option mounting,
and measures filtering with English/German/Arabic and desktop platform bridge fixtures.
Set `VOICESTUDIO_UI_URL` to the smoke server and optionally `PLAYWRIGHT_CHANNEL`.
These bridge fixtures do not replace native OS or manual screen-reader testing.

Partial dub regeneration checks the selected segments in the renderer. The backend
validates its final local render set, including segments promoted because their
cache is missing, corrupt or from an incompatible timing format, before synthesis.

MeloTTS English keeps its optional `g2p_en` package as a manual dependency; it is
not bundled. Generation reports that prerequisite when absent. Install its NLTK data explicitly in the same Python environment:
`python -m nltk.downloader averaged_perceptron_tagger averaged_perceptron_tagger_eng cmudict`.
Generation checks local resources before importing the text frontend and never
downloads missing NLTK data. Existing NLTK search directories and the app's
`nltk_data` directory are reused.

Qwen3-TTS receives the full language names required by its
[upstream adapter](https://github.com/Blaizzy/mlx-audio/blob/main/mlx_audio/tts/models/qwen3_tts/qwen3_tts.py),
including when users select an ISO code or region alias.

Engine rendering and warm-up hold a residency lease, including dub and batch calls.
Switching engines defers unloading any model still rendering; a retired model is
released after its last render finishes.

When TorchCodec is unavailable, audio decoding uses libsndfile first and the
already-installed FFmpeg for compressed containers such as M4A and AAC. Channels
and sample rates are retained; decoding does not download tools.
OuteTTS reference preprocessing shares this decoder before downmixing and
resampling to its codec rate.
The FFmpeg fallback caps compressed stream staging and decoded audio at 512 MiB
each, and checks for 64 MiB of free temporary storage while copying. It rejects
oversized output instead of returning a truncated clip.

## Interface language

In **Settings → General**, open **Language** and type to search, or use the arrow keys and Enter.
In a short or zoomed window, the search field stays in view while the options scroll.
