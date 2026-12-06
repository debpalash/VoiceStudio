import type { UIEvent } from 'react';

const timers = new WeakMap<HTMLElement, ReturnType<typeof setTimeout>>();

/** How long the scrollbar stays after the last scroll, in milliseconds. */
export const SCROLL_REVEAL_MS = 900;

/**
 * `onScroll` for a `.scroll-reveal` element: marks it as scrolling so its
 * scrollbar shows, and clears the mark once scrolling has stopped.
 */
export function revealScrollbar(event: UIEvent<HTMLElement>) {
  const element = event.currentTarget;
  element.dataset.scrolling = '';
  clearTimeout(timers.get(element));
  timers.set(
    element,
    setTimeout(() => {
      delete element.dataset.scrolling;
      timers.delete(element);
    }, SCROLL_REVEAL_MS),
  );
}
