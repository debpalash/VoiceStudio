import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

// A result found again only by its file name: playable, not proven to be that render.
vi.mock('./longform-session', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./longform-session')>()),
  getLongformResultState: () => ({
    status: 'available',
    recovering: false,
    recoveryFailed: false,
    availabilityOnly: true,
  }),
}));

import { blankLongformDraft } from './longform-session';
import { useStoryTimeline } from './story-timeline-data';
import { storyTimingKey, timingContext } from './story-timeline-model';

it('keeps estimated clips for a result recovered only by its file name', () => {
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'a', text: 'Hello there.', profileId: null }];
  draft.output = 'story.m4b';
  draft.outputScript = storyTimingKey(draft.lines, 1, timingContext(draft));
  draft.outputChapters = [{ title: '', status: 'done', duration_s: 30 }];
  const { result } = renderHook(() => useStoryTimeline(draft));
  expect(result.current.measured).toBe(false);
});
