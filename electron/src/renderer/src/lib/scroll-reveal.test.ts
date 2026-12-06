import { afterEach, expect, it, vi } from 'vitest';
import type { UIEvent } from 'react';
import { SCROLL_REVEAL_MS, revealScrollbar } from './scroll-reveal';

afterEach(() => vi.useRealTimers());

const scroll = (element: HTMLElement) =>
  revealScrollbar({ currentTarget: element } as unknown as UIEvent<HTMLElement>);

it('shows the scrollbar while scrolling and hides it once scrolling stops', () => {
  vi.useFakeTimers();
  const list = document.createElement('div');
  expect(list.hasAttribute('data-scrolling')).toBe(false);
  scroll(list);
  expect(list.hasAttribute('data-scrolling')).toBe(true);
  vi.advanceTimersByTime(SCROLL_REVEAL_MS - 100);
  // Still scrolling: the hide waits for the last scroll.
  scroll(list);
  vi.advanceTimersByTime(SCROLL_REVEAL_MS - 100);
  expect(list.hasAttribute('data-scrolling')).toBe(true);
  vi.advanceTimersByTime(100);
  expect(list.hasAttribute('data-scrolling')).toBe(false);
});
