import { useLayoutEffect, type RefObject } from 'react';

/**
 * Keeps a sticky bar pinned just under another sticky element of the same
 * scroller (Project setup's step guide), so the two never stack on top of
 * each other. Without that element the bar keeps its own `top`.
 */
export function useStickyBelow(
  bar: RefObject<HTMLElement | null>,
  above: string,
  enabled = true,
): void {
  useLayoutEffect(() => {
    const element = enabled ? bar.current : null;
    const scroller = element?.parentElement?.closest<HTMLElement>(
      '[data-slot="secondary-sidebar-content"]',
    );
    const guide = scroller?.querySelector<HTMLElement>(above);
    if (!element || !guide || getComputedStyle(guide).position !== 'sticky') return;
    const place = () => {
      const top = parseFloat(getComputedStyle(guide).top) || 0;
      element.style.top = `${top + guide.offsetHeight}px`;
    };
    place();
    const observer = new ResizeObserver(place);
    observer.observe(guide);
    return () => {
      observer.disconnect();
      element.style.top = '';
    };
  }, [bar, above, enabled]);
}
