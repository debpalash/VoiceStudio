import { isChapterLine } from '@shared/utils/storyExport';
import { isNarrator } from './cast-color';
import type { Character, Line } from './longform-session';
import type { StoryCastCharacter } from '../../../../preload/index.d';

/** A stretch of story text read by one voice: a chapter title, narration, or one quote. */
export interface Span {
  id: string;
  kind: 'heading' | 'narration' | 'quote';
  text: string;
  /** Spans of one paragraph share this, so they can be rejoined when one voice reads them all. */
  paragraph: number;
}

/** A contiguous run of spans sent to the agent together (`to` excluded). */
export interface CastBatch {
  from: number;
  to: number;
  quotes: number;
}

/** A character found in the text, with how much they say. */
export interface FoundCharacter extends StoryCastCharacter {
  lines: number;
  /** Their first line, to recognise them by. */
  sample: string;
}

/** Opening quotation marks and the marks that may close them. */
const CLOSERS: Record<string, string> = {
  '“': '”',
  '„': '“”',
  '«': '»',
  '「': '」',
  '『': '』',
  '"': '"',
};
/** A paragraph that opens with a dash is a line of dialogue in French, Spanish, Russian… */
const DASH = /^[—–―]\s*\S/u;
const WORD = /[\p{L}\p{N}]/u;
/**
 * Quoted words inside a sentence ("they called it “the Beast” and laughed")
 * are not speech: a few words, no punctuation of their own, and the sentence
 * runs straight into and out of them. A short quote that opens the paragraph
 * or follows a finished sentence or a colon (“Help me” he whispered) is speech.
 */
const scareQuote = (before: string, quote: string, after: string) => {
  const inner = quote.slice(1, -1).trim();
  return (
    inner.split(/\s+/).length <= 3 &&
    !/[.!?,…—–-]$/u.test(inner) &&
    /[\p{L}\p{N}]\s*$/u.test(before) &&
    /^\s+[\p{L}\p{N}]/u.test(after)
  );
};

function paragraphSpans(paragraph: string): Array<Pick<Span, 'kind' | 'text'>> {
  if (DASH.test(paragraph)) return [{ kind: 'quote', text: paragraph }];
  const parts: Array<Pick<Span, 'kind' | 'text'>> = [];
  const add = (kind: 'narration' | 'quote', raw: string) => {
    const text = raw.trim();
    if (!text) return;
    const last = parts.at(-1);
    // Stray punctuation between quotes belongs to the line before it.
    if (!WORD.test(text)) {
      if (last) last.text += text;
      return;
    }
    if (kind === 'narration' && last?.kind === 'narration') last.text += ` ${text}`;
    else parts.push({ kind, text });
  };
  let start = 0;
  for (let index = 0; index < paragraph.length; index += 1) {
    const closers = CLOSERS[paragraph[index]];
    if (!closers) continue;
    let end = index + 1;
    while (end < paragraph.length && !closers.includes(paragraph[end])) end += 1;
    // A quote left open runs on into the next paragraph: the rest of this one is speech.
    const quote = paragraph.slice(index, end + 1);
    if (
      end < paragraph.length &&
      scareQuote(paragraph.slice(0, index), quote, paragraph.slice(end + 1))
    ) {
      index = end;
      continue;
    }
    add('narration', paragraph.slice(start, index));
    add('quote', quote);
    start = end + 1;
    index = end;
  }
  add('narration', paragraph.slice(start));
  return parts;
}

/**
 * Story text as the voices that will read it: every quote on its own, the
 * narration around it, and chapter titles. Nothing is reworded, so the lines
 * put back together are the text that came in.
 */
export function splitDialogue(text: string): Span[] {
  const normal = text.replace(/\r\n?/g, '\n').trim();
  // Text with no blank lines keeps one paragraph per line; otherwise a
  // paragraph is a block, and its hard-wrapped lines are one sentence flow.
  const loose = !/\n[ \t]*\n/.test(normal);
  const paragraphs: string[] = [];
  let open: string[] = [];
  const flush = () => {
    if (open.length) paragraphs.push(open.join(' '));
    open = [];
  };
  for (const raw of normal.split('\n')) {
    const line = raw.trim();
    if (!line) flush();
    else if (isChapterLine(line)) {
      flush();
      paragraphs.push(line);
    } else {
      // Each dash-led line is a new reply, even inside a block of wrapped lines.
      if (DASH.test(line)) flush();
      open.push(line);
      if (loose) flush();
    }
  }
  flush();
  const spans: Span[] = [];
  paragraphs.forEach((paragraph, index) => {
    const parts = isChapterLine(paragraph)
      ? [{ kind: 'heading' as const, text: paragraph }]
      : paragraphSpans(paragraph);
    for (const part of parts) spans.push({ ...part, id: `s${spans.length}`, paragraph: index });
  });
  return spans;
}

const NARRATION_CLIP = 480;
const QUOTE_CLIP = 600;

/**
 * What the agent reads of a span. Who is speaking is settled by the words next
 * to a quote, so the middle of a long description is left out.
 */
export function clipForAgent(span: Pick<Span, 'kind' | 'text'>): string {
  if (span.kind === 'quote') return span.text.slice(0, QUOTE_CLIP);
  if (span.text.length <= NARRATION_CLIP) return span.text;
  const half = NARRATION_CLIP / 2;
  return `${span.text.slice(0, half)} … ${span.text.slice(-half)}`;
}

/** Earlier spans shown again with each batch, so a conversation that crosses it keeps its turns. */
export const CAST_CONTEXT = 6;

/**
 * Spans in one batch, context included. Electron main rejects a request with
 * more than 600 passages, so many short paragraphs must close a batch too.
 */
export const MAX_BATCH_PASSAGES = 200;

/**
 * The spans in agent-sized runs. A run with no quote in it is never sent:
 * there is nobody to find.
 */
export function castBatches(
  spans: readonly Span[],
  maxQuotes = 40,
  maxChars = 8_000,
  maxPassages = MAX_BATCH_PASSAGES,
): CastBatch[] {
  // The context spans `batchPassages` adds count against the same limit.
  const ownPassages = Math.max(1, maxPassages - CAST_CONTEXT);
  const batches: CastBatch[] = [];
  let from = 0;
  let quotes = 0;
  let chars = 0;
  const close = (to: number) => {
    if (quotes) batches.push({ from, to, quotes });
    from = to;
    quotes = 0;
    chars = 0;
  };
  spans.forEach((span, index) => {
    const size = clipForAgent(span).length;
    if (
      index > from &&
      (quotes >= maxQuotes || chars + size > maxChars || index - from >= ownPassages)
    )
      close(index);
    chars += size;
    if (span.kind === 'quote') quotes += 1;
  });
  close(spans.length);
  return batches;
}

/** The passages for one batch: a little of what came before, then the batch itself. */
export function batchPassages(
  spans: readonly Span[],
  batch: CastBatch,
  speakers: Readonly<Record<string, string>>,
) {
  const before = spans.slice(Math.max(0, batch.from - CAST_CONTEXT), batch.from).map((span) => ({
    id: span.id,
    kind: 'narration' as const,
    // An already-cast quote is context now: its speaker is known, not asked for.
    text:
      span.kind === 'quote'
        ? `[${speakers[span.id] ?? 'Narrator'}] ${clipForAgent(span)}`
        : clipForAgent(span),
  }));
  const current = spans.slice(batch.from, batch.to).map((span) => ({
    id: span.id,
    kind: span.kind === 'quote' ? ('quote' as const) : ('narration' as const),
    text: clipForAgent(span),
  }));
  return [...before, ...current];
}

const key = (name: string) => name.trim().toLowerCase();
export const narratorName = (name: string) => key(name) === 'narrator';

/** Adds one batch's answer to what is known, keeping the first name and trait seen for each person. */
export function mergeFound(
  known: readonly FoundCharacter[],
  spans: readonly Span[],
  answer: {
    speakers: ReadonlyArray<{ id: string; name: string }>;
    characters: readonly StoryCastCharacter[];
  },
): { characters: FoundCharacter[]; speakers: Record<string, string> } {
  const characters = known.map((character) => ({ ...character }));
  const text = new Map(spans.map((span) => [span.id, span.text]));
  const speakers: Record<string, string> = {};
  for (const { id, name } of answer.speakers) {
    if (narratorName(name)) {
      speakers[id] = 'Narrator';
      continue;
    }
    let character = characters.find((c) => key(c.name) === key(name));
    if (!character) {
      character = { name: name.trim(), lines: 0, sample: text.get(id) ?? '' };
      characters.push(character);
    }
    character.lines += 1;
    speakers[id] = character.name;
  }
  for (const described of answer.characters) {
    const character = characters.find((c) => key(c.name) === key(described.name));
    if (!character) continue;
    character.gender ??= described.gender;
    character.age ??= described.age;
    character.about ||= described.about;
  }
  return { characters, speakers };
}

const FEMALE = /\b(female|woman|women|girl|feminine|lady|mother|she)\b/;
const MALE = /\b(male|man|men|boy|masculine|gentleman|father|he)\b/;
const AGE_WORDS: Record<NonNullable<StoryCastCharacter['age']>, RegExp> = {
  child: /\b(child|kid|little)\b/,
  teen: /\b(teen|teenager|teenage|adolescent)\b/,
  young: /\b(young|youth|youthful)\b/,
  adult: /\b(adult|middle[- ]aged|mature)\b/,
  elderly: /\b(elderly|old|older|senior|aged)\b/,
};

export interface VoiceProfile {
  id: string;
  name: string;
  instruct?: string | null;
  personality?: string | null;
  design_recipe?: string | null;
}

/** How well a saved voice's own description fits a character: above zero is a real match. */
export function voiceFit(character: StoryCastCharacter, profile: VoiceProfile): number {
  const text = [profile.name, profile.instruct, profile.personality, profile.design_recipe]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  const female = FEMALE.test(text);
  const male = MALE.test(text);
  let fit = 0;
  if (character.gender === 'female') fit += female ? 2 : male ? -3 : 0;
  if (character.gender === 'male') fit += male && !female ? 2 : female ? -3 : 0;
  if (character.age && AGE_WORDS[character.age].test(text)) fit += 1;
  return fit;
}

/**
 * A saved voice for each character that has none. Whoever speaks most chooses
 * first, a voice that fits beats one that does not, and no voice is given
 * twice: once the saved voices run out, the rest read in the story's default
 * voice until the user picks.
 */
export function suggestVoices(
  characters: readonly FoundCharacter[],
  profiles: readonly VoiceProfile[],
  taken: readonly string[] = [],
): Record<string, string | null> {
  const used = new Set(taken);
  const picks: Record<string, string | null> = {};
  for (const character of [...characters].sort((a, b) => b.lines - a.lines)) {
    let best: VoiceProfile | null = null;
    let bestScore = -Infinity;
    for (const profile of profiles) {
      // A voice already in use only wins when nothing unused is acceptable.
      const score = voiceFit(character, profile) - (used.has(profile.id) ? 10 : 0);
      if (score > bestScore) {
        best = profile;
        bestScore = score;
      }
    }
    // Better the story's default voice than one that plainly does not fit.
    picks[character.name] = best && bestScore > -3 ? best.id : null;
    if (best && bestScore > -3) used.add(best.id);
  }
  return picks;
}

const slug = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '') || 'char';

/**
 * The detected text as story lines and the cast that reads them. Characters
 * already in the story keep their voices; neighbouring spans of one paragraph
 * that one voice reads become a single line again.
 */
export function castToStory(
  spans: readonly Span[],
  speakers: Readonly<Record<string, string>>,
  found: readonly FoundCharacter[],
  cast: readonly Character[],
  profiles: readonly VoiceProfile[],
  newId: () => string = () => crypto.randomUUID(),
): { cast: Character[]; lines: Line[] } {
  const next: Character[] = cast.map((character) => ({ ...character }));
  const picks = suggestVoices(
    found.filter((f) => !next.find((c) => key(c.name) === key(f.name))?.profileId),
    profiles,
    next.flatMap((c) => (c.profileId ? [c.profileId] : [])),
  );
  const ids = new Map<string, string>();
  for (const character of found) {
    let member = next.find((c) => key(c.name) === key(character.name));
    if (!member) {
      let id = slug(character.name);
      for (let suffix = 2; next.some((c) => c.id === id); suffix += 1)
        id = `${slug(character.name)}-${suffix}`;
      member = { id, name: character.name, profileId: null };
      next.push(member);
    }
    member.profileId ??= picks[character.name] ?? null;
    member.about ||= character.about;
    member.gender ??= character.gender;
    member.age ??= character.age;
    ids.set(character.name, member.id);
  }
  let narrator = next.find(isNarrator);
  const narratorId = () => {
    if (!narrator) {
      narrator = { id: 'narrator', name: 'Narrator', profileId: null };
      next.unshift(narrator);
    }
    return narrator.id;
  };
  const lines: Line[] = [];
  let lastParagraph = -1;
  for (const span of spans) {
    if (span.kind === 'heading') {
      lines.push({ id: newId(), text: span.text, profileId: null });
      lastParagraph = -1;
      continue;
    }
    const character = (span.kind === 'quote' && ids.get(speakers[span.id] ?? '')) || narratorId();
    const last = lines.at(-1);
    if (last && lastParagraph === span.paragraph && last.character === character)
      last.text += ` ${span.text}`;
    else lines.push({ id: newId(), text: span.text, character, profileId: null });
    lastParagraph = span.paragraph;
  }
  return { cast: next, lines };
}
