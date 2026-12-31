import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { RunningTake } from '@/hooks/use-generate';
import { cloneSettingsStore, DEFAULT_CLONE_SETTINGS } from '@/lib/store/clone-settings';
import { qualityOfferStore } from '@/lib/store/quality-offer';
import { SLOW_TAKE_NOTE_MS, SlowTakeNote } from './slow-take-note';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const take: RunningTake = { id: 'a', engineId: 'omnivoice', device: 'cpu', steps: 32 };
const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  cloneSettingsStore.setState(() => ({ ...DEFAULT_CLONE_SETTINGS }));
  qualityOfferStore.setState((prev) => ({ ...prev, muted: [], dismissed: [], applied: null }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('offers faster settings once a take has rendered on the processor for two minutes', () => {
  const restart = vi.fn();
  const view = render(<SlowTakeNote take={take} stage="loading" onRestart={restart} />);
  wait(SLOW_TAKE_NOTE_MS * 5);
  expect(view.container).toBeEmptyDOMElement();
  view.rerender(<SlowTakeNote take={take} stage="generating" onRestart={restart} />);
  wait(SLOW_TAKE_NOTE_MS - 1);
  expect(view.container).toBeEmptyDOMElement();
  wait(1);
  expect(screen.getByRole('status')).toHaveTextContent('cloneQuality.slowNow');
  expect(cloneSettingsStore.state.steps).toBeNull();
  fireEvent.click(screen.getByRole('button'));
  expect(restart).toHaveBeenCalledWith('a', 16);
  expect(cloneSettingsStore.state.steps).toBe(16);
  // The next take gets its own two minutes.
  view.rerender(
    <SlowTakeNote take={{ ...take, id: 'b', steps: 16 }} stage="generating" onRestart={restart} />,
  );
  expect(view.container).toBeEmptyDOMElement();
});

it('gives a retried take its own two minutes', () => {
  const view = render(<SlowTakeNote take={take} stage="generating" onRestart={vi.fn()} />);
  wait(SLOW_TAKE_NOTE_MS);
  expect(screen.getByRole('status')).toBeInTheDocument();
  view.rerender(
    <SlowTakeNote take={{ ...take, id: 'b' }} stage="generating" onRestart={vi.fn()} />,
  );
  view.rerender(<SlowTakeNote take={take} stage="generating" onRestart={vi.fn()} />);
  expect(view.container).toBeEmptyDOMElement();
  wait(SLOW_TAKE_NOTE_MS);
  expect(screen.getByRole('status')).toBeInTheDocument();
});

it.each([
  ['on a GPU', { ...take, device: 'cuda' }],
  ['when the device is unknown', { ...take, device: undefined }],
  ['when the engine has no faster setting', { ...take, engineId: 'kittentts' }],
  ['at the lowest setting already', { ...take, steps: 8 }],
])('stays silent %s', (_name, running) => {
  const view = render(<SlowTakeNote take={running} stage="generating" onRestart={vi.fn()} />);
  wait(SLOW_TAKE_NOTE_MS * 2);
  expect(view.container).toBeEmptyDOMElement();
});

it("respects Don't ask again", () => {
  qualityOfferStore.setState((prev) => ({ ...prev, muted: ['omnivoice'] }));
  const view = render(<SlowTakeNote take={take} stage="generating" onRestart={vi.fn()} />);
  wait(SLOW_TAKE_NOTE_MS * 2);
  expect(view.container).toBeEmptyDOMElement();
});
