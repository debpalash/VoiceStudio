import { afterEach, expect, it, vi } from 'vitest';
import { browserLocale, matchLocale } from './locale-match';

const supported = ['en', 'de', 'zh-CN', 'zh-TW', 'nb', 'fil', 'he', 'bn', 'fa', 'sr'] as const;
it.each([
  ['zh-Hant', 'zh-TW'],
  ['zh-Hant-TW', 'zh-TW'],
  ['zh_Hant_HK', 'zh-TW'],
  ['zh-Hans-HK', 'zh-CN'],
  ['zh-HK', 'zh-TW'],
  ['zh-MO', 'zh-TW'],
  ['zh-SG', 'zh-CN'],
  ['zh-TW-u-nu-hanidec', 'zh-TW'],
  ['DE_ch', 'de'],
  ['en-US', 'en'],
  ['NO_no', 'nb'],
  ['nb-NO', 'nb'],
  ['tl-PH', 'fil'],
  ['fil_PH', 'fil'],
  ['iw-IL', 'he'],
  ['bn-IN', 'bn'],
  ['fa-IR', 'fa'],
  ['sr-Cyrl-RS', 'sr'],
  ['not_a_locale', null],
  ['es-ES', null],
] as const)('matches %s to %s', (input, expected) => {
  expect(matchLocale(input, supported)).toBe(expected);
});

it('prefers an exact Norwegian match when both forms are supported', () => {
  expect(matchLocale('no-NO', ['no', 'nb'])).toBe('no');
});

afterEach(() => vi.unstubAllGlobals());

it('uses the first supported browser preference, even when the primary locale is unavailable', () => {
  vi.stubGlobal('navigator', { languages: ['is-IS', 'tl-PH', 'de-DE'], language: 'is-IS' });
  expect(browserLocale()).toBe('fil');
});

it('reads the primary language when no preference list is available', () => {
  vi.stubGlobal('navigator', { languages: [], language: 'ur-PK' });
  expect(browserLocale()).toBe('ur');
});
