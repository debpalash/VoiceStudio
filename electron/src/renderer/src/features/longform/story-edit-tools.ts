import { isChapterLine } from '@shared/utils/storyExport';
import type { Line } from './longform-session';

/**
 * Where a split at `at` (a caret index) really falls: the nearest gap between
 * words, or null when either half would be empty, the line is a chapter
 * heading, or markup comes before that point. Every line starts with its
 * markup scopes reset, so moving text that follows a `[voice:]`, `[emotion:]`,
 * `[slow]` or other tag into a new line would change how it sounds; text before
 * the first tag has no scope to lose.
 */
export function splitIndex(text: string, at: number): number | null {
  if (isChapterLine(text)) return null;
  const gaps: number[] = [];
  for (const match of text.matchAll(/\s+/g)) gaps.push(match.index ?? 0);
  if (!gaps.length) return null;
  const point = gaps.reduce((best, gap) => (Math.abs(gap - at) < Math.abs(best - at) ? gap : best));
  const left = text.slice(0, point).trim();
  const right = text.slice(point).trim();
  if (!left || !right || left.includes('[')) return null;
  return point;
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
