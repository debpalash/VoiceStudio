/**
 * parseScript — turn pasted prose or a screenplay into attributed lines.
 *
 * Three formats are recognised:
 *   0. Tagged script: `[Alice] dialogue` / `[Bob] dialogue` (podcast/audiobook
 *      style, #487) — auto-detected and parsed by `parseTaggedScript`.
 *   1. Screenplay:  `NAME: dialogue`            → { speaker: NAME, text }
 *   2. Prose:       narration with "quoted" bits → narration goes to the
 *                   Narrator; each quote is attributed to a nearby dialogue
 *                   tag ("said the fox" / "the fox asked").
 *
 * Returns an ordered array of { speaker, text }. Pure + testable; the caller
 * maps speakers → cast members (autoCast). Speaker "Narrator" is the default.
 */

const TAG_VERBS =
  'said|asked|replied|answered|whispered|shouted|murmured|cried|added|continued|' +
  'muttered|exclaimed|called|yelled|laughed|sighed|began|growled|responded|declared';

/** Normalise a raw captured name → Title Case, drop a leading "the"/punctuation. */
export function normalizeSpeaker(raw) {
  let s = String(raw || '')
    .trim()
    .replace(/^the\s+/i, '')
    .replace(/[.,!?:;"'“”’]+$/g, '')
    .trim();
  if (!s) return 'Narrator';
  return s
    .split(/\s+/)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
    .join(' ');
}

// "said our host" / "her mother asked": skip the determiner, keep the noun.
const DET = '(?:(?:the|a|an|our|my|his|her|their|your)\\s+)?';

// Letters of any script: an ASCII class cuts "Renée said" down to "e said".
const NAME = "(\\p{L}[\\p{L}\\p{M}'’-]*)";
// Start only at a word's first letter, so a long unspaced run is scanned once.
// An opening quote or dash ("'Alice' said") does not count as part of the word.
const WORD_START = "(?=\\p{L})(?<![\\p{L}\\p{M}]['’-]*)";

function attributionName(before, after) {
  const V = TAG_VERBS;
  const tests = [
    new RegExp(`^[\\s,]*(?:${V})\\s+${DET}${NAME}`, 'iu'), // "," asked the fox
    new RegExp(`^[\\s,]*${DET}${NAME}\\s+(?:${V})`, 'iu'), // "," the owl said
  ].map((re) => after.match(re));
  const before2 = [
    new RegExp(`${WORD_START}${DET}${NAME}\\s+(?:${V})\\s*(?:[,:]\\s*)?$`, 'iu'), // The fox asked,
    new RegExp(`(?:${V})\\s+${DET}${NAME}\\s*(?:[,:]\\s*)?$`, 'iu'), // asked the fox,
  ].map((re) => before.match(re));
  const hit = [...tests, ...before2].find(Boolean);
  return hit ? hit[1] : null;
}

// ── Tagged-script format: `[Name] dialogue` (#487) ──────────────────────────
//
// Inline markers like [pause], [pause 500ms], [voice:ID], [fast], [spell] must
// NOT be mistaken for speaker tags. A speaker tag is a `[...]` at line start
// whose bracket content has no `:` (rules out [voice:…]) and whose first word
// isn't a reserved marker keyword. Everything the parser emits keeps the same
// { speaker, text } shape as parseScript, so autoCast works unchanged.
const _RESERVED_MARKERS = new Set([
  'pause',
  'voice',
  'fast',
  'slow',
  'spell',
  'laughter',
  'sigh',
  'breath',
  'whisper',
  'emphasis',
  'em',
  'break',
]);
const _SPEAKER_TAG = /^\s*\[([^\]:]+)\]\s*(.*)$/;

function _isSpeakerTag(name) {
  const trimmed = String(name || '').trim();
  if (!trimmed) return false;
  const first = trimmed.toLowerCase().replace(/^\//, '').split(/\s+/)[0];
  return !_RESERVED_MARKERS.has(first);
}

/** True when the text uses `[Name]` speaker tags (so parseScript routes here). */
export function hasSpeakerTags(text) {
  return String(text || '')
    .split(/\r\n?|\n/)
    .some((line) => {
      const m = line.match(_SPEAKER_TAG);
      return !!(m && _isSpeakerTag(m[1]));
    });
}

/**
 * Parse a `[Name] …` tagged script into ordered { speaker, text } lines.
 * A speaker's block runs until the next `[Name]` tag (multi-line dialogue is
 * joined). Any prose before the first tag is attributed to the Narrator.
 */
export function parseTaggedScript(text) {
  const out = [];
  const src = String(text || '')
    .replace(/\r\n?/g, '\n')
    .trim();
  if (!src) return out;

  let cur = { speaker: 'Narrator', parts: [] };
  const flush = () => {
    const t = cur.parts.join('\n').trim();
    if (t) out.push({ speaker: cur.speaker, text: t });
    cur = { speaker: cur.speaker, parts: [] };
  };

  for (const line of src.split('\n')) {
    const m = line.match(_SPEAKER_TAG);
    if (m && _isSpeakerTag(m[1])) {
      flush();
      cur.speaker = normalizeSpeaker(m[1]);
      if (m[2] && m[2].trim()) cur.parts.push(m[2].trim());
    } else if (line.trim()) {
      cur.parts.push(line.trim());
    }
  }
  flush();
  return out;
}

const FIRST_PERSON = new Set(['i', 'me', 'my', 'we', 'us', 'our']);
const PRONOUNS = new Set([
  'he',
  'she',
  'they',
  'him',
  'her',
  'his',
  'them',
  'their',
  'you',
  'your',
  'it',
  'one',
  'someone',
]);

/**
 * How a speaker name refers to someone: 'first' for the narrator's own voice
 * (I, we, our), 'other' for a pronoun naming no one (she, him, their), or null
 * for a real name. Older auto-casts stored such words as cast members.
 */
export function pronounReference(name) {
  const key = String(name || '')
    .trim()
    .toLowerCase();
  if (FIRST_PERSON.has(key)) return 'first';
  if (PRONOUNS.has(key)) return 'other';
  return null;
}

const SCREENPLAY_LINE = /^(\p{L}[\p{L}\p{M}0-9 ._'’-]{0,30}):\s+(.+)$/u;

/**
 * Decide which `Label:` prefixes are speakers. Any short `Words: text` line
 * matches the screenplay shape, so prose, notes and changelogs ("Smaller
 * install: removed …") would otherwise invent a cast member per line. A label
 * is a speaker when it is written in capitals (screenplay convention), when it
 * labels more than one line, or when it looks like a name (up to three
 * capitalised words, or words in a script without capitals) in text where most
 * lines are labelled.
 */
function screenplayLabels(paras) {
  const counts = new Map();
  let labelled = 0;
  for (const para of paras) {
    const m = para.match(SCREENPLAY_LINE);
    if (!m || /^https?$/i.test(m[1].trim())) continue;
    labelled += 1;
    const key = normalizeSpeaker(m[1]);
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  const dialogue = labelled * 2 >= paras.length;
  return (raw) => {
    const label = raw.trim();
    if (/^https?$/i.test(label)) return false;
    if (/\p{Lu}/u.test(label) && label === label.toUpperCase()) return true;
    if ((counts.get(normalizeSpeaker(label)) || 0) > 1) return true;
    const words = label.split(/\s+/);
    return dialogue && words.length <= 3 && words.every((w) => /^[\p{Lu}\p{Lt}\p{Lo}]/u.test(w));
  };
}

export function parseScript(text) {
  const out = [];
  const src = String(text || '')
    .replace(/\r\n?/g, '\n')
    .trim();
  if (!src) return out;

  // Tagged scripts (`[Alice] …`) are unambiguous — handle them first so a
  // pasted podcast/audiobook script auto-casts without any format toggle (#487).
  if (hasSpeakerTags(src)) return parseTaggedScript(src);

  const paras = src
    .split(/\n\s*\n/)
    .flatMap((p) => p.split(/\n/))
    .map((s) => s.trim())
    .filter(Boolean);

  const isSpeakerLabel = screenplayLabels(paras);
  // "she said" / "he asked" name no one: the quote goes to the most recently
  // named speaker instead of inventing a cast member called "She". First
  // person ("I said") is the narrator's own voice.
  let lastNamed = null;
  const resolveSpeaker = (name) => {
    if (!name) return 'Narrator';
    const reference = pronounReference(name);
    if (reference === 'first') return 'Narrator';
    if (reference === 'other') return lastNamed || 'Narrator';
    const speaker = normalizeSpeaker(name);
    // An explicit NARRATOR: line is not someone a later "she said" refers to.
    if (speaker !== 'Narrator') lastNamed = speaker;
    return speaker;
  };
  for (const para of paras) {
    // 1. Screenplay "NAME: dialogue" (avoid matching URLs like http://…)
    const sp = para.match(SCREENPLAY_LINE);
    if (sp && isSpeakerLabel(sp[1])) {
      // Through resolveSpeaker so a later "she said" refers to this speaker.
      out.push({ speaker: resolveSpeaker(sp[1]), text: sp[2].trim() });
      continue;
    }

    // 2. Prose with quoted dialogue (straight + curly double quotes)
    const quoteRe = /["“„]([^"“”„]+)["”]/g;
    let last = 0;
    let m;
    let found = false;
    const segs = [];
    while ((m = quoteRe.exec(para)) !== null) {
      found = true;
      const before = para.slice(last, m.index);
      const quote = (m[1] || '').trim();
      const after = para.slice(quoteRe.lastIndex);
      if (before.trim()) segs.push({ speaker: 'Narrator', text: before.trim() });
      const name = attributionName(before, after);
      if (quote)
        segs.push({
          speaker: resolveSpeaker(name),
          text: quote,
        });
      last = quoteRe.lastIndex;
    }
    if (!found) {
      out.push({ speaker: 'Narrator', text: para });
      continue;
    }
    const tail = para.slice(last).trim();
    if (tail) segs.push({ speaker: 'Narrator', text: tail });
    out.push(...segs.filter((s) => s.text));
  }
  return out;
}
