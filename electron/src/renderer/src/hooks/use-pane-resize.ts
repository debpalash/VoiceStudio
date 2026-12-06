import { useLayoutEffect, useRef, useState } from 'react';
import type { HTMLAttributes } from 'react';

/**
 * Last measured space per pane. A page that remounts (every navigation) starts
 * from it, so the first layout measurement matches and React skips the second
 * render of the whole page that a placeholder width forced.
 */
const lastAvailable = new Map<string, number>();

export function usePaneResize({
  storageKey,
  side,
  minimum = 280,
  initial = 360,
  initialFraction,
  maximum = Infinity,
  reserve = 320,
  enabled = true,
  rendered = false,
}: {
  storageKey: string;
  side: 'left' | 'right';
  minimum?: number;
  initial?: number;
  initialFraction?: number;
  maximum?: number;
  reserve?: number;
  enabled?: boolean;
  /**
   * The pane's CSS may size it differently until the user picks a width (a
   * layout that fits the window). Drags and arrow keys then start from the
   * width on screen, read from the separator's parent, so nothing jumps.
   */
  rendered?: boolean;
}) {
  const host = useRef<HTMLElement>(null);
  const drag = useRef<{ x: number; width: number } | null>(null);
  const [available, setAvailable] = useState(
    () => lastAvailable.get(storageKey) ?? initial + reserve,
  );
  const limit = Math.max(minimum, Math.min(maximum, available - reserve));
  const defaultWidth = initialFraction ? Math.round(available * initialFraction) : initial;
  const [preferred, setPreferred] = useState<number | undefined>(() => {
    try {
      const width = Number(localStorage.getItem(storageKey));
      return Number.isFinite(width) && width >= minimum ? width : undefined;
    } catch {
      return undefined;
    }
  });
  const width = Math.max(minimum, Math.min(preferred ?? defaultWidth, limit));
  // The width on screen, when CSS may fit the pane differently: what the
  // separator announces, so arrow keys move from the value users hear.
  const [shown, setShown] = useState<number | undefined>(undefined);
  // Re-checked after every render: a pane that remounts elsewhere (Dubbing's
  // dock and grid) is measured in its new place, not the one it left.
  const watched = useRef<{ host: HTMLElement | null; key: string; stop: () => void } | null>(null);
  useLayoutEffect(() => {
    const key = [enabled, maximum, minimum, rendered, reserve, storageKey].join('|');
    if (watched.current?.host === host.current && watched.current?.key === key) return;
    watched.current?.stop();
    watched.current = { host: host.current, key, stop: () => {} };
    let parent = host.current?.parentElement ?? null;
    while (
      parent &&
      (parent.clientWidth === 0 || window.getComputedStyle(parent).display === 'contents')
    )
      parent = parent.parentElement;
    if (!enabled || !parent) return;
    const measured = parent;
    const pane = rendered ? host.current : null;
    const measure = () => {
      lastAvailable.set(storageKey, measured.clientWidth);
      setAvailable(measured.clientWidth);
      if (pane) setShown(Math.round(pane.getBoundingClientRect().width) || undefined);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(measured);
    if (pane) observer.observe(pane);
    watched.current.stop = () => observer.disconnect();
  });
  useLayoutEffect(
    () => () => {
      watched.current?.stop();
      watched.current = null;
    },
    [],
  );
  const current = (separator: HTMLElement) =>
    (rendered && separator.parentElement?.getBoundingClientRect().width) || width;
  const resize = (value: number) => {
    const next = Math.max(minimum, Math.min(value, limit));
    setPreferred(next);
    try {
      localStorage.setItem(storageKey, String(next));
    } catch {
      /* Session layout remains usable. */
    }
  };
  const reset = () => {
    setPreferred(undefined);
    try {
      localStorage.removeItem(storageKey);
    } catch {
      /* Session layout remains usable. */
    }
  };
  const separatorProps: HTMLAttributes<HTMLDivElement> = {
    role: 'separator',
    tabIndex: 0,
    'aria-orientation': 'vertical',
    'aria-valuemin': minimum,
    'aria-valuemax': limit,
    'aria-valuenow': (rendered && shown) || width,
    'aria-keyshortcuts': 'Home',
    onPointerDown: (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      drag.current = { x: event.clientX, width: current(event.currentTarget) };
      event.currentTarget.setPointerCapture(event.pointerId);
    },
    onPointerMove: (event) => {
      if (drag.current)
        resize(drag.current.width + (event.clientX - drag.current.x) * (side === 'left' ? 1 : -1));
    },
    onPointerUp: (event) => {
      drag.current = null;
      if (event.currentTarget.hasPointerCapture(event.pointerId))
        event.currentTarget.releasePointerCapture(event.pointerId);
    },
    onPointerCancel: () => {
      drag.current = null;
    },
    onLostPointerCapture: () => {
      drag.current = null;
    },
    onDoubleClick: reset,
    onKeyDown: (event) => {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        resize(
          current(event.currentTarget) +
            (event.key === 'ArrowRight' ? 20 : -20) * (side === 'left' ? 1 : -1),
        );
      }
      if (event.key === 'Home') {
        event.preventDefault();
        reset();
      }
    },
  };
  return { host, width, custom: preferred !== undefined, separatorProps };
}
