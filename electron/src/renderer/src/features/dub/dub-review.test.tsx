import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  dubReview,
  estimateSpeechSeconds,
  isReviewed,
  nextUnreviewed,
  reviewedCount,
  setReviewed,
  stepReviewRate,
} from './dub-review';
import {
  DubLengthBudget,
  DubReviewMark,
  DubReviewProgress,
  DubReviewTransport,
} from './dub-review-controls';
import type { DubSegment } from './dub-session';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values ? `${key} ${JSON.stringify(values)}` : key,
  }),
}));

const line = (id: string, text: string, extra: Partial<DubSegment> = {}) =>
  ({ id, start: 0, end: 2, text, text_original: text, ...extra }) as DubSegment;
const lines = [line('a', 'Hola'), line('b', 'Adiós'), line('c', 'Fin')];
const scope = 'job:es';

beforeEach(() => {
  localStorage.clear();
  dubReview.setState(() => ({ rate: 1, loop: false, reviewed: {} }));
});
afterEach(cleanup);

it('marks lines checked per project and language, and remembers them', () => {
  setReviewed(scope, lines[0], true);
  expect(isReviewed(dubReview.state.reviewed, scope, lines[0])).toBe(true);
  expect(isReviewed(dubReview.state.reviewed, 'job:fr', lines[0])).toBe(false);
  expect(reviewedCount(dubReview.state.reviewed, scope, lines)).toBe(1);
  expect(JSON.parse(localStorage.getItem('voicestudio.dub.reviewed.v1')!)[scope]).toHaveLength(1);
  setReviewed(scope, lines[0], false);
  expect(reviewedCount(dubReview.state.reviewed, scope, lines)).toBe(0);
});

it('clears a mark when the line is reworded', () => {
  setReviewed(scope, lines[1], true);
  expect(isReviewed(dubReview.state.reviewed, scope, { id: 'b', text: 'Hasta luego' })).toBe(false);
});

it('finds the next unchecked line after the selection, wrapping round', () => {
  setReviewed(scope, lines[1], true);
  expect(nextUnreviewed(dubReview.state.reviewed, scope, lines, 'a')?.id).toBe('c');
  expect(nextUnreviewed(dubReview.state.reviewed, scope, lines, 'c')?.id).toBe('a');
  setReviewed(scope, lines[0], true);
  setReviewed(scope, lines[2], true);
  expect(nextUnreviewed(dubReview.state.reviewed, scope, lines, 'a')).toBeUndefined();
});

it('steps the preview speed within its range and wraps on a click', () => {
  stepReviewRate(-1);
  expect(dubReview.state.rate).toBe(0.75);
  stepReviewRate(-1);
  expect(dubReview.state.rate).toBe(0.75);
  for (let step = 0; step < 5; step += 1) stepReviewRate(1);
  expect(dubReview.state.rate).toBe(1.5);
  stepReviewRate(0);
  expect(dubReview.state.rate).toBe(0.75);
});

it("estimates speaking time from the project's own planned pace, else the language's", () => {
  // No plans: Spanish reads about 15.5 characters a second.
  expect(estimateSpeechSeconds('x'.repeat(31), 'es', lines)).toBeCloseTo(2, 5);
  expect(estimateSpeechSeconds('  ', 'es', lines)).toBe(0);
  const planned = [
    line('p', 'y'.repeat(40), {
      plan: { status: 'fits', est_dur_s: 4, available_s: 5, est_overrun_s: 0 },
    }),
  ];
  // The planned line speaks 10 characters a second with this voice.
  expect(estimateSpeechSeconds('x'.repeat(30), 'es', planned)).toBeCloseTo(3, 5);
});

it('toggles a line mark from its button', () => {
  render(<DubReviewMark segment={lines[0]} scope={scope} line={1} />);
  const mark = screen.getByRole('button');
  expect(mark).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(mark);
  expect(screen.getByRole('button')).toHaveAttribute('aria-pressed', 'true');
});

it('shows progress and jumps to the next unchecked line', () => {
  const onSelect = vi.fn();
  act(() => setReviewed(scope, lines[0], true));
  render(<DubReviewProgress segments={lines} scope={scope} selectedId="a" onSelect={onSelect} />);
  const progress = screen.getByRole('button');
  expect(progress).toHaveTextContent('1/3');
  fireEvent.click(progress);
  expect(onSelect).toHaveBeenCalledWith('b');
});

it('offers loop and speed beside the preview', () => {
  render(<DubReviewTransport />);
  fireEvent.click(screen.getByRole('button', { name: 'segmentEditing.review_loop' }));
  expect(dubReview.state.loop).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: /review_speed/ }));
  expect(dubReview.state.rate).toBe(1.25);
});

it('warns while typing when the words outrun the slot', () => {
  const { rerender } = render(
    <DubLengthBudget segment={line('a', 'x'.repeat(20))} segments={lines} code="es" />,
  );
  expect(screen.getByRole('status')).toHaveAttribute('data-fit', 'fits');
  rerender(<DubLengthBudget segment={line('a', 'x'.repeat(60))} segments={lines} code="es" />);
  expect(screen.getByRole('status')).toHaveAttribute('data-fit', 'over');
});
