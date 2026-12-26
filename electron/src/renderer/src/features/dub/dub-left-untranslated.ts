/** Languages so close that a correct translation can repeat whole phrases. */
const NEAR_TWINS = [
  ['no', 'nb', 'nn', 'da', 'sv'],
  ['hr', 'sr', 'bs', 'me'],
  ['id', 'ms'],
  ['cs', 'sk'],
  ['pt', 'gl', 'es'],
  ['bg', 'mk'],
  ['zh', 'cmn', 'yue'],
];

const RUN = 5;
/**
 * Scripts written without spaces: Chinese and Japanese, then Thai, Lao, Burmese
 * and Khmer, whose words take about twice as many characters.
 */
const DENSE = '\u3005\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u{20000}-\u{3ffff}';
const LOOSE = '\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff';
const UNSPACED = new RegExp(`[${DENSE}${LOOSE}]+`, 'gu');
const UNSPACED_ONLY = new RegExp(`^[${DENSE}${LOOSE}]+$`, 'u');
const LOOSE_CHAR = new RegExp(`[${LOOSE}]`, 'u');
const KATAKANA = /^[\u30a0-\u30ff]+$/;
const DENSE_LANGS = ['zh', 'cmn', 'yue', 'ja'];
const UNSPACED_RUN = 8;
const UNSPACED_LINE = 4;
const base = (code: string) => code.toLowerCase().split(/[-_]/)[0];
const words = (text: string) => text.match(/[\p{L}\p{M}\p{N}'’]+/gu) ?? [];

/** A kept name, title or number: less than half are words without a capital. */
const readsAsTitle = (shared: string[]) =>
  shared.filter((word) => /^(?![\p{Lu}\p{Lt}])\p{L}/u.test(word)).length * 2 < shared.length;

const weight = (char: string) => (LOOSE_CHAR.test(char) ? 0.5 : 1);

/** Every stretch just long enough to be a sign, except foreign names in katakana. */
function stretches(text: string): Set<string> {
  const found = new Set<string>();
  for (const part of text.match(UNSPACED) ?? []) {
    const chars = Array.from(part);
    let start = 0;
    let length = 0;
    chars.forEach((char, index) => {
      length += weight(char);
      while (length >= UNSPACED_RUN) {
        const stretch = chars.slice(start, index + 1).join('');
        if (!KATAKANA.test(stretch)) found.add(stretch);
        length -= weight(chars[start]);
        start += 1;
      }
    });
  }
  return found;
}

/**
 * The same sign for scripts without spaces, counted in characters.
 *
 * A line that is all in such a script and was kept as it was needs less, unless
 * the target language may write the same word the same way.
 */
function unspacedLeft(source: string, translated: string, to: string): boolean {
  const line = words(translated).join('');
  if (
    line === words(source).join('') &&
    UNSPACED_ONLY.test(line) &&
    Array.from(line).reduce((sum, char) => sum + weight(char), 0) >= UNSPACED_LINE &&
    !KATAKANA.test(line) &&
    (LOOSE_CHAR.test(line) || !DENSE_LANGS.includes(base(to)))
  )
    return true;
  const kept = stretches(source);
  return [...stretches(translated)].some((stretch) => kept.has(stretch));
}

/**
 * For every word of `result`, how many words from there on appear in a row in
 * `source`. An index of the source (a suffix automaton) reads each line once;
 * searching for every longer phrase took 0.3 s on a copied 8,000-word line (#5032).
 */
function sharedRuns(source: string[], result: string[]): number[] {
  // Both are read backwards: the index finds the longest run ENDING at a word.
  const next: Map<string, number>[] = [new Map()];
  const link = [-1];
  const length = [0];
  let last = 0;
  for (let index = source.length - 1; index >= 0; index -= 1) {
    const word = source[index];
    const added = next.push(new Map()) - 1;
    length[added] = length[last] + 1;
    link[added] = 0;
    let state = last;
    while (state >= 0 && !next[state].has(word)) {
      next[state].set(word, added);
      state = link[state];
    }
    if (state >= 0) {
      const target = next[state].get(word)!;
      if (length[target] === length[state] + 1) link[added] = target;
      else {
        const copy = next.push(new Map(next[target])) - 1;
        length[copy] = length[state] + 1;
        link[copy] = link[target];
        link[target] = copy;
        link[added] = copy;
        while (state >= 0 && next[state].get(word) === target) {
          next[state].set(word, copy);
          state = link[state];
        }
      }
    }
    last = added;
  }
  const runs = new Array<number>(result.length).fill(0);
  let state = 0;
  let run = 0;
  for (let index = result.length - 1; index >= 0; index -= 1) {
    while (state > 0 && !next[state].has(result[index])) {
      state = link[state];
      run = length[state];
    }
    const target = next[state].get(result[index]);
    if (target !== undefined) {
      state = target;
      run += 1;
    }
    runs[index] = run;
  }
  return runs;
}

/**
 * True when a "translation" still carries a stretch of the source.
 *
 * Small offline models copy sentences they do not know instead of translating
 * them, and the line then looks finished and is spoken in the wrong language.
 * Five source words in a row is the sign, unless they read as a name or title.
 */
export function leftUntranslated(
  source: string,
  translated: string,
  from: string | undefined,
  to: string,
): boolean {
  if (from && NEAR_TWINS.some((near) => near.includes(base(from)) && near.includes(base(to))))
    return false;
  if (unspacedLeft(source, translated, to)) return true;
  const lower = (list: string[]) => list.map((word) => word.toLowerCase());
  const result = words(translated);
  const runs = sharedRuns(lower(words(source)), lower(result));
  for (let start = 0; start < result.length; start += 1) {
    const end = start + runs[start];
    const shared = result.slice(start, end);
    if (shared.length < RUN) continue;
    if (!readsAsTitle(shared)) return true;
    // Judge a shared stretch as a whole, never its middle.
    start = end - 1;
  }
  return false;
}
