import { expect, it } from 'vitest';
import type { DubSegment, DubSession } from './dub-session';
import { dubErrorRevision, dubErrorRevisionReader, dubSegmentIssues } from './dub-issue-state';

const line = (id: string, start: number, extra: Partial<DubSegment> = {}) =>
  ({
    id,
    start,
    end: start + 2,
    text: `Line ${id}`,
    text_original: `Line ${id}`,
    ...extra,
  }) as DubSegment;

const session = (segments: DubSegment[], extra: Partial<DubSession> = {}) =>
  ({
    jobId: 'job',
    segments,
    sourceLanguage: '',
    sourceLang: 'en',
    target: 'es',
    ...extra,
  }) as unknown as DubSession;

const failing = (
  segments: DubSegment[],
  lines: Record<string, string>,
  code = 'dub_voice_missing',
) =>
  session(segments, {
    lastGenerationError: { code, language: 'es', revision: '', lines },
  } as unknown as Partial<DubSession>);

it('reads the same key as a single line lookup, and nothing for a line that is gone', () => {
  const dub = session([line('a', 0), line('b', 3)]);
  const read = dubErrorRevisionReader(dub, 'es');
  for (const segment of dub.segments)
    expect(read(segment.id)).toBe(dubErrorRevision(dub, segment.id, 'es'));
  expect(read('missing')).toBe('');
});

it('marks the lines a failure names, and leaves the rest alone', () => {
  const segments = [line('a', 0), line('b', 3), line('c', 6)];
  const dub = session(segments);
  const lines = { a: dubErrorRevision(dub, 'a', 'es'), c: dubErrorRevision(dub, 'c', 'es') };
  expect(
    dubSegmentIssues(failing(segments, lines)).map((issue) => [
      issue.segment.id,
      issue.kind,
      issue.severity,
    ]),
  ).toEqual([
    ['a', 'voice_missing', 'error'],
    ['c', 'voice_missing', 'error'],
  ]);
});

it('leaves a named line alone once it has been edited since the failure', () => {
  const segments = [line('a', 0), line('b', 3)];
  expect(dubSegmentIssues(failing(segments, { a: 'from an older edit' }))).toEqual([]);
});

// A failure that names even one line makes the list ask for the key of every
// line, and the issue list runs again on every edit, so the lines have to be
// looked up by id rather than searched for one at a time (#5033).
it('lists the issues of a very long dub quickly', () => {
  const segments = Array.from({ length: 64_000 }, (_, index) => line(`s${index}`, index * 3));
  const named = segments[segments.length - 1];
  const lines = { [named.id]: dubErrorRevision(session(segments), named.id, 'es') };
  const started = performance.now();
  expect(dubSegmentIssues(failing(segments, lines)).map((issue) => issue.segment.id)).toEqual([
    named.id,
  ]);
  expect(performance.now() - started).toBeLessThan(2000);
});
