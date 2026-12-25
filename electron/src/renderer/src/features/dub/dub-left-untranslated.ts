/** Languages so close that a correct translation can repeat whole phrases. */
const NEAR_TWINS = [
  ['no', 'nb', 'nn', 'da', 'sv'],
  ['hr', 'sr', 'bs', 'me'],
  ['id', 'ms'],
  ['cs', 'sk'],
  ['pt', 'gl', 'es'],
  ['bg', 'mk'],
];

const RUN = 5;
const LONGEST_TITLE = 10;
const base = (code: string) => code.toLowerCase().split(/[-_]/)[0];
const words = (text: string) => text.match(/[\p{L}\p{M}\p{N}'’]+/gu) ?? [];

const capital = (word: string) => /^[\p{Lu}\p{Lt}]/u.test(word);

/** A kept name or title: mostly capitals, or short with a capital at both ends. */
function readsAsTitle(shared: string[]): boolean {
  if (shared.filter((word) => !capital(word) && /^\p{L}/u.test(word)).length < 3) return true;
  return shared.length <= LONGEST_TITLE && capital(shared[0]) && capital(shared[shared.length - 1]);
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
    if (shared.length >= RUN && !readsAsTitle(shared)) return true;
    // Judge a shared stretch as a whole, never its middle.
    start = Math.max(start, end - 1);
  }
  return false;
}
