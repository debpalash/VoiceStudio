import { prefersReducedMotion } from '@/lib/motion';

/** The move each slot is running; only that move may restore the slot's styles. */
const moving = new WeakMap<HTMLElement, Animation>();

const GLIDE = { duration: 260, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' } as const;

/**
 * Where a panel is drawn: its slot's place `rect`, offset by a move still in
 * flight (which runs from top left), so an interrupted move starts from there
 * and never jumps back to the destination it had not reached.
 */
export function drawnAt(node: HTMLElement, rect: DOMRect | undefined): DOMRect | undefined {
  const running = typeof node.getAnimations === 'function' ? node.getAnimations() : [];
  if (!rect || !running.length) return rect;
  const transform = getComputedStyle(node).transform;
  for (const animation of running) animation.cancel();
  if (!transform || transform === 'none' || typeof DOMMatrix === 'undefined') return rect;
  const { a, d, e, f } = new DOMMatrix(transform);
  return new DOMRect(rect.left + e, rect.top + f, rect.width * a, rect.height * d);
}

/** Moves a panel from where it sat to where it now is; one that just joined fades in. */
export function glide(
  slot: HTMLElement,
  node: HTMLElement,
  from: DOMRect | undefined,
  now: DOMRect,
) {
  if (typeof node.animate !== 'function' || prefersReducedMotion()) return;
  if (!now.width || !now.height) return;
  const was = drawnAt(node, from);
  if (!was?.width || !was.height) {
    node.animate(
      [
        { opacity: 0, transform: 'scale(0.985)' },
        { opacity: 1, transform: 'none' },
      ],
      GLIDE,
    );
    return;
  }
  const dx = was.left - now.left;
  const dy = was.top - now.top;
  const sx = was.width / now.width;
  const sy = was.height / now.height;
  if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(sx - 1) < 0.01 && Math.abs(sy - 1) < 0.01)
    return;
  // The slot clips its panel; for the length of the move it may travel in from outside.
  slot.style.overflow = 'visible';
  slot.style.zIndex = '1';
  const settle = () => {
    // A move that replaced this one owns the slot's styles now.
    if (moving.get(slot) !== run) return;
    moving.delete(slot);
    slot.style.overflow = '';
    slot.style.zIndex = '';
  };
  const run: Animation = node.animate(
    [
      { transformOrigin: 'top left', transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})` },
      { transformOrigin: 'top left', transform: 'none' },
    ],
    GLIDE,
  );
  moving.set(slot, run);
  run.addEventListener('finish', settle);
  run.addEventListener('cancel', settle);
}
