// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DubPageModel } from './use-dub-page-model';

vi.mock('./dub-cue-inspector', () => ({
  DubCueInspector: ({ onClose }: { onClose: () => void }) => (
    <button type="button" onClick={onClose}>
      close
    </button>
  ),
}));
import { DubInspectorSlot } from './dub-inspector-slot';

const scrollToIndex = vi.fn();
beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  scrollToIndex.mockClear();
});

function closeOptions() {
  const model = {
    session: {},
    profiles: {},
    publishedPlayback: {},
    compact: true,
    inspectorIndex: 91,
    inspectedCue: { id: 'a', text: '' },
    readySpeechIds: new Set(),
    setExpandedSegmentId: () => {},
    segmentVirtualizer: { scrollToIndex },
  } as unknown as DubPageModel;
  render(
    <>
      <button id="dub-cue-trigger-91" type="button">
        options
      </button>
      <input aria-label="Go to segment" />
      <DubInspectorSlot model={model} />
    </>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'close' }));
}

it('returns to the line when its options close', () => {
  closeOptions();
  vi.advanceTimersByTime(100);
  expect(scrollToIndex).toHaveBeenCalledWith(91, expect.anything());
  expect(screen.getByRole('button', { name: 'options' })).toHaveFocus();
});

it.each([0, 17])('leaves someone already typing a line number alone after %i ms', (ms) => {
  closeOptions();
  vi.advanceTimersByTime(ms);
  scrollToIndex.mockClear();
  const jump = screen.getByRole('textbox', { name: 'Go to segment' });
  jump.focus();
  vi.advanceTimersByTime(100);
  expect(jump).toHaveFocus();
  expect(scrollToIndex).not.toHaveBeenCalled();
});
