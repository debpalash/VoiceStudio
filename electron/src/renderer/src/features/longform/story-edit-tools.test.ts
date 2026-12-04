import { expect, it } from 'vitest';
import type { Line } from './longform-session';
import {
  bladeIndex,
  nextMarked,
  setRangeEnd,
  splitGaps,
  splitIndex,
  splitStoryLine,
  toggleMark,
} from './story-edit-tools';
import { transportAction } from './story-timeline-keys';

const line = (id: string, text: string, extra: Partial<Line> = {}): Line => ({
  id,
  text,
  profileId: null,
  ...extra,
});

it('splits at the word gap nearest the caret', () => {
  expect(splitIndex('One two three', 5)).toBe(3);
  expect(splitIndex('One two three', 8)).toBe(7);
});

it('refuses splits that would leave a half empty or move text out of a markup scope', () => {
  expect(splitIndex('Single', 3)).toBeNull();
  expect(splitIndex('# Chapter one', 5)).toBeNull();
  // After [slow] the text is slowed; a new line would reset that, so the split
  // falls at the last gap before the tag, and a line starting with one has none.
  expect(splitIndex('Say [slow]this part[/slow] now', 20)).toBe(3);
  expect(splitIndex('[slow]this part[/slow] now', 12)).toBeNull();
  // Before the first tag nothing is in scope yet, so the split is safe.
  expect(splitIndex('Plain start then [slow]slow[/slow]', 5)).toBe(5);
});

it('gives the new half the speaker, voice and speed, and keeps a review mark on the first', () => {
  const lines = [
    line('a', 'Hello there friend', { character: 'c', profileId: 'p', speed: 1.2, marked: true }),
  ];
  const next = splitStoryLine(lines, 'a', 11)!;
  expect(next.map((l) => l.text)).toEqual(['Hello there', 'friend']);
  expect(next[1]).toMatchObject({ character: 'c', profileId: 'p', speed: 1.2 });
  expect(next[1].id).not.toBe('a');
  expect(next[0].marked).toBe(true);
  expect(next[1].marked).toBeUndefined();
});

it('blades as far through the words as the playhead is through the clip', () => {
  const text = 'one two three four';
  expect(text.slice(bladeIndex(text, 0.5))).toBe('three four');
  expect(bladeIndex(text, 1)).toBe(text.length);
});

it('toggles review marks and steps between them in both directions, wrapping round', () => {
  let lines = [line('a', 'A'), line('b', 'B'), line('c', 'C')];
  lines = toggleMark(toggleMark(lines, 'a'), 'c');
  expect(lines.filter((l) => l.marked).map((l) => l.id)).toEqual(['a', 'c']);
  expect(nextMarked(lines, 'a', 1)?.id).toBe('c');
  expect(nextMarked(lines, 'c', 1)?.id).toBe('a');
  expect(nextMarked(lines, 'b', -1)?.id).toBe('a');
  expect(nextMarked(lines, null, 1)?.id).toBe('a');
  expect(toggleMark(lines, 'a')[0]).not.toHaveProperty('marked');
});

it('never lets the in/out range run backwards', () => {
  expect(setRangeEnd({ in: 5, out: 9 }, 'in', 10)).toEqual({ in: 10, out: null });
  expect(setRangeEnd({ in: 5, out: 9 }, 'out', 3)).toEqual({ in: null, out: 3 });
  expect(setRangeEnd({ in: 5, out: null }, 'out', 8)).toEqual({ in: 5, out: 8 });
});

it('maps the editing keys, leaving them to text fields', () => {
  const key = (k: string, mods: Partial<KeyboardEvent> = {}, target: EventTarget | null = null) =>
    transportAction({
      key: k,
      code: k.length === 1 ? 'Key' + k.toUpperCase() : k,
      target,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      shiftKey: false,
      ...mods,
    } as Parameters<typeof transportAction>[0]);
  expect(key('m')).toBe('mark');
  expect(key('i')).toBe('setIn');
  expect(key('o')).toBe('setOut');
  // macOS Option+X types ≈; the physical key still clears the range.
  expect(
    transportAction({
      key: '≈',
      code: 'KeyX',
      target: null,
      altKey: true,
      ctrlKey: false,
      metaKey: false,
    } as Parameters<typeof transportAction>[0]),
  ).toBe('clearRange');
  expect(key('b', { ctrlKey: true })).toBe('blade');
  expect(key('b', { metaKey: true })).toBe('blade');
  expect(key('m', {}, document.createElement('textarea'))).toBeNull();
});

it('never turns spoken words into a chapter heading', () => {
  expect(splitIndex('Read # Chapter one', 4)).not.toBe(4);
  expect(splitGaps('Hello # Chapter').every(([s]) => s !== 5)).toBe(true);
});

it('keeps the gap the blade chose across runs of spaces and leading indents', () => {
  const text = 'one          two three four';
  expect(text.slice(0, splitIndex(text, bladeIndex(text, 0.25))!).trim()).toBe('one');
  // An indented line still has an allowed split, so its action is enabled.
  expect(splitGaps('  Hello there friend').length).toBeGreaterThan(0);
  // A caret after markup splits at the last gap before it.
  expect(splitIndex('Hi [slow]there friend now', 25)).toBe(2);
});

it('finds split points in a long imported line in one pass', () => {
  const text = Array.from({ length: 20000 }, () => 'word').join(' ');
  const started = performance.now();
  expect(splitGaps(text)).toHaveLength(19999);
  expect(performance.now() - started).toBeLessThan(250);
  // A right half after a tab-separated `#` is a heading too: only the gap after it splits.
  expect(splitGaps('Say #\tthis')).toEqual([[5, 6]]);
});

it('matches letter keys by physical key on other keyboard layouts', () => {
  const press = (key: string, code: string) =>
    transportAction({
      key,
      code,
      target: null,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      shiftKey: false,
    } as Parameters<typeof transportAction>[0]);
  // Russian layout: the I key types ш, M types ь, K types л.
  expect(press('ш', 'KeyI')).toBe('setIn');
  expect(press('ь', 'KeyM')).toBe('mark');
  expect(press('л', 'KeyK')).toBe('pause');
  expect(press(' ', 'Space')).toBe('toggle');
});
