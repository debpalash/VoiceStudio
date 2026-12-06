import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CheckpointBanner, dubCheckpoint } from './checkpoint-banner';
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
afterEach(cleanup);

const done = { phase: 'done', jobId: 'job', segments: [{}] };
const none = new Set<string>();

it('shows only the finished dub while Settings → Review mode is on', () => {
  expect(dubCheckpoint(done, 'on', none)).toEqual({ stage: 'done', id: 'job:done' });
  expect(dubCheckpoint(done, 'off', none)).toBeNull();
  // Transcribed or translated: the footer's Translate or Generate is the next
  // step, so no banner repeats it.
  expect(dubCheckpoint({ ...done, phase: 'editing' }, 'on', none)).toBeNull();
  expect(dubCheckpoint({ ...done, phase: 'generating' }, 'on', none)).toBeNull();
});

it('stays dismissed for that job, and has nothing to show without segments', () => {
  expect(dubCheckpoint(done, 'on', new Set(['job:done']))).toBeNull();
  expect(dubCheckpoint({ ...done, jobId: 'other' }, 'on', new Set(['job:done']))).not.toBeNull();
  expect(dubCheckpoint({ ...done, segments: [] }, 'on', none)).toBeNull();
});

it('names timing problems and dismisses, with no action that repeats the footer', () => {
  const dismiss = vi.fn();
  render(<CheckpointBanner timingWarnings={2} onDismiss={dismiss} />);
  expect(screen.getByText('checkpoint.timing_review')).toBeTruthy();
  expect(screen.getAllByRole('button')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'checkpoint.dismiss_title' }));
  expect(dismiss).toHaveBeenCalledOnce();
});
