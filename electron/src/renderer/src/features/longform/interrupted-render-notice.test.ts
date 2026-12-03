import { expect, it } from 'vitest';
import { interruptedRendersToAnnounce } from './interrupted-render-notice';
import type { Recovery } from './render-recovery';

const job = (job_id: string, type: string, created_at: number, plan_key?: string): Recovery => ({
  job_id,
  type,
  title: job_id,
  chapters_done: 1,
  total_chapters: 3,
  created_at,
  plan_key,
});

it('announces the newest interrupted render of each page once', () => {
  const jobs = [
    job('old-book', 'audiobook', 1),
    job('new-book', 'audiobook', 2),
    job('story', 'story', 1),
  ];
  expect(interruptedRendersToAnnounce(jobs, [], []).map(({ job }) => job.job_id)).toEqual([
    'story',
    'new-book',
  ]);
  expect(interruptedRendersToAnnounce(jobs, [], ['story', 'new-book'])).toEqual([
    { mode: 'audiobook', job: jobs[0] },
  ]);
});

it('stays quiet about renders the user dismissed', () => {
  expect(interruptedRendersToAnnounce([job('a', 'story', 1)], ['a'], [])).toEqual([]);
});
