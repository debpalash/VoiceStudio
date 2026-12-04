import { isChapterLine } from '@shared/utils/storyExport';
import type { Line } from './longform-session';

/**
 * The places a line can be split: gaps between words (as [start, end] spans)
 * with text on both sides, before any markup, and not leaving either half a
 * `# heading` (a chapter marker, which the render would not speak). Every line
 * starts with its markup scopes reset, so moving text that follows a
 * `[voice:]`, `[emotion:]`, `[slow]` or other tag into a new line would change
 * how it sounds; text before the first tag has no scope to lose.
 */
export function splitGaps(text: string): [number, number][] {
  if (isChapterLine(text)) return [];
  // One pass, no copies: this runs on every keystroke, and imports can make long lines.
  const markup = text.indexOf('[');
  const heading = /#[ \t]+\S/y;
  const gaps: [number, number][] = [];
  for (const match of text.matchAll(/\s+/g)) {
    const start = match.index ?? 0;
    const end = start + match[0].length;
    if (markup >= 0 && start > markup) break;
    // Whitespace at either end has no text on one side.
    if (start === 0 || end === text.length) continue;
    // A right half starting `# word` would become a chapter heading. (A left half
    // can't: it starts the line, which is not a heading.)
    heading.lastIndex = end;
    if (heading.test(text)) continue;
    gaps.push([start, end]);
  }
  return gaps;
}

/**
 * Where a split at `at` (a caret index) really falls: the start of the allowed
 * gap nearest to it, or null when the line has none. A caret after the markup
 * splits at the last gap before it, as the action's hint says.
 */
export function splitIndex(text: string, at: number): number | null {
  const gaps = splitGaps(text);
  if (!gaps.length) return null;
  const distance = ([start, end]: [number, number]) =>
    at < start ? start - at : at > end ? at - end : 0;
  return gaps.reduce((best, gap) => (distance(gap) < distance(best) ? gap : best))[0];
}

/** The lines with `id` split in two at `at`, or null when it can't be split there. */
export function splitStoryLine(lines: Line[], id: string, at: number): Line[] | null {
  const index = lines.findIndex((line) => line.id === id);
  if (index < 0) return null;
  const line = lines[index];
  const point = splitIndex(line.text, at);
  if (point === null) return null;
  // The new half keeps the speaker, voice and speed; a review mark stays on the first.
  const { marked: _marked, ...rest } = line;
  return [
    ...lines.slice(0, index),
    { ...line, text: line.text.slice(0, point).trimEnd() },
    { ...rest, id: crypto.randomUUID(), text: line.text.slice(point).trimStart() },
    ...lines.slice(index + 1),
  ];
}

/**
 * The caret index a blade at `fraction` of a clip stands for: speech runs at a
 * roughly even pace in words, so a point that far through the line falls that
 * far through its words.
 */
export function bladeIndex(text: string, fraction: number): number {
  const words = [...text.matchAll(/\S+/g)];
  if (!words.length) return 0;
  const target = Math.max(0, Math.min(1, fraction)) * words.length;
  const word = words[Math.min(words.length - 1, Math.round(target))];
  return Math.round(target) >= words.length ? text.length : (word.index ?? 0);
}

/** The lines with `id`'s review mark switched on or off. */
export function toggleMark(lines: Line[], id: string): Line[] {
  return lines.map((line) => {
    if (line.id !== id) return line;
    if (line.marked) {
      const { marked: _marked, ...rest } = line;
      return rest;
    }
    return { ...line, marked: true };
  });
}

/** The next (or previous) marked line after `fromId`, wrapping round; null with no marks. */
export function nextMarked(lines: Line[], fromId: string | null, direction: -1 | 1) {
  const marked = lines.filter((line) => line.marked);
  if (!marked.length) return null;
  const from = fromId ? lines.findIndex((line) => line.id === fromId) : -1;
  const ordered = direction > 0 ? lines : [...lines].reverse();
  const start = from < 0 ? -1 : direction > 0 ? from : lines.length - 1 - from;
  for (let i = 1; i <= ordered.length; i++) {
    const line = ordered[(start + i + ordered.length) % ordered.length];
    if (line.marked) return line;
  }
  return null;
}

export interface PlayRange {
  in: number | null;
  out: number | null;
}

/**
 * The range after setting one end at `time`. An end placed past the other one
 * replaces it, as in editing suites: the range never runs backwards.
 */
export function setRangeEnd(range: PlayRange, end: 'in' | 'out', time: number): PlayRange {
  if (end === 'in')
    return { in: time, out: range.out !== null && range.out <= time ? null : range.out };
  return { in: range.in !== null && range.in >= time ? null : range.in, out: time };
}
