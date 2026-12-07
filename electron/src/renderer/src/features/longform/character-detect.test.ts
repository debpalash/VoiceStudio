import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  clearDetection,
  detection,
  pauseDetection,
  quoteCount,
  resumeDetection,
  startDetection,
} from './character-detect';
import type { StoryCastAgentRequest } from '../../../../preload/index.d';

const TEXT = [...Array(50)]
  .map((_, i) => `“Line ${i}.” said ${i % 2 ? 'Ben' : 'Ana'}.`)
  .join('\n\n');

const cast = vi.fn();
const stopTranslation = vi.fn(async () => {});
const answer = (request: StoryCastAgentRequest) => ({
  agent: request.agent,
  speakers: request.passages
    .filter((p) => p.kind === 'quote')
    .map((p) => ({ id: p.id, name: Number(p.id.slice(1)) % 4 ? 'Ben' : 'Ana' })),
  characters: [{ name: 'Ana', gender: 'female' as const }],
});
const settled = () => vi.waitFor(() => expect(detection.state.status).not.toBe('running'));

beforeEach(() => {
  cast.mockReset().mockImplementation(async (request: StoryCastAgentRequest) => answer(request));
  stopTranslation.mockClear();
  vi.stubGlobal('voicestudio', { repair: { cast, stopTranslation } });
});
afterEach(() => {
  clearDetection();
  vi.unstubAllGlobals();
});

it('casts a text batch by batch and ends ready for review', async () => {
  expect(quoteCount(TEXT)).toBe(50);
  expect(startDetection(TEXT, 'claude', 'en')).toBe(true);
  expect(detection.state.status).toBe('running');
  await settled();
  const state = detection.state;
  expect(state.status).toBe('review');
  expect(cast).toHaveBeenCalledTimes(2);
  expect(Object.keys(state.speakers)).toHaveLength(50);
  expect(state.characters.map((c) => [c.name, c.lines, c.gender])).toEqual([
    ['Ana', 25, 'female'],
    ['Ben', 25, undefined],
  ]);
  // The second batch is told who has been found and what was just said.
  const second = cast.mock.calls[1][0] as StoryCastAgentRequest;
  expect(second.knownCharacters?.map((c) => c.name)).toEqual(['Ana', 'Ben']);
  expect(second.passages[0]).toMatchObject({ kind: 'narration' });
  expect(second.passages.some((p) => p.text.startsWith('[Ben] '))).toBe(true);
  expect(second.describeIn).toBe('en');
  expect(state.recent).toHaveLength(4);
});

it('does not start on text with no dialogue', () => {
  expect(startDetection('Only narration.\n\nMore of it.', 'claude', 'en')).toBe(false);
  expect(detection.state.status).toBe('idle');
  expect(cast).not.toHaveBeenCalled();
});

it('keeps what was found when the agent fails, and resumes at the first unanswered batch', async () => {
  cast.mockImplementationOnce(async (request: StoryCastAgentRequest) => answer(request));
  cast.mockRejectedValueOnce(new Error('rate limited'));
  startDetection(TEXT, 'claude', 'en');
  await settled();
  expect(detection.state).toMatchObject({ status: 'paused', done: 1, error: 'rate limited' });
  const kept = Object.keys(detection.state.speakers).length;
  expect(kept).toBe(40);

  resumeDetection();
  await settled();
  expect(detection.state).toMatchObject({ status: 'review', done: 2, resumedAt: 1 });
  expect(detection.state.error).toBeUndefined();
  // Three calls in all: the first batch was not asked for again.
  expect(cast).toHaveBeenCalledTimes(3);
  expect((cast.mock.calls[2][0] as StoryCastAgentRequest).passages.at(-1)?.id).toBe(
    detection.state.spans.at(-1)!.id,
  );
});

it('stops on request, ignores the answer already on its way, and can be discarded', async () => {
  let release!: (value: unknown) => void;
  cast.mockImplementationOnce(
    (request: StoryCastAgentRequest) =>
      new Promise((resolve) => {
        release = () => resolve(answer(request));
      }),
  );
  startDetection(TEXT, 'claude', 'en');
  pauseDetection();
  expect(stopTranslation).toHaveBeenCalledTimes(1);
  expect(detection.state).toMatchObject({ status: 'paused', done: 0 });
  release(null);
  await Promise.resolve();
  await Promise.resolve();
  expect(detection.state.done).toBe(0);

  clearDetection();
  expect(detection.state.status).toBe('idle');
  // Nothing was running any more, so there was nothing more to stop.
  expect(stopTranslation).toHaveBeenCalledTimes(1);
});
