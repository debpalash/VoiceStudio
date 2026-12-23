import { expect, it } from 'vitest';
import { suggestSoundCues } from './story-soundtrack';

it('uses contextual cues only from lines present in the narration', () => {
  const cues = suggestSoundCues(
    [
      { id: '1', text: 'Hello, friend.', profileId: null },
      { id: '2', text: 'Suddenly, the door slammed.', profileId: null },
      { id: '3', text: 'Thunder rolled.', profileId: null },
    ],
    {
      starts: [0, 1, 3],
      total: 3,
      measured: true,
      clips: [
        { id: '1', start: 0, end: 1 },
        { id: '2', start: 1, end: 3 },
      ],
    },
  );
  expect(cues).toEqual([
    expect.objectContaining({
      id: '2',
      prompt: expect.stringContaining('the door slammed'),
      seconds: expect.any(Number),
    }),
  ]);
  expect(cues[0].seconds).toBeGreaterThan(1);
  expect(cues[0].seconds).toBeLessThan(3);
});
