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

// Every edit runs this for every line; one long copied line slowed typing (#5032).
it.each([
  ['a long copied title', Array.from({ length: 40_000 }, (_, index) => `Word${index}`)],
  ['two words repeated', Array.from({ length: 40_000 }, (_, index) => (index % 3 ? 'Ba' : 'Du'))],
])('reads %s once', (_, line) => {
  const text = line.join(' ');
  const started = performance.now();
  expect(leftUntranslated(text, text, 'en', 'fr')).toBe(false);
  expect(performance.now() - started).toBeLessThan(2000);
});
