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
const LOOSE_CHAR = new RegExp(`[${LOOSE}]`, 'gu');
const KATAKANA = /^[\u30a0-\u30ff]+$/;
const UNSPACED_LANGS = ['zh', 'cmn', 'yue', 'ja', 'th', 'lo', 'my', 'km'];
const UNSPACED_RUN = 8;
const UNSPACED_LINE = 4;
const base = (code: string) => code.toLowerCase().split(/[-_]/)[0];
const words = (text: string) => text.match(/[\p{L}\p{M}\p{N}'’]+/gu) ?? [];

/** A kept name, title or number: less than half are words without a capital. */
const readsAsTitle = (shared: string[]) =>
  shared.filter((word) => /^(?![\p{Lu}\p{Lt}])\p{L}/u.test(word)).length * 2 < shared.length;

const lengthOf = (text: string) =>
  Array.from(text).length - (text.match(LOOSE_CHAR)?.length ?? 0) / 2;

/**
 * The same sign for scripts without spaces, counted in characters.
 *
 * Text in katakana alone is a foreign name. A whole line kept as it was needs
 * less, unless the target language may write the same word the same way.
 */
function unspacedLeft(source: string, translated: string, to: string): boolean {
  const original = (source.match(UNSPACED) ?? []).join(' ');
  const parts = translated.match(UNSPACED) ?? [];
  const whole = parts.join(' ');
  if (
    whole === original &&
    lengthOf(whole.replaceAll(' ', '')) >= UNSPACED_LINE &&
    !UNSPACED_LANGS.includes(base(to)) &&
    !KATAKANA.test(whole)
  )
    return true;
  return parts.some((part) => {
    const chars = Array.from(part);
    return chars.some((_, start) => {
      let end = start;
      while (end < chars.length && original.includes(chars.slice(start, end + 1).join('')))
        end += 1;
      const shared = chars.slice(start, end).join('');
      return lengthOf(shared) >= UNSPACED_RUN && !KATAKANA.test(shared);
    });
  });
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
  const original = ` ${words(source).join(' ').toLowerCase()} `;
  const result = words(translated);
  for (let start = 0; start < result.length; start += 1) {
    let end = start;
    while (
      end < result.length &&
      original.includes(
        ` ${result
          .slice(start, end + 1)
          .join(' ')
          .toLowerCase()} `,
      )
    )
      end += 1;
    const shared = result.slice(start, end);
    if (shared.length < RUN) continue;
    if (!readsAsTitle(shared)) return true;
    // Judge a shared stretch as a whole, never its middle.
    start = end - 1;
  }
  return false;
}
