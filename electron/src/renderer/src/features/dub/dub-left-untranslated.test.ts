import { expect, it } from 'vitest';
import cases from '../../../../../../tests/fixtures/left_untranslated_cases.json';
import { leftUntranslated } from './dub-left-untranslated';

// The backend applies the same rule to batch dubs and runs the same cases.
it.each(cases)('$name', ({ source, translated, from, to, left }) => {
  expect(leftUntranslated(source, translated, from ?? undefined, to)).toBe(left);
});

// The review panel runs this while it renders.
it('judges a very long copied line quickly', () => {
  const name = '\u30ab'.repeat(20_000);
  const started = performance.now();
  expect(leftUntranslated(name, name, 'ja', 'en')).toBe(false);
  expect(performance.now() - started).toBeLessThan(2000);
});
