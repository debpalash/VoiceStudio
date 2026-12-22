/**
 * Silence or boost a player without touching its `muted` or `volume`: they stay
 * the user's (and what its native controls show), and cannot exceed 100%. The
 * element is routed through a gain node once; that routing cannot be undone, so
 * releasing it just restores the gain.
 */
/** `holds`: who wants the element silent. It is heard again when the last one lets go. */
type Route = { context: AudioContext; gain: GainNode; holds: Set<object> };

const routes = new WeakMap<HTMLMediaElement, Route>();
let shared: AudioContext | undefined;

/** Cross-origin media is silent in an audio graph for good, so it is never routed. */
function sameOrigin(media: HTMLMediaElement): boolean {
  const source = media.currentSrc || media.getAttribute('src');
  if (!source) return true;
  const url = new URL(source, window.location.href);
  return url.protocol === window.location.protocol && url.host === window.location.host;
}

/** The running graph `media` is heard through, or null when it cannot have one. */
async function routed(media: HTMLMediaElement): Promise<Route | null> {
  if (typeof AudioContext === 'undefined' || !sameOrigin(media)) return null;
  try {
    let route = routes.get(media);
    if (!route) {
      const context = (shared ??= new AudioContext());
      // A browser can hold the graph until a gesture; pressing play is one.
      const start = () => void context.resume();
      media.addEventListener('play', start);
      try {
        await context.resume();
      } finally {
        media.removeEventListener('play', start);
      }
      // A suspended graph would leave the preview silent after release.
      if (context.state !== 'running') return null;
      route = routes.get(media);
      if (!route) {
        const gain = context.createGain();
        context.createMediaElementSource(media).connect(gain);
        gain.connect(context.destination);
        route = { context, gain, holds: new Set() };
        routes.set(media, route);
        // The system can suspend the graph; the element is heard only through it.
        media.addEventListener('play', () => void context.resume());
      }
    }
    await route.context.resume();
    return route;
  } catch {
    return null;
  }
}

/** Resolves to the release function, or null when the preview cannot be silenced. */
export async function silencePreview(media: HTMLMediaElement): Promise<(() => void) | null> {
  const route = await routed(media);
  if (!route) return null;
  const hold = {};
  route.holds.add(hold);
  route.gain.gain.value = 0;
  return () => {
    route.holds.delete(hold);
    if (!route.holds.size) route.gain.gain.value = 1;
  };
}

/** The latest boost asked for while a player's gain node is being set up. */
const wantedBoost = new WeakMap<HTMLMediaElement, number>();

/** Play `media` louder than its own volume allows. A gain up to 1 needs no boost. */
export function boostMedia(media: HTMLMediaElement, gain: number): void {
  const boost = Math.max(1, gain);
  // Setup applies whatever was asked for last, even once the graph exists.
  const settingUp = wantedBoost.has(media);
  if (settingUp) {
    wantedBoost.set(media, boost);
    return;
  }
  const route = routes.get(media);
  if (route) {
    route.gain.gain.value = boost;
    return;
  }
  if (boost === 1) return;
  wantedBoost.set(media, boost);
  void routed(media).then((ready) => {
    if (ready) ready.gain.gain.value = wantedBoost.get(media) ?? 1;
    wantedBoost.delete(media);
  });
}
