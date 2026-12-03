import { describe, expect, it } from 'vitest';
import { dropSlot, magneticLayout, placeLine, roleAudible } from './story-timeline-model';

const clips = [
  { id: 'a', start: 0, end: 2 },
  { id: 'b', start: 2, end: 3 },
  { id: 'c', start: 3, end: 7 },
];

describe('magnetic timeline', () => {
  it('drops after the last clip whose middle the drag has passed', () => {
    // Without b the others sit at a 0–2, c 2–6.
    expect(dropSlot(clips, 'b', 0.5)).toEqual({ before: 'a' });
    expect(dropSlot(clips, 'b', 1.5)).toEqual({ after: 'a' });
    expect(dropSlot(clips, 'b', 4.5)).toEqual({ after: 'c' });
    expect(dropSlot(clips, 'a', 99)).toEqual({ after: 'c' });
    expect(dropSlot([clips[0]], 'a', 1)).toBeNull();
  });

  it('closes the gap and makes room at the slot', () => {
    expect(magneticLayout(clips, 'a', { after: 'c' })).toEqual([
      { id: 'b', start: 0, end: 1 },
      { id: 'c', start: 1, end: 5 },
      { id: 'a', start: 5, end: 7 },
    ]);
    expect(magneticLayout(clips, 'c', { before: 'a' }).map((clip) => clip.id)).toEqual([
      'c',
      'a',
      'b',
    ]);
  });

  it('moves the line in the script, keeping headings where they are', () => {
    const lines = [{ id: 'h1' }, { id: 'a' }, { id: 'b' }, { id: 'h2' }, { id: 'c' }];
    expect(placeLine(lines, 'c', { after: 'b' }).map((l) => l.id)).toEqual([
      'h1',
      'a',
      'b',
      'c',
      'h2',
    ]);
    expect(placeLine(lines, 'a', { before: 'c' }).map((l) => l.id)).toEqual([
      'h1',
      'b',
      'h2',
      'a',
      'c',
    ]);
    // A drop back where it started changes nothing.
    expect(placeLine(lines, 'b', { after: 'a' })).toBe(lines);
  });

  it('hears only soloed roles while any is soloed', () => {
    const none = new Set<string>();
    expect(roleAudible('mara', new Set(['mara']), none)).toBe(false);
    expect(roleAudible('tom', new Set(['mara']), none)).toBe(true);
    expect(roleAudible('mara', new Set(['mara']), new Set(['mara']))).toBe(true);
    expect(roleAudible('tom', none, new Set(['mara']))).toBe(false);
  });
});
