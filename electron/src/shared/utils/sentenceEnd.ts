const ENDS = /[.!?\u3002\uff01\uff1f]/;
// Chinese and Japanese put no space after these marks.
const WIDE_ENDS = /[\u3002\uff01\uff1f]/;
const CLOSERS = /["')\]}\u00ab\u00bb\u2019\u201c\u201d\u300b\u300d\u300f\u3011\uff09]/;
// These open a quotation as well, so they only close one before a space or the end.
const OPENS_TOO = /["'\u00ab\u00bb\u201c]/;
const SPACE = /\s/;

// Titles that stand before a name: those of the backend's sentence_chunker.py and a few
// more. Words that also end a sentence are left out ("On.", "Me.", "Ill.", "Rag.").
const TITLES = new Set(
  (
    'Mr MR Mrs MRS Ms Dr DR Prof Gen Sen Rep Rev Lt Cpt Capt Col Cmdr Adm Sgt Gov Mt vs ' +
    'Sig Sgr Dott Avv Ing Geom Arch Egr Spett Gent Sra Sres Sras Srs Srta Srtas Dra Dres ' +
    'Lic Licda Profa Arq Mtro Mtra Eng Enga Hr Fr Frl Dipl Mag Mme Mmes Mlle Mlles MM Mgr Pr'
  ).split(' '),
);
// What follows a mark inside a sentence: more dots (". . ."), a French closing quote
// that has to stay with it, or a lowercase word, also after the dash that closes a line of dialogue.
const CONTINUES = /^(?:[.!?]|\u00bb(?:[\s,;:.)]|$)|(?:[\u2013\u2014-]\s?)?\p{Ll})/u;

/** Whether the period at `index` shortens a title, so a name follows it ("Dr. Smith"). */
export function isTitlePeriod(text: string, index: number): boolean {
  if (text[index] !== '.') return false;
  const word = /\p{L}+$/u.exec(text.slice(Math.max(0, index - 8), index))?.[0];
  return word !== undefined && TITLES.has(word);
}

/** Whether the period may shorten a word: "J. K. Rowling", "U.S.", "a.m.", "St. Louis". */
function mayShorten(text: string, index: number): boolean {
  const before = text.slice(Math.max(0, index - 3), index);
  const word = /(?:^|[\s.([\-"\u201c\u00ab])(St|Sr|\p{Lu}|\p{Ll}|\p{Script=Arabic})$/u.exec(
    before,
  )?.[1];
  // "He and I." ends a sentence more often than it shortens a name.
  return word !== undefined && word !== 'I';
}

export interface SentenceEnd {
  /** Offset just past the mark and the quotes or brackets that close with it. */
  end: number;
  /** False when the mark may belong to the middle of a sentence; cut there only for want of better. */
  clear: boolean;
}

/**
 * The sentence end at the punctuation mark at `index`, or null when there is none:
 * no mark, not the last of a run ("?!"), or a period inside a number, a name or a
 * title. Closing marks count up to `limit`.
 */
export function sentenceEnd(text: string, index: number, limit = text.length): SentenceEnd | null {
  const mark = text[index];
  const next = text[index + 1] ?? '';
  if (!ENDS.test(mark) || (ENDS.test(next) && index + 1 < limit)) return null;
  const inside = /\p{Ll}/u.test(next) || (/\d/.test(next) && /\d/.test(text[index - 1] ?? ''));
  if (mark === '.' && (inside || isTitlePeriod(text, index))) return null;

  let end = index + 1;
  while (end < limit && CLOSERS.test(text[end])) end += 1;
  // French sets a space before its closing quote.
  if (
    end + 1 < limit &&
    SPACE.test(text[end]) &&
    text[end + 1] === '\u00bb' &&
    SPACE.test(text[end + 2] ?? ' ')
  ) {
    end += 2;
  }
  // An accent belongs to the mark before it, so there is no place to cut.
  if (/\p{M}/u.test(text[end] ?? '')) return null;
  const spaced = SPACE.test(text[end] ?? ' ');
  if (!spaced) while (end > index + 1 && OPENS_TOO.test(text[end - 1])) end -= 1;
  if (WIDE_ENDS.test(mark)) {
    // Past `limit`, the rest of the run or its closing mark would start the next piece.
    const rest = text[end] ?? '';
    return { end, clear: !ENDS.test(rest) && (!CLOSERS.test(rest) || OPENS_TOO.test(rest)) };
  }

  let following = end;
  while (following < text.length && SPACE.test(text[following])) following += 1;
  const continues = CONTINUES.test(text.slice(following, following + 3));
  return { end, clear: spaced && !continues && !mayShorten(text, index) };
}
