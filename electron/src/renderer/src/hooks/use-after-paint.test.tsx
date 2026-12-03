import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AfterPaint, setAfterPaintDeferred } from './use-after-paint';

beforeEach(() => {
  vi.useFakeTimers();
  setAfterPaintDeferred(true);
});
afterEach(() => {
  cleanup();
  setAfterPaintDeferred(false);
  vi.useRealTimers();
});

it('paints the fallback first and the heavy content after that frame', async () => {
  render(<AfterPaint fallback={<p>loading</p>}><p>heavy</p></AfterPaint>);
  expect(screen.getByText('loading')).toBeInTheDocument();
  expect(screen.queryByText('heavy')).toBeNull();
  await act(async () => {
    vi.advanceTimersToNextFrame();
    await vi.runAllTimersAsync();
  });
  expect(screen.getByText('heavy')).toBeInTheDocument();
});

it('cancels the deferred render when the page is left before it paints', () => {
  const view = render(<AfterPaint><p>heavy</p></AfterPaint>);
  view.unmount();
  expect(() => act(() => vi.runAllTimers())).not.toThrow();
});
