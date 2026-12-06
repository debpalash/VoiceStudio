import { afterEach, expect, it, vi } from 'vitest';
import { flash, prefersReducedMotion } from './motion';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('marks an element for the length of the highlight, restarting on a second call', () => {
  vi.useFakeTimers();
  const row = document.createElement('div');
  flash(row, 500);
  expect(row.dataset.activated).toBe('');
  vi.advanceTimersByTime(400);
  flash(row, 500);
  vi.advanceTimersByTime(400);
  // The first call's timer no longer ends the second highlight early.
  expect(row.dataset.activated).toBe('');
  vi.advanceTimersByTime(100);
  expect(row.dataset.activated).toBeUndefined();
});

it('ignores a missing element', () => {
  expect(() => flash(null)).not.toThrow();
});

it('follows the system setting for reduced motion', () => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: query.includes('reduce') }));
  expect(prefersReducedMotion()).toBe(true);
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  expect(prefersReducedMotion()).toBe(false);
});
