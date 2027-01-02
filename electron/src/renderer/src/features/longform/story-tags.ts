import type { EngineBackend } from '@/lib/api/types';
import { expressionCaps } from '@/lib/expression';

/** Engines that take any written cue in brackets, not only the tags they list. */
const FREE_FORM_ENGINES = new Set(['audiocpp-drama3']);

// `[[…]]` is a pronunciation override, so it is matched first and skipped.
const BRACKETS = /\[\[[^\]]{0,256}\]\]|\[[^\][\n]*\]/g;
// Markup the script parser handles itself (services/longform_parser.py, ssml_lite).
const CONTROL =
  /^\[(?:\s*pause(?:\s+\d+(?:\.\d+)?(?:\s*(?:ms|s))?)?\s*|emotion:[^\][]*|\/?(?:slow|fast|emphasis|spell))\]$/i;
const isControl = (tag: string) => CONTROL.test(tag) || /^\[voice:[^\][]*\]$/.test(tag);
// `[HH AH0 L OW1]`: one spelled-out word, by the grammar in services/cmu_arpabet.py.
const PHONEME =
  '(?:(?:AA|AE|AH|AO|AW|AY|EH|ER|EY|IH|IY|OW|OY|UH|UW)[0-2]?|' +
  'B|CH|D|DH|F|G|HH|JH|K|L|M|N|NG|P|R|S|SH|T|TH|V|W|Y|Z|ZH)';
const PHONEMES = new RegExp(`^\\[${PHONEME}(?: ${PHONEME})*\\]$`);
// `[1]` or `[…]` is text, not a direction.
const DIRECTION = /^\[\s*\p{L}[^\][]{0,60}\]$/u;

/** The nearest reactions for common stage directions, best first. */
const NEAREST: readonly (readonly [RegExp, readonly string[]])[] = [
  [
    /^(?:frustrat|annoy|offend|ang(?:er|ry)|irritat|upset|disappoint|disgust|grumpy|mad$)/,
    ['[dissatisfaction-hnn]', '[sigh]'],
  ],
  [/^(?:sigh|sad|tired|bored|reliev|exhaust|resign)/, ['[sighing]', '[sigh]', '[breath]']],
  [
    /^(?:shock|surpris|amaz|astonish|gasp|stunned)/,
    ['[surprised]', '[surprise-wa]', '[surprise-oh]'],
  ],
  [/^(?:laugh|giggl|chuckl|amus)/, ['[laughter]', '[laughing]']],
  [/^(?:confus|curious|question|puzzl|wonder)/, ['[curious]', '[question-en]']],
  [/^(?:agree|nod|confirm)/, ['[confirmation-en]']],
  [/^(?:breath|inhal|exhal)/, ['[breath]', '[sigh]']],
];
const PACE: readonly (readonly [RegExp, 'fast' | 'slow'])[] = [
  [/^(?:quick|fast|rush|hurr)/, 'fast'],
  [/^slow/, 'slow'],
];

export interface UnsupportedTag {
  tag: string;
  /** What to write instead for this engine, best first; may be empty. */
  suggestions: string[];
}

/** Each distinct direction in `text` the engine would read aloud as words. */
export function unsupportedTags(
  text: string,
  engine: EngineBackend | null | undefined,
): UnsupportedTag[] {
  if (!engine || !text.includes('[') || FREE_FORM_ENGINES.has(engine.id)) return [];
  const caps = expressionCaps(engine);
  const supported = new Set(caps.tags.map((tag) => tag.toLowerCase()));
  const found = new Map<string, UnsupportedTag>();
  for (const [tag] of text.matchAll(BRACKETS)) {
    const key = tag.toLowerCase();
    if (found.has(key) || supported.has(key) || isControl(tag)) continue;
    if (PHONEMES.test(tag) || !DIRECTION.test(tag)) continue;
    const word = key.slice(1, -1).trim();
    const pace = PACE.find(([pattern]) => pattern.test(word))?.[1];
    const suggestions = pace
      ? [`[${pace}]`]
      : caps.emotion === 'graded' || caps.emotion === 'direction'
        ? [`[emotion:${word}]`]
        : (NEAREST.find(([pattern]) => pattern.test(word))?.[1] ?? []).filter((near) =>
            supported.has(near),
          );
    found.set(key, { tag, suggestions });
  }
  return [...found.values()];
}

/** `text` with every `tag` replaced, or removed when `next` is empty. */
export function replaceTag(text: string, tag: string, next: string): string {
  const same = (part: string) => part.toLowerCase() === tag.toLowerCase();
  const pace = /^\[(fast|slow)\]$/.exec(next)?.[1];
  let out = '';
  let last = 0;
  for (const match of text.matchAll(BRACKETS)) {
    if (!same(match[0])) continue;
    out += text.slice(last, match.index);
    last = match.index + match[0].length;
    if (pace) {
      // A pace wraps words: up to the next tag, or the end of the line.
      const rest = text.slice(last);
      const words = rest.slice(0, /[[\n]/.exec(rest)?.index ?? rest.length);
      const spoken = words.trim();
      if (spoken) out += `[${pace}]${spoken}[/${pace}]${/\s*$/.exec(words)?.[0] ?? ''}`;
      last += words.length;
    } else if (next) out += next;
    // Keep the only separator between two words, including across adjacent tags.
    else if (!out || /\s$/.test(out)) last += /^[ \t]*/.exec(text.slice(last))?.[0].length ?? 0;
  }
  return out + text.slice(last);
}

/** Whether the engine acts on `tag`, rather than speaking or skipping it. */
function performed(tag: string, engine: EngineBackend): boolean {
  const caps = expressionCaps(engine);
  if (/^\[emotion:/i.test(tag)) return caps.emotion === 'graded' || caps.emotion === 'direction';
  if (isControl(tag)) return true;
  if (caps.tags.some((known) => known.toLowerCase() === tag.toLowerCase())) return true;
  return FREE_FORM_ENGINES.has(engine.id) && DIRECTION.test(tag);
}

export interface TagPiece {
  text: string;
  /** `works`: the engine performs it. `spoken`: it would be read aloud. */
  tag?: 'works' | 'spoken';
}

/** `text` cut into plain words and tags, for colouring the tags. */
export function markTags(text: string, engine: EngineBackend | null | undefined): TagPiece[] {
  if (!engine || !text.includes('[')) return [{ text }];
  const spoken = new Set(unsupportedTags(text, engine).map(({ tag }) => tag.toLowerCase()));
  const pieces: TagPiece[] = [];
  let last = 0;
  for (const match of text.matchAll(BRACKETS)) {
    const tag = spoken.has(match[0].toLowerCase())
      ? 'spoken'
      : performed(match[0], engine)
        ? 'works'
        : undefined;
    if (!tag) continue;
    pieces.push({ text: text.slice(last, match.index) }, { text: match[0], tag });
    last = match.index + match[0].length;
  }
  pieces.push({ text: text.slice(last) });
  return pieces.filter((piece) => piece.text);
}
