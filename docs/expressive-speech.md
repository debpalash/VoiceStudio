# Expressive speech: breaths, laughter, and style

How to direct a performance — laughter, sighs, pauses, whispering, emotion,
and the community favorite: *"how do I make it take a sharp audible breath,
like a person running out of breath?"* Some of this is supported today
(engine-dependent), some is spec'd but not shipped yet. This page tells you
exactly which is which, so you don't burn an evening on tags an engine
ignores.

## Technical abbreviations

In the audio quality panel, **Spell common initialisms** reads terms such as GPU, API and CPU letter by letter, even within a sentence in another language. It is off by default (`spell_initialisms=true` on `/generate`). This uses a short case-sensitive list. Saved pronunciations and inline overrides take priority. Use `[[GPU|your preferred reading]]` for an engine that needs a different pronunciation.

## The short version

| You want | Do this | Works on |
|---|---|---|
| A pause | Type `[pause]`, `[pause 500ms]`, or `[pause 1.5s]` in the text | Every engine |
| A pause between paragraphs | **Voice controls → Silence between paragraphs** (or `paragraph_gap_ms` on `/generate` and MCP `generate_speech`). See [Paragraph gaps](#paragraph-gaps) | Every engine |
| A slower, faster or emphasized phrase | `[slow]…[/slow]`, `[fast]…[/fast]`, `[emphasis]…[/emphasis]`, `[spell]…[/spell]` in the text | `[spell]`: every engine. The others need an engine with a speed control, [listed here](#engines-without-a-speed-control) |
| Laughter or a sigh | ⊕ Insert → `[laughter]` / `[sigh]` | Default engine (VoiceStudio), CosyVoice 3 (`[laughter]`) |
| An audible breath **on demand** | ⊕ Insert → `[breath]` | CosyVoice 3 only (opt-in) — see [Breaths](#breaths-specifically) |
| Whispering | Style → `whisper` (the voice-design/style field) | Default engine |
| Emotion ("scared, then excited", graded intensity) | **Voice Cloning → Emotion**: sliders or a description on IndexTTS2, a written delivery direction on CosyVoice 3 and VoxCPM2. Also Audiobook Production Overrides (IndexTTS2) and the `/generate` / `/ws/tts` APIs | Opt-in engines only |
| Transfer a performance from another saved voice | **Voice Cloning → Emotion → Reference recording**. Choose a saved recording and set the strength. The main voice still supplies the speaker. The API takes its separate saved ID as `emo_profile_id` on `/generate`. | IndexTTS2 |
| A change of emotion within a line | Use ⊕ Insert or type `[excited] We did it! [laughing] This is going to be so much fun!` | [Fish Audio Drama 3](#fish-audio-drama-3-opt-in) |
| A different emotion per line in a book | `[emotion:quietly terrified]` in an Audiobook or Stories script (Audiobook toolbar or Stories line controls → **Emotion**); `[emotion:]` resets. See [Per-line emotion](#per-line-emotion-audiobook-and-stories) | IndexTTS2, CosyVoice 3, VoxCPM2 |
| The same take again | Pin the seed / lock the profile | Default engine |

The **Emotion** button sits beside Synthesize on every engine. On an engine
that can't take emotion it says so and names the engines that can, and the
⊕ Insert menus (Voice Cloning's script and Audiobook's **Reactions**) gray out
tags the active engine would read aloud as words. The first take you render
shows a one-time tip pointing at both.

## Recovering an interrupted audiobook

Leaving the Audiobook tab interrupts synthesis at a chapter boundary. When you
return, the recovery card can reuse completed chapters and render only the
remainder; **Open chapter cache** reveals the cached audio folder.

Cached chapters are matched by their script, voice and render settings, not by where the data folder lives, so they stay reusable after the folder is moved (in **Settings → Storage** or by hand) or the machine loses power. One exception: chapters cached by an earlier version render once more if the folder is moved by hand before this version has been launched from the old location. When a chapter you expected to reuse renders again, the backend log names the input that changed (for example a voice's reference text or the pronunciation lexicon); the diagnostic bundle includes that log.

## Why bracket tags work at all (and when they don't)

Everything you type in the text box reaches the active engine **verbatim** —
the pipeline goes out of its way not to break tags:

- Tilde-separated integer, signed, and decimal ranges get a spoken separator in
  English, Korean, Japanese, and Chinese; malformed chains and product codes
  are left unchanged.
- Zero-width joiners and non-joiners used in Persian, Urdu, Indic text and
  emoji survive normalization; unsafe invisible and direction controls are
  still removed.
- The text-normalization pass (numbers, abbreviations, markdown emphasis)
  skips every `[…]` span (`backend/services/text_normalization.py`).
- The long-text chunker never cuts inside a bracket tag
  (`backend/services/chunked_tts.py`, `_BRACKET_TAG_RE`).

The flip side is just as important: **unrecognized tags are not stripped.**
An engine that doesn't know a tag receives it as literal text and will try to
speak it. Pasting an ElevenLabs script full of `[excited]` / `[whispers]`
degrades output on every engine we ship — those tags are on the roadmap (see
[What's coming](#whats-coming)), not in the engines. Use only the tags listed
for your engine below.

## What each engine can do today

Clients read the same answer from `GET /engines/tts`: each engine carries
`expression_caps` — `emotion` is `graded` (IndexTTS2), `direction` (written
`instruct` steers a cloned voice: CosyVoice 3, VoxCPM2), `preset` ([Caramel-2](engines/caramel-2.md) lists six tones in `presets`) or `none`, and `tags`
lists the reaction or pause tags its tokenizer renders.

`GET /v1/audio/capabilities` carries the full dialect per engine under
`tts_engines.<id>.inline_tags`: `pause`, the span tags it accepts (`markup`,
for example `["slow", "fast", "emphasis", "spell"]`), its `reactions`, what
each tag does (`semantics`), and `unknown: "spoken"` — unrecognized tags are read aloud.
Recognized controls can be refused by an engine that lacks support.
Span and pause planning applies to `/generate` and MCP `generate_speech`.
The OpenAI speech endpoint does not expand those controls. Qwen3-TTS on CUDA lists only `spell`, because it refuses speed
changes ([#4693](https://github.com/debpalash/VoiceStudio/issues/4693)).


Clients can also discover the Generate dialect in `features.inline_tags`
on `GET /v1/audio/capabilities` and `GET /.well-known/voicestudio-speech`.
`common` lists the shared syntax and `speed_multipliers` describes its prosody.
`native_reactions_by_engine` adds adapter-specific reaction tags; a missing
engine has no declared reactions. This describes syntax, not whether an
engine is installed or available. Unrecognized tags are passed through to
the engine and may be spoken. The descriptor covers `/generate` and MCP
`generate_speech`, not the OpenAI-compatible synthesis endpoint.

### Every engine

- **`[pause Nms]` markers** — `[pause]` (350 ms default), `[pause 500ms]`,
  `[pause 1s]`, up to 10 s. Rendered as real stitched silence, so it works
  identically on all engines. **Settings → Pronunciation dictionary → Pauses →
  Fill pauses with room tone** (off by default; `OMNIVOICE_PAUSE_FILL=room_tone`
  wins over the switch) fills these gaps, and audiobook line and paragraph gaps,
  with noise shaped like the take's own quiet background instead of digital
  zeros, faded over 40 ms into the lines on each side, so the background no
  longer cuts out at every pause. It is derived from the generated take, needs
  no model, is reproducible, and falls back to silence when the take has no
  usable quiet floor. Long-text chunk joins are not changed.
- **SSML-lite tags** — `[slow]…[/slow]` (0.85× speed), `[fast]…[/fast]`
  (1.15×), `[emphasis]…[/emphasis]` (a gentle 0.92× slow-down) and
  `[spell]…[/spell]` (letter by letter) work on the Voice page, `/generate`,
  MCP `generate_speech`, Audiobook and Stories. The speed multiplies the take's
  own speed. Speed changes split the audio into separate engine calls joined
  with no gap. A tag stays open across a `[pause]` until it is closed; in
  Audiobook and Stories a `[voice:NAME]` switch or a new chapter also ends it.
  Tags are never read aloud.

For initials in a sentence, try `La [spell]API[/spell] funciona.` on the
Voice page. Generate sends `La A P I funciona.` to the engine in one request
so the letters keep the surrounding language context. A pause or speed
change still splits the audio. The engine determines how each letter sounds.

### Paragraph gaps

Long narration in one take can run topic changes together: the engine decides
the pacing. **Voice controls** (the sliders button beside Synthesize) has
**Silence between paragraphs** and **Remove engine edge silence**; the API
fields are `paragraph_gap_ms` (0–5000 ms) and `trim_engine_silence` on
`/generate` and the MCP `generate_speech` tool.

- A blank line gets the paragraph gap. An explicit `[pause]` replaces the gap
  at its place, and the end of the text never gets one.
- With the gap on, each paragraph is its own engine call (like `[pause]`
  spans), so a long script makes more calls and the live preview arrives as one
  piece. The gaps can add at most 15 minutes of silence to one take.
- **Remove engine edge silence** cuts each chunk's own lead-in and tail before
  joining, so the gap you set is the gap you hear, even with the Raw effect
  preset.
- Both are off by default, so existing requests render exactly as before.
  Around 700–1000 ms between paragraphs suits most narration.
- **Punctuation** — ellipses, dashes, exclamation marks, and short fragments
  genuinely shape pacing and intonation. Cheap, underrated.
- **The reference clip is a performance direction.** Zero-shot cloning mirrors
  the *delivery* of the reference, not just the timbre — a flat reference
  clones flat, an animated one clones animated (see the tip in
  [generation-parameters.md](generation-parameters.md)). This is the most
  reliable expressive control in the app.
- **Pronunciation overrides** — `[[Nuh-VAD-uh]]` inline, or the pronunciation
  dictionary. An inline override always wins: the dictionary never rewrites
  inside its brackets, in Generate and in audiobook chapters alike. Not
  expression, but often what a "it says this weirdly" problem actually needs.

**Per-voice dictionaries.** In **Settings → Pronunciation dictionary**, the scope switch (**Language** | **This voice**) picks which dictionary you edit, export or import. A voice's own entries apply only when that saved voice speaks, and win over the language dictionary: global, then language, then the voice, then the voice for one language, with the most specific entry winning. Saved dictionaries apply in Generate, OpenAI-compatible speech, streaming TTS, Dub renders and previews, batch dubbing, and transcript-based voice conversion. OpenAI-compatible requests can select a saved voice by ID or name. Voices never see each other's entries, existing dictionaries stay as they were, and deleting a voice deletes its dictionary. Over the API, `profile_id` on `GET /pronunciation`, `/pronunciation/export`, `/pronunciation/import` and `/pronunciation/test` selects a voice (without it they act on the language dictionary only, and `replace: true` clears only that scope). Audiobook chapters still use the project lexicon only.

**PLS lexicons.** **Export PLS** saves the dictionary's enabled entries as a W3C Pronunciation Lexicon (`.pls`); a lexicon holds one language, so a dictionary with entries for several languages must be exported as JSON. A deletion override (empty replacement) exports as an empty `<alias/>`. **Import** also takes `.pls` and `.xml` lexicons, so pronunciation dictionaries made for ElevenLabs, Azure or Google speech carry over. `<alias>` becomes a respelling, an IPA `<phoneme>` an IPA entry, and a CMU ARPABET `<phoneme>` (`x-cmu`, `cmu-arpabet`) a CMU entry; when a word has several readings in one or more lexemes, import keeps the first usable reading marked `prefer="true"` in document order across aliases and phonemes, whatever the capitalization of the word. Without a preference, the first usable reading of a lexeme counts, and the first of each kind (respelling, IPA, CMU) across lexemes. A dictionary exported by VoiceStudio comes back whole. Selection is independent for each neighboring-word context. Entries take the lexicon's `xml:lang` as their language. Phonemes in other alphabets, such as X-SAMPA, or that the dictionary would reject give way to the word's next reading or are left out, and the import says how many. A lexicon with a DOCTYPE or entity declarations is refused. Over the API, `GET /pronunciation/export?format=pls` returns the lexicon, and `POST /pronunciation/parse-pls` with `{"text": ...}` returns entries for `/pronunciation/import` without saving anything.

**Contextual homograph rules.** Words spelled identically can still be pronounced differently depending on neighboring words — for example:

| Word | Before (flat dictionary) | After (`preceded_by` / `followed_by`) |
|---|---|---|
| `read` | One rule forces `"red"` or `"reed"` everywhere | `"I have **read** it"` (`preceded_by`: `have, has, had` → `red`) vs `"I will **read** it"` (`preceded_by`: `will, to, can` → `reed`) |
| `lead` | Forces either `"leed"` or `"led"` in both senses | `"a **lead** pipe"` (`followed_by`: `pipe, paint, weight` → `led`) vs `"the team **lead**"` (keeps `leed`) |
| `St.` | Ambiguous between street suffixes and saints | `"Main **St.**"` (`preceded_by`: `Main, Elm, Oak` → `Street`) vs `"**St.** Louis"` (`followed_by`: `Louis, Paul, Patrick` → `Saint`) |
| `live` | Misreads adjective vs verb | `"**live** concert"` (`followed_by`: `concert, show, broadcast` → `lyve`) vs `"**live** here"` (`liv`) |

Both fields are optional, accept comma-, pipe-, or newline-separated phrases, apply across all languages (LTR, RTL, and no-space CJK/Thai scripts), check strict word and clause boundaries so neighbors never match inside unrelated words (`"into read"` never matches `to`, `"lead piper"` never matches `pipe`) or bleed across sentence punctuation (`"all I had. Read page two."`), and beat unconditional entries in the same scope regardless of entry order (two-sided and longer phrases win ties). Dictionaries without context constraints keep the flat matcher with zero overhead, inline `[[…]]` overrides still take precedence per occurrence, and contextual rules round-trip cleanly in JSON exports and as `vs:preceded-by` / `vs:followed-by` attributes (`xmlns:vs="https://voicestudio.sh/ns/pls"`) in W3C PLS exports.

The dictionary file picker supports UTF-8 and UTF-16 with a byte-order mark.

**CMU phoneme lowering and fallback.** Enabled CMU ARPABET entries (such as `B EY1 S`) are validated on save against the 39 standard ARPABET phonemes (15 vowels with optional `0-2` stress, 24 unstressed consonants), returning the offending token(s) on invalid input, and lower automatically to inline bracketed markup (`[B EY1 S]`) on OmniVoice engines (`omnivoice`, `omnivoice-subprocess`, and `omnivoice-gguf`), including contextual `preceded_by` / `followed_by` matches. When a term carries both a CMU entry and a respelling fallback in the same scope, OmniVoice uses the phoneme markup while other engines fall back cleanly to the respelling (`list_backends()` exposes each adapter's `phoneme_formats`). Unsupported notations (such as IPA on all engines or CMU on non-OmniVoice engines) are never injected into the grapheme stream; `/pronunciation/test` accepts an optional `engine`, returns `engine` and `phoneme_formats`, filters `inert_entries` to terms actually matching the tested sentence (honoring context, ignoring inline `[[…]]` overrides, and deduplicating across scopes under Unicode regex equivalence), and Settings surfaces the active engine capability while suppressing contradictory "No entries match" text when an entry is inert. Long-text chunking (`chunked_tts`) preserves `[…]` tags across Unicode whitespace and hard cuts without splitting Unicode combining marks (diacritics, harakat, Indic matras, or NFD accents). Note: CMU ARPABET targets English phonology; non-English native words and English loanwords whose local pronunciation requires non-English consonants (such as retroflex stops in Urdu, Hindi, or Bengali vs soft dental reads of English `D`/`T`) should use language-scoped (`ur`/`hi`/`bn`) or per-voice (`This voice` / `profile_id`) native-script respellings/diacritics—which automatically override a global `*` CMU rule—while contextual respelling remains available for short English homographs where a model favors respelling.

Only recognized speech controls (`[pause …]`, `[slow]`/`[fast]`/`[emphasis]`/`[spell]`, `[voice:…]`, `[emotion:…]`), reaction tags and upper-case phoneme markup are protected from the dictionary; other bracketed text such as `[read]` is matched like any text (inside it, only respellings apply, so brackets never nest). A saved term that is itself a whole tag, such as `[breath]`, still replaces it. History, locked-take transcripts and Convert replies keep the readable text, never lowered phoneme markup. A take whose own script holds phoneme markup is transcribed from its audio when locked. The dictionary **Test** box follows synthesis: the same text cleanup, the active engine, and `OMNIVOICE_PRONUNCIATION=0`. Importing a backup still accepts CMU rows saved before strict validation; they are listed as not applied until edited.

Spoken text is normalized first, then saved respellings, supported phonemes, and explicit inline
overrides are resolved before sentence splitting or synthesis. Replacements are
not processed a second time. Async speech requests read the current saved
entries off the event loop, so a slow dictionary read does not stall other
requests. Dub and batch dubbing keep one snapshot throughout a render, including native-batch
fallbacks and retries, so editing the dictionary affects the next render.
Dub's **Regen changed** compares the effective spoken text: an edited saved
entry regenerates only lines whose speech changes, while unrelated
voices, terms and explicit inline overrides retain their cached audio.
Phone greeting caches use that same prepared speech, so a changed entry
refreshes the affected greeting without reapplying substitutions during synthesis.
Removing a whole line with an inline or saved respelling keeps its Dub slot
silent and replaces its older cached speech without invoking TTS. Long
respellings receive the same synthesis time budget as equivalent typed speech.
API clients using `/tools/incremental` pass the same `language` as the Dub
request when it differs from the track's `lang` code (for example, `Auto`
speech in an `en` track); per-segment `target_lang` still takes precedence.
`OMNIVOICE_PRONUNCIATION=0` disables saved entries across these routes while
keeping inline overrides active. Generate's `pronounce=false` disables saved
entries for that request only. An unavailable dictionary falls back to normal
text preparation and inline overrides.

Pronunciation dictionary matching uses Unicode case-insensitive literal matches. A term matches whole words only, and vowel signs and accents count as part of the word, so `मत` leaves `कीमत` alone; scripts written without spaces also match inside a sentence. Each matched term uses its own respelling; distinct terms such as Straße and STRASSE can have different respellings. Longer terms win overlaps, and later equal-length case variants retain precedence. Because that precedence follows entry order, reordering such variants re-renders cached longform chapters; reordering unrelated entries does not.

### Default engine (VoiceStudio)

**Non-verbal tags.** The bundled model natively tokenizes 13 reaction tags
(`omnivoice/models/omnivoice.py`, `_NONVERBAL_PATTERN`) — the ⊕ Insert button
at the corner of the Script box offers them all while this engine is active:

`[laughter]` `[sigh]` `[confirmation-en]` `[question-en]` `[question-ah]`
`[question-oh]` `[question-ei]` `[question-yi]` `[surprise-ah]`
`[surprise-oh]` `[surprise-wa]` `[surprise-yo]` `[dissatisfaction-hnn]`

Honest expectations: `[laughter]` and `[sigh]` are the broadly useful ones;
most of the interjection variants (`-ah`, `-yi`, `-hnn`) are tuned for
Mandarin-flavored speech. How convincingly a tag renders varies with the
voice — a tag that lands great on one reference clip can come out subdued on
another. There is **no intensity control**, and **no `[breath]` tag** in this
set.

**Whispering.** `whisper` is the one delivery style the instruct validator
accepts (the taxonomy is Gender / Age / Pitch / Style / Accent / Dialect —
see [voice-design.md](voice-design.md)). `[happy]` / `[sad]`-style emotion
direction is **not** something the base model takes.

**Sampling knobs + seed.** The Voice workspace **and the Audiobook tab** each
carry a Production Overrides panel exposing the sampling surface (defaults in
parentheses; details in [generation-parameters.md](generation-parameters.md)):

- `position_temperature` (5.0) and `class_temperature` (0.0) — 0 is greedy;
  higher is more random, which means more expressive variation *and* more
  artifacts.
- `num_step` — Voice and Design default to the engine's best quality (32 for
  OmniVoice, see [audio-quality.md](audio-quality.md)) and offer faster settings
  only when a take is measured to be slow; Audiobook renders default to 32,
  overridable in the Audiobook panel. Fewer steps = rougher, occasionally more
  "human-sounding" edges.
- **Seed** — unpinned by default, so every render differs. The history rail
  shows the seed each take used; "Keep this seed" (Design tab) or locking a
  profile from history pins reference + seed, making the voice
  bit-reproducible. The Audiobook panel also takes a book-level seed directly.
- `postprocess_output` (on) — removes long silences from the output. Turn it
  off when the silence *is* the performance.

The Audiobook panel adds two additional production controls:
IndexTTS2 emotion (also available in Voice Cloning; see below), and **Vary repeated lines** — a cache opt-out
that gives every identical line its own take instead of replaying one recording
(off by default, so books stay byte-reproducible unless you ask for variety).

**Joins between lines.** Every engine pads each render with its own lead-in and
tail, from tens to hundreds of milliseconds, so the pauses you hear between lines
are whatever the engine happened to add. The Audiobook and Stories production
controls make that explicit: **Trim engine silence** cuts everything quieter than
-40 dBFS from both ends of each render (keeping 40 ms), **Gap between lines**
and **Gap between paragraphs** then insert exactly the silence you choose, up to
5 seconds each. With both gaps at zero and trimming off, joins are the old hard
joins and cache keys are unchanged, including renders that use a seed or
emotion override, so existing books are not re-rendered. An explicit `[pause]`
replaces the line gap after its line instead of adding to it. Markup that splits
one line (`[slow]`, `[fast]`, `[emphasis]`, `[spell]`) is still one line: there
is no gap inside it, except that a blank line at the split gets the paragraph gap.
A `[voice:NAME]` change is a line boundary and gets the line gap. A paragraph gap
above zero renders the paragraphs of a line as separate engine calls; at zero a
line is one call, exactly as before. The join stage adds at most 15 minutes of
silence to a chapter; a request beyond that fails before any synthesis or cache
read, with a message to lower the gaps or split the chapter. Values around 250 ms
for lines and 350 ms for paragraphs suit most narration, but they are explicit
choices: the defaults are 0.

**Longform-only tags.** Audiobook and Stories additionally parse
`[voice:NAME]` for multi-voice scripts and `[emotion:TEXT]` for per-line
emotion (`backend/services/longform_parser.py`). These are not parsed on the
Voice page. SSML-lite (`[slow]`, `[fast]`, `[emphasis]`, `[spell]`) works
everywhere; see [Every engine](#every-engine).

### Per-line emotion (Audiobook and Stories)

Select the words to direct. In Stories, choose **Emotion · Reactions** above the
script, or open the line’s tone and speed controls, then choose **Emotion**. In Audiobook, choose **Emotion** in the
script toolbar. Type inside the empty tag. A selection gets a reset tag
after it. With no selection the direction starts at the cursor. Stories
offers reaction buttons for the selected engine, including `[breath]` on
CosyVoice 3.

These workspaces use saved voices. For Caramel-2’s built-in voices and
six preset tones, use **Voice → Clone**. To narrate a book or story with
a saved voice, switch to a model that supports cloning.

`[emotion:TEXT]` gives the text after it a delivery direction, written in your
own words, so one line can be scared and the next excited:

```
[voice:Mara] [emotion:quietly terrified] Did you hear that?
[emotion:] It was only the wind.
[voice:Cole] [emotion:amused] You always say that.
```

- It lasts until the next `[emotion:]`, and an empty `[emotion:]` goes back
  to the book's default. Every `[voice:]` switch and every chapter start
  neutral, so one character's mood never carries into the next character's
  line. In Stories, each line starts neutral, and line previews and stem
  exports apply the tag the same way as the full render.
- The tag is never read aloud, on any engine or on the phone apps. It is
  case-insensitive, at most 200 characters, and cannot contain brackets.
- A change of emotion inside a line splits it into separate renders that join
  with no gap, like `[slow]`. Each render is spoken on its own, so a sentence
  split mid-way loses its natural intonation: put one tag at the start of a
  line or sentence.
- How it is applied depends on the engine: IndexTTS2 takes it as its emotion
  description (at the book's emotion strength, or 0.6), replacing the book-level
  emotion for that line; CosyVoice 3 and VoxCPM2 add it to the voice's written
  direction. Other engines skip it, and the script checks say so.
- IndexTTS2 reduces the description to its eight emotions (happy, angry, sad,
  afraid, disgusted, melancholic, surprised, calm), so only the emotional part
  is applied: `[emotion:terrified, whispering]` sounds afraid at normal volume.
- Speaking styles such as whispering come from the **voice**, not the tag. For
  a frightened whisper: design a voice on the default engine with the Style
  `whisper`, save it and click **Lock voice identity** (IndexTTS2 clones from
  the locked take's audio), cast it to a character in **Cast**, then render with
  IndexTTS2, which keeps the reference's whispered delivery and adds the
  emotion: `[voice:Whisperer] [emotion:terrified] Did you hear that?`
- CosyVoice 3 applies a tag through its instruction mode, which takes delivery
  from the words alone and ignores the reference clip's delivery. A tagged
  line can therefore sound less like the cloned voice than an untagged one, and
  a whispered reference voice speaks normally. Style words such as
  "whispering" were not followed in testing; emotion words fare better.
- Lines without the tag keep their cached audio; a tagged line renders once
  and is cached like any other.

### Fish Audio Drama 3 (opt-in)

Choose [Drama 3](engines/audio-cpp.md) and supply a reference recording with
its transcript. Add a cue in the script immediately before the words it
affects. Try `[surprised] Whoa! [short pause] Where did that come from?`.
The **Insert** menu offers examples. You can also type a cue directly.
The separate **Emotion** controls are unavailable for this engine.
Timing and delivery vary by voice, wording and seed.

### CosyVoice 3 (opt-in)

The most direct paralinguistic control in the app, if you're willing to
install it. CosyVoice 3 honors, inline in the text:

- `[breath]` — an audible breath, exactly where you put it
- `[laughter]`
- `<strong>word</strong>` — emphasis

plus **natural-language instruct** ("speak with a Sichuan accent", "sound
exhausted") — the backend appends the model's required `<|endofprompt|>`
terminator for you (`backend/services/tts_backend.py`,
`CosyVoiceBackend`). In **Voice Cloning**, open **Emotion** and write the
direction in **Delivery direction**; it reaches the model as written. The API
takes the same text as the `instruct` form field of `POST /generate` (or
`/ws/tts`).

Setup: clone + install [CosyVoice](https://github.com/FunAudioLLM/CosyVoice)
(non-trivial: `git clone --recursive`, its requirements, SoX), then set
`OMNIVOICE_COSYVOICE_MODEL` to the model directory and select it in
Model Catalogue. CUDA or CPU; MPS is unverified upstream.

### VoxCPM2 (opt-in)

VoxCPM2's native convention is an instruct prefix inside the text itself:
`(speaking fast, out of breath) I can't stop now.` The app maps the
`instruct` field onto that prefix (`backend/services/tts_backend.py`,
`VoxCPM2Backend.generate`), and because the convention is literally in-text,
typing the parenthetical at the start of your text works too. In **Voice
Cloning**, **Emotion → Delivery direction** fills that field for a cloned
voice. Treat it as guidance, not a guarantee — adherence varies by voice and
language.

### IndexTTS2 (opt-in)

The only engine with **graded** emotion control: an 8-value emotion vector
(happy, angry, sad, afraid, disgusted, melancholic, surprised, calm), an
emotion *reference clip* whose delivery is mimicked (with a blend strength),
or a natural-language emotion description.

In **Voice Cloning**, select IndexTTS2 and open the **Emotion** (heart-pulse)
button beside Voice controls. The default is **Off**. Choose **Description**
for a free-form emotion instruction with an intensity slider (0–0.6, the
recommended maximum for text emotion in IndexTTS2), or choose **Sliders** for
the eight individual emotion weights (0–1), or choose **Reference recording**
to transfer delivery from a different saved voice and set the strength. The
main reference audio continues to define the speaker's voice.

The **Audiobook** tab's Production Overrides also support the description and
intensity; with any other engine those two fields stay visible but disabled. The multipart **`POST /generate`** API accepts either `emo_text`
plus optional `emo_alpha`, `emo_vector` as a JSON array of exactly eight
finite numbers between 0 and 1, or `emo_profile_id` for a saved recording with
optional `emo_alpha`. Mixing methods, supplying intensity without an emotion
source that supports it, or choosing an unsupported engine returns HTTP 422 before
loading any model. Classic audio responses and NDJSON streaming previews
(`stream=true`) pass the same emotion controls to the engine.

The WebSocket API `/ws/tts` also accepts an independent emotion reference
clip (`emo_audio`, alongside the other controls;
`backend/api/routers/tts_stream.py`).

## Breaths, specifically

The honest answer to *"how do I invoke a sharp inhale on demand?"*:

**On the default engine — you can't yet, not directly.** There is no
`[breath]` or `[inhale]` token in its tag set; `[sigh]` is the nearest
neighbor and it's an exhale. An engine-agnostic breath/reaction tag layer is
spec'd ([specs/01-expressive-tts.md](specs/01-expressive-tts.md)) but not
shipped — see below.

**The direct route: CosyVoice 3.** Its `[breath]` tag puts an audible breath
exactly where you type it. If on-demand breaths matter to your work, this is
the supported path today.

**The coax-it recipe (default engine).** Breaths *can* be elicited — this is
exactly what v0.3.9 was doing by accident. Roughly in order of effectiveness:

1. **Put the breathing in the reference clip.** Record 8–15 s of yourself (or
   your speaker) genuinely winded — audible inhales between phrases. The
   clone mirrors the delivery. This alone gets most of the way there.
2. **Write for it.** Short gasping fragments with pauses:
   `I can't… [pause 300ms] I can't keep… [pause 200ms] keep running.`
3. **Turn off `postprocess_output`** (Production Overrides — Voice tab *or*
   Audiobook tab) so the silences — where breath artifacts live — aren't
   trimmed away.
4. **Add randomness, then farm takes.** Raise `class_temperature` to 0.3–0.7
   (default is 0, fully greedy) and regenerate a few times — the seed is
   unpinned, so each take differs. Both controls live in the same Production
   Overrides panel, so this whole recipe now works for an audiobook chapter
   (audition it with the per-chapter Preview button), not just a single Voice
   render. In a book, the **Vary repeated lines** toggle farms takes across
   repeated lines automatically.
5. **Keep the winner.** When a take breathes right, its seed is on the
   history entry — lock the profile from there (or set the Audiobook panel's
   book-level seed) and every future generation uses the same reference + seed.

Tradeoffs, stated plainly: temperature cuts both ways (the same randomness
that produces a great gasp produces slurred words and timbre drift), takes
are non-repeatable until you pin the seed, and postprocess-off keeps *all*
long silences, wanted or not. This is a workaround, not a feature — which is
why the feature is spec'd.

## Why v0.3.9-style random breaths faded

Users of v0.3.9 remember outputs that would spontaneously breathe, gasp, and
rustle — and noticed v0.3.15+ is smooth. Those breaths were never a feature:
they were uncontrolled sampling variance (unpinned seed + the default
`position_temperature` of 5.0) surviving an output chain that was, at the
time, less tidy. Then the chain got deliberately cleaner:

- **v0.3.12** — the mastering pre-stage was cut down to highpass + compressor
  after a field report of hidden echo; every generation had been getting a
  small room reverb baked in, which made outputs sound roomier and
  breathier (#986).
- **Silence post-processing** (`postprocess_output`, default on) removes long
  silences — the gaps where stray breath noise lived.
- **v0.3.16** — VoxCPM2 reference clips get edge-silence trimming before
  conditioning, and outputs get a trailing-silence trim (#1055), so that
  engine stopped inheriting dead air and its artifacts.

Net effect: the default output is now clean by design, and expressiveness is
becoming something you *ask for* (tags, instruct, the recipe above) rather
than something that happens to you.

## What's coming

[Spec 01 — Expressive TTS](specs/01-expressive-tts.md) defines the plan: one
engine-agnostic tag surface (`[excited]`, `[whispers]`, reaction tags like
`[breath]`) that lowers to whatever the active engine can really do and
**visibly degrades** where it can't, plus an Expression panel (emotion
dropdown + intensity + emotion-reference clip) everywhere in the UI. The
pronunciation phases have shipped (dictionary + `[[…]]` overrides), and so
has the capability disclosure: Voice Cloning's **Emotion** button and the
Audiobook emotion fields appear on every engine and say what the active one
can do, and the Insert menus offer only the tags it renders. Per-line emotion
in Audiobook and Stories has shipped as `[emotion:TEXT]` (see
[Per-line emotion](#per-line-emotion-audiobook-and-stories)). Still spec'd,
not shipped: emotion inside a single Voice Cloning take and engine-agnostic
named emotion tags such as `[excited]`. No
promised date — when each lands, this page gets updated in the same PR.

Omitted API join options keep legacy hard joins (zero gaps, no edge trim).
Clients enable seamless joins by sending their chosen gaps and trim explicitly.

## Engines without a speed control

`[slow]`, `[fast]`, `[emphasis]` and the speed setting do not change the pace of
VoxCPM2, CosyVoice (PyTorch), audio.cpp (all models), PocketTTS, dots.tts,
Confucius4-TTS, MOSS-TTS-Nano, MOSS-TTS 1.5 and OmniVoice GGUF: the line is
spoken at normal speed. A tag still splits the text into separate parts, so a
requested `duration` for the whole take is dropped. Qwen3-TTS on CUDA refuses
them. `GET
/v1/audio/capabilities` leaves the three tags out for all of these engines.
