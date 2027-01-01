import { expect, it } from 'vitest';
import type { EngineBackend } from '@/lib/api/types';
import { TAGS } from '@/lib/languages';
import { markTags, replaceTag, unsupportedTags } from './story-tags';

const engine = (id: string, emotion: string, tags: string[]) =>
  ({ id, expression_caps: { emotion, tags } }) as unknown as EngineBackend;
const omnivoice = engine('omnivoice', 'none', TAGS);

it('flags directions the engine would speak and offers the nearest that work', () => {
  expect(unsupportedTags('[frustrated] Why? [Shocked] No! [frustrated] Hm.', omnivoice)).toEqual([
    { tag: '[frustrated]', suggestions: ['[dissatisfaction-hnn]', '[sigh]'] },
    { tag: '[Shocked]', suggestions: ['[surprise-wa]', '[surprise-oh]'] },
  ]);
  expect(unsupportedTags('[quick] One. [proud] Me.', omnivoice)).toEqual([
    { tag: '[quick]', suggestions: ['[fast]'] },
    { tag: '[proud]', suggestions: [] },
  ]);
});

it('flags short capitals that are not phonemes', () => {
  const found = unsupportedTags('[OK] [B2 EY1] [B EY1 S] go', omnivoice);
  expect(found.map(({ tag }) => tag)).toEqual(['[OK]', '[B2 EY1]']);
});

it('leaves supported tags, script markup, phonemes and plain brackets alone', () => {
  const text =
    '[laughter] [pause 0.5s] [voice:ava] [emotion:sad] [fast]a[/fast] [[tomato]] [HH AH0 L OW1] [1]';
  expect(unsupportedTags(text, omnivoice)).toEqual([]);
  expect(unsupportedTags('[proud] Me.', null)).toEqual([]);
});

it('follows what each engine can do', () => {
  expect(unsupportedTags('[proud] Me.', engine('voxcpm2', 'direction', []))).toEqual([
    { tag: '[proud]', suggestions: ['[emotion:proud]'] },
  ]);
  expect(unsupportedTags('[proud] Me.', engine('audiocpp-drama3', 'none', []))).toEqual([]);
  expect(unsupportedTags('[laughter] Ha.', engine('kittentts', 'none', []))).toEqual([
    { tag: '[laughter]', suggestions: [] },
  ]);
});

it('replaces, wraps and removes a tag', () => {
  expect(replaceTag('[Sad] Oh. [sad] No.', '[sad]', '[sigh]')).toBe('[sigh] Oh. [sigh] No.');
  expect(replaceTag('[quick] One two. [sigh] Go.', '[quick]', '[fast]')).toBe(
    '[fast]One two.[/fast] [sigh] Go.',
  );
  expect(replaceTag('[quick]', '[quick]', '[fast]')).toBe('');
  expect(replaceTag('[proud] Me.', '[proud]', '')).toBe('Me.');
});

it('tells working tags from spoken ones and keeps the text whole', () => {
  const text = '[sigh] So [proud] me. [pause 1s] [emotion:sad] [1]';
  const tags = (engine: EngineBackend) =>
    markTags(text, engine).flatMap((piece) => (piece.tag ? [[piece.text, piece.tag]] : []));
  expect(
    markTags(text, omnivoice)
      .map((piece) => piece.text)
      .join(''),
  ).toBe(text);
  expect(tags(omnivoice)).toEqual([
    ['[sigh]', 'works'],
    ['[proud]', 'spoken'],
    ['[pause 1s]', 'works'],
  ]);
  expect(tags(engine('voxcpm2', 'direction', []))).toContainEqual(['[emotion:sad]', 'works']);
  expect(tags(engine('audiocpp-drama3', 'none', []))).toContainEqual(['[proud]', 'works']);
});

it.each([
  '[speed:1.2]',
  '[rate 0.9]',
  '[pause later]',
  '[ fast ]',
  '[voice :bad]',
  '[pause 2.3.4s]',
])('warns about unparsed control %s', (tag) => {
  expect(markTags(tag, omnivoice)[0].tag).toBe('spoken');
});
it('keeps words separated when removing tags', () => {
  expect(replaceTag('Hello[sad] world. A [sad] B.', '[sad]', '')).toBe('Hello world. A B.');
});
