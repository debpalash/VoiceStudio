/** True when the system asks for less motion: scripted animation and smooth scrolling stay off. */
export const prefersReducedMotion = () =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const timers = new WeakMap<HTMLElement, number>();

/**
 * Replays a one-shot highlight on an element by setting `data-activated` for
 * its length; the stylesheet owns the look.
 */
export function flash(element: Element | null | undefined, ms = 750) {
  if (!(element instanceof HTMLElement)) return;
  window.clearTimeout(timers.get(element));
  delete element.dataset.activated;
  // Reading layout restarts the animation when the same element flashes twice.
  void element.offsetWidth;
  element.dataset.activated = '';
  timers.set(
    element,
    window.setTimeout(() => delete element.dataset.activated, ms),
  );
}
