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
  return result.some((_, start) => {
    const run = result.slice(start, start + RUN);
    // Mostly uncapitalised, so a name kept as it is does not count. Scripts
    // without capitals (Arabic, Hebrew, Hindi) always qualify.
    const plain = run.filter((word) => /^(?![\p{Lu}\p{Lt}])\p{L}/u.test(word)).length;
    return (
      run.length === RUN && plain >= 3 && original.includes(` ${run.join(' ').toLowerCase()} `)
    );
  });
}
