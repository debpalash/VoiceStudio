import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import '@/i18n';
import { NarrationReview, NarrationSettings } from './narration-check';

afterEach(cleanup);

it('requires a separate opt-in before making retakes', () => {
  const onChange = vi.fn();
  const client = new QueryClient();
  client.setQueryData(['transcription-readiness', 'narration'], { ready: true });
  const settings = (mode: 'off' | 'check') => (
    <QueryClientProvider client={client}>
      <NarrationSettings mode={mode} onChange={onChange} disabled={false} remote={false} />
    </QueryClientProvider>
  );
  const { rerender } = render(settings('off'));
  fireEvent.click(screen.getByRole('switch'));
  expect(onChange).toHaveBeenCalledWith('check');
  rerender(settings('check'));
  fireEvent.click(screen.getByRole('switch', { name: 'Retake mismatched lines once' }));
  expect(onChange).toHaveBeenLastCalledWith('retake');
});

it('plays the mismatch at its position in the finished book, skipping failed chapters', () => {
  const onPlay = vi.fn();
  render(
    <NarrationReview
      onPlay={onPlay}
      chapters={[
        {
          title: 'One',
          status: 'done',
          duration_ms: 60350,
          verification: { checked: 1, flagged: 0, skipped: 0, replaced: 0 },
        },
        { title: 'Two', status: 'failed' },
        {
          title: 'Three',
          status: 'done',
          verification: {
            checked: 1,
            flagged: 1,
            skipped: 0,
            replaced: 0,
            examples: [null, { expected: '40', heard: '14', start_s: 2.8 }],
          },
        },
      ]}
    />,
  );
  fireEvent.click(screen.getByText(/1 of 2 lines/));
  fireEvent.click(screen.getByRole('button', { name: /1:03/ }));
  expect(onPlay).toHaveBeenCalledWith(63.15);
});

it('does not show a clean verdict when recognition is unavailable', () => {
  render(
    <NarrationReview
      onPlay={vi.fn()}
      chapters={[
        {
          title: 'One',
          status: 'done',
          verification: { checked: 0, flagged: 0, skipped: 2, replaced: 0 },
        },
      ]}
    />,
  );
  expect(screen.queryByText(/match the script/)).toBeNull();
  expect(screen.getAllByText(/Skipped 2/).length).toBeGreaterThan(0);
});

it.each([true, false])('applies only selected takes with live excerpts %s', (live) => {
  const apply = vi.fn();
  const take = 'a'.repeat(64);
  render(
    <NarrationReview
      onPlay={vi.fn()}
      onApply={apply}
      chapters={[
        { title: 'Introduction', status: 'done', verification: { source: take } },
        {
          title: 'Chapter',
          status: 'done',
          verification: {
            source: take,
            checked: 1,
            flagged: 1,
            replaced: 0,
            skipped: 0,
            examples: [
              {
                ...(live ? { expected: 'Four', heard: 'For', revised: 'Four' } : {}),
                start_s: 1,
                span: 3,
                take,
              },
            ],
          },
        },
      ]}
    />,
  );
  fireEvent.click(screen.getByText(/1 of 1 lines/, { selector: 'summary' }));
  const accept = screen.getByRole('checkbox');
  expect(accept).not.toBeChecked();
  fireEvent.click(accept);
  expect(apply).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /Apply/ }));
  expect(apply).toHaveBeenCalledWith({ 1: { 3: take } });
});

it('disables approvals when a chapter failed review', () => {
  const take = 'a'.repeat(64);
  render(
    <NarrationReview
      onApply={vi.fn()}
      onPlay={vi.fn()}
      chapters={[
        { title: 'Missing', status: 'failed' },
        {
          title: 'Two',
          status: 'done',
          verification: {
            source: take,
            checked: 1,
            flagged: 1,
            skipped: 0,
            replaced: 0,
            examples: [{ take, span: 0, start_s: 0 }],
          },
        },
      ]}
    />,
  );
  fireEvent.click(screen.getByText(/1 of 1 lines/, { selector: 'summary' }));
  expect(screen.getByRole('checkbox')).toBeDisabled();
});

it('shows the pitch comparison without repeating a matching transcript', () => {
  render(
    <NarrationReview
      onPlay={vi.fn()}
      chapters={[
        {
          title: 'One',
          status: 'done',
          verification: {
            checked: 4,
            flagged: 1,
            skipped: 0,
            replaced: 0,
            examples: [
              { expected: 'same words', heard: 'same words', start_s: 2, pitch_hz: [120, 190] },
            ],
          },
        },
      ]}
    />,
  );
  expect(screen.getByText(/Pitch · 120 Hz → 190 Hz/)).toBeInTheDocument();
  expect(screen.getAllByText('same words')).toHaveLength(1);
});

it('keeps a pitch timestamp for long audio without transcript or take', () => {
  const onPlay = vi.fn();
  render(
    <NarrationReview
      onPlay={onPlay}
      onApply={vi.fn()}
      chapters={[
        {
          title: 'Long',
          status: 'done',
          verification: {
            checked: 1,
            flagged: 1,
            skipped: 1,
            replaced: 0,
            examples: [{ start_s: 120, pitch_hz: [120, 190] }],
          },
        },
      ]}
    />,
  );
  expect(screen.getByText(/Pitch · 120 Hz → 190 Hz/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/1 of 1 lines/, { selector: 'summary' }));
  expect(screen.queryByRole('checkbox')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /2:00/ }));
  expect(onPlay).toHaveBeenCalledWith(120);
});

it('shows the score, measured voice coverage and audio issues', () => {
  render(
    <NarrationReview
      onPlay={vi.fn()}
      chapters={[
        {
          title: 'One',
          status: 'done',
          verification: {
            checked: 3,
            flagged: 1,
            skipped: 0,
            replaced: 0,
            quality: 80,
            voice_checked: 2,
            examples: [
              { expected: 'yes', heard: 'yes', start_s: 1, issues: ['voice', 'clipping'] },
            ],
          },
        },
      ]}
    />,
  );
  expect(screen.getByText(/80\/100/)).toBeTruthy();
  expect(screen.getByText(/Voice · 2\/3/)).toBeTruthy();
  expect(screen.getByText(/Possible clipping/)).toBeTruthy();
});

it('shows an acoustic-only mismatch and voice coverage when transcription was skipped', () => {
  const onPlay = vi.fn();
  render(
    <NarrationReview
      onPlay={onPlay}
      chapters={[
        {
          title: 'One',
          status: 'done',
          verification: {
            checked: 1,
            flagged: 1,
            skipped: 1,
            replaced: 0,
            voice_checked: 1,
            examples: [{ start_s: 5, issues: ['voice'] }],
          },
        },
      ]}
    />,
  );
  expect(screen.getByText(/Voice · 1\/1/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: /0:05/ }));
  expect(onPlay).toHaveBeenCalledWith(5);
});
