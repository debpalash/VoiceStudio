/**
 * Silence or boost a player without touching its `muted` or `volume`: they stay
 * the user's (and what its native controls show), and cannot exceed 100%. The
 * element is routed through a gain node once; that routing cannot be undone, so
 * releasing it just restores the gain.
 */
type Route = { context: AudioContext; gain: GainNode };

const routes = new WeakMap<HTMLMediaElement, Route>();
let shared: AudioContext | undefined;

/** Cross-origin media is silent in an audio graph for good, so it is never routed. */
function sameOrigin(media: HTMLMediaElement): boolean {
  const source = media.currentSrc || media.getAttribute('src');
  if (!source) return true;
  const url = new URL(source, window.location.href);
  return url.protocol === window.location.protocol && url.host === window.location.host;
}

/** The running gain node `media` is heard through, or null when it cannot have one. */
async function routed(media: HTMLMediaElement): Promise<GainNode | null> {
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
        route = { context, gain };
        routes.set(media, route);
        // The system can suspend the graph; the element is heard only through it.
        media.addEventListener('play', () => void context.resume());
      }
    }
    const { context, gain } = route;
    await context.resume();
    return gain;
  } catch {
    return null;
  }
}

/** Resolves to the release function, or null when the preview cannot be silenced. */
export async function silencePreview(media: HTMLMediaElement): Promise<(() => void) | null> {
  const node = await routed(media);
  if (!node) return null;
  node.gain.value = 0;
  return () => {
    node.gain.value = 1;
  };
}

/** The latest boost asked for while a player's gain node is being set up. */
const wantedBoost = new WeakMap<HTMLMediaElement, number>();

/** Play `media` louder than its own volume allows. A gain up to 1 needs no boost. */
export function boostMedia(media: HTMLMediaElement, gain: number): void {
  const boost = Math.max(1, gain);
  const route = routes.get(media);
  if (route) {
    route.gain.gain.value = boost;
    return;
  }
  const settingUp = wantedBoost.has(media);
  if (!settingUp && boost === 1) return;
  wantedBoost.set(media, boost);
  if (settingUp) return;
  void routed(media).then((node) => {
    if (node) node.gain.value = wantedBoost.get(media) ?? 1;
    wantedBoost.delete(media);
  });
}
