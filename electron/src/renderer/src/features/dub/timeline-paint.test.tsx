import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { usePaintedCues } from './timeline-paint';

vi.stubGlobal(
  'ResizeObserver',
  class {
    observe() {}
    disconnect() {}
  },
);
vi.stubGlobal(
  'MutationObserver',
  class {
    observe() {}
    disconnect() {}
  },
);

it('keeps the cue arrays when scrolling leaves the same cues as elements', async () => {
  // A new array every scroll frame rebuilt the canvas layer and repainted it.
  const view = document.createElement('div');
  let left = 0;
  Object.defineProperty(view, 'scrollLeft', { get: () => left });
  Object.defineProperty(view, 'clientWidth', { get: () => 400 });
  const segments = Array.from({ length: 3 }, (_, i) => ({ id: `c${i}`, start: i, end: i + 0.5 }));
  const options = {
    host: { current: document.createElement('div') },
    viewport: { current: view },
    segments,
    duration: 10,
    trackWidth: 1000,
    keep: [],
    overlaps: new Set<string>(),
  };
  const { result } = renderHook(() => usePaintedCues(options));
  const renders = () => result.current.elementIndexes;
  await waitFor(() => expect(renders()).toEqual([0, 1, 2]));
  const before = renders();
  left = 20;
  act(() => {
    view.dispatchEvent(new Event('scroll'));
  });
  await act(() => new Promise((done) => requestAnimationFrame(() => done(undefined))));
  expect(renders()).toBe(before);
});
