/**
 * Silence the preview player without touching its `muted` or `volume`, which
 * stay the user's (and what its native controls show). The element is routed
 * through a gain node once; that routing cannot be undone, so releasing it just
 * restores the gain.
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

/** Resolves to the release function, or null when the preview cannot be silenced. */
export async function silencePreview(media: HTMLMediaElement): Promise<(() => void) | null> {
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
    gain.gain.value = 0;
    return () => {
      gain.gain.value = 1;
    };
  } catch {
    return null;
  }
}
