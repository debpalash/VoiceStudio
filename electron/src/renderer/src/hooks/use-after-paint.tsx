import { startTransition, useEffect, useState, type ReactNode } from 'react';

let deferred = true;
/** Tests render synchronously; `use-after-paint.test.tsx` covers the deferral itself. */
export function setAfterPaintDeferred(value: boolean) {
  deferred = value;
}

/**
 * False for a component's first painted frame, then true. The switch happens in
 * a transition after the browser has painted, so a page shows its frame and
 * controls at once and its heavy regions (long lists, references, editors)
 * render next without blocking clicks or typing.
 */
export function useAfterPaint(): boolean {
  const [ready, setReady] = useState(!deferred);
  useEffect(() => {
    if (ready) return;
    let timer = 0;
    // rAF runs before the paint; the task after it runs once the frame is on screen.
    const frame = requestAnimationFrame(() => {
      timer = window.setTimeout(() => startTransition(() => setReady(true)));
    });
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [ready]);
  return ready;
}

/** Renders `fallback` until the first frame is painted, then `children`. */
export function AfterPaint({ children, fallback = null }: { children: ReactNode; fallback?: ReactNode }) {
  return useAfterPaint() ? children : fallback;
}
