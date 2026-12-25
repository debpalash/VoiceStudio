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
const base = (code: string) => code.toLowerCase().split(/[-_]/)[0];
const words = (text: string) => text.match(/[\p{L}\p{M}\p{N}'’]+/gu) ?? [];

/** A kept name, title or number: less than half are words without a capital. */
const readsAsTitle = (shared: string[]) =>
  shared.filter((word) => /^(?![\p{Lu}\p{Lt}])\p{L}/u.test(word)).length * 2 < shared.length;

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
    if (shared.length < RUN) continue;
    if (!readsAsTitle(shared)) return true;
    // Judge a shared stretch as a whole, never its middle.
    start = end - 1;
  }
  return false;
}
