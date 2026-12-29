/**
 * SSML-LITE (client port) of backend/services/ssml_lite.py.
 *
 * Parity is no longer kept by hand: the canonical longform grammar (#27) is
 * exercised end-to-end by the shared golden corpus in
 * tests/fixtures/longform_parser_cases.json, asserted byte-for-byte against
 * BOTH this port (via longformParser.js → storyToSpans) and the Python parser.
 * A drift between the two SSML impls fails one of those two suites.
 *
 * Splits one narration line into ordered prosody segments so the Stories Editor
 * compiles the same `[slow]/[fast]/[emphasis]/[spell]` markup the Audiobook
 * backend parser honours. Pure; no deps.
 *
 *   parseSsmlLite(text, openTags?) -> [{ text, speed, spell, emphasis }, …]
 *
 * Plain text → one segment {speed:null, spell:false, emphasis:false}. Tags nest
 * (innermost wins per property); an unclosed tag runs to end-of-line; a stray
 * close is ignored; adjacent identical-prosody segments merge. `openTags` holds
 * the tags already open before `text` and is updated in place, so a caller that
 * splits a line at a pause keeps its tags open across the split.
 */
export const SLOW_SPEED = 0.85;
export const FAST_SPEED = 1.15;
const EMPHASIS_SPEED = 0.92;

const TAGS = {
  slow: { speed: SLOW_SPEED, spell: null, emphasis: null },
  fast: { speed: FAST_SPEED, spell: null, emphasis: null },
  emphasis: { speed: EMPHASIS_SPEED, spell: null, emphasis: true },
  spell: { speed: null, spell: true, emphasis: null },
};

// Fixed-literal alternation, no quantifier overlap → linear-time (ReDoS-safe).
const TAG_RE = /\[(\/?)(slow|fast|emphasis|spell)\]/gi;

/**
 * Mirror of OpenTags: the tags open at one point of a line. Remembers where each
 * tag was opened, per name, so a step's cost does not grow with unclosed tags.
 */
export class OpenTags {
  constructor() {
    this.opened = new Map(Object.keys(TAGS).map((name) => [name, []]));
    this.count = 0;
  }

  open(name) {
    this.opened.get(name).push(++this.count);
  }

  /** Close the nearest matching open tag; an unmatched close is ignored. */
  close(name) {
    this.opened.get(name).pop();
  }

  /** The effective properties: a later (inner) tag overrides what it sets. */
  props() {
    let speed = null;
    let spell = false;
    let emphasis = false;
    const stillOpen = [...this.opened].filter(([, at]) => at.length);
    stillOpen.sort(([, a], [, b]) => a[a.length - 1] - b[b.length - 1]);
    for (const [name] of stillOpen) {
      const spec = TAGS[name];
      if (spec.speed !== null) speed = spec.speed;
      if (spec.spell !== null) spell = !!spec.spell;
      if (spec.emphasis !== null) emphasis = !!spec.emphasis;
    }
    return { speed, spell, emphasis };
  }
}

export function parseSsmlLite(text, openTags = new OpenTags()) {
  if (!text) return [];
  if (!text.includes('[')) return [{ text, ...openTags.props() }];

  const segments = [];
  let last = 0;

  const emit = (chunk) => {
    if (!chunk) return;
    const props = openTags.props();
    const prev = segments[segments.length - 1];
    if (
      prev &&
      prev.speed === props.speed &&
      prev.spell === props.spell &&
      prev.emphasis === props.emphasis
    ) {
      prev.text += chunk;
      return;
    }
    segments.push({ text: chunk, ...props });
  };

  const re = new RegExp(TAG_RE.source, TAG_RE.flags);
  let m;
  while ((m = re.exec(text)) !== null) {
    emit(text.slice(last, m.index));
    last = m.index + m[0].length;
    const isClose = m[1] === '/';
    const name = m[2].toLowerCase();
    if (isClose) {
      openTags.close(name);
    } else {
      openTags.open(name);
    }
  }
  emit(text.slice(last));
  return segments;
}

// Grapheme clusters when the runtime has them (so ZWJ emoji, flags and
// combining marks stay whole); otherwise code points. Never UTF-16 code
// units, which tear surrogate pairs into lone surrogates.
const graphemes =
  typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function'
    ? new Intl.Segmenter(undefined, { granularity: 'grapheme' })
    : null;

function splitCharacters(text) {
  return graphemes ? Array.from(graphemes.segment(text), (part) => part.segment) : Array.from(text);
}

/** Space out a run for [spell]: "USA" → "U S A". */
export function spellOut(word) {
  // Per token, so separate jamo or letters never fuse across a space.
  return (word || '').split(/\s+/).filter(Boolean).flatMap(splitCharacters).join(' ');
}
