import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  type ReactNode,
} from 'react';
import { revokeObjectUrl } from '@/lib/audio/object-url';

type Register = (read: () => string) => void;
const KeptPageContext = createContext<Register | null>(null);
const HoldingsContext = createContext<Set<() => void> | null>(null);

/**
 * Releases what a page holds when the page really goes away. A kept page's
 * effects also clean up each time it hides, while its state survives, so
 * releasing in a plain cleanup would leave that state pointing at something
 * freed (a revoked object URL plays nothing when you come back).
 */
export function useReleaseOnDiscard(release: () => void) {
  const holdings = useContext(HoldingsContext);
  const latest = useRef(release);
  useLayoutEffect(() => {
    latest.current = release;
  });
  const run = useRef(() => latest.current()).current;
  useEffect(() => {
    if (!holdings) return run;
    holdings.add(run);
  }, [holdings, run]);
}

/** Owns an object URL kept in state: revoked when replaced or when the page is discarded. */
export function useOwnedObjectUrl(url: string | null | undefined) {
  const held = useRef(url);
  useEffect(() => {
    if (held.current !== url) revokeObjectUrl(held.current);
    held.current = url;
  }, [url]);
  useReleaseOnDiscard(() => revokeObjectUrl(held.current));
}

/**
 * Names what a kept page is showing (for Dubbing, the open dub). If it differs
 * when the page is shown again, the page is rebuilt instead of reused, so state
 * from the previous dub never carries over. `read` must be stable.
 */
export function useKeptPageIdentity(read: () => string) {
  const register = useContext(KeptPageContext);
  register?.(read);
}

/**
 * One page kept mounted under an <Activity>. Hiding runs the page's effect
 * cleanups like an unmount, but its media elements stay in the document and
 * would keep playing, so they are paused here, as removal from the document
 * pauses them. `onStale` asks the owner to rebuild the page.
 */
export function KeptPage({
  children,
  holdings,
  onStale,
}: {
  children: ReactNode;
  holdings?: Set<() => void>;
  onStale: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const read = useRef<(() => string) | null>(null);
  const hiddenAs = useRef<string | null>(null);
  const stale = useRef(onStale);
  stale.current = onStale;
  const register = useRef<Register>((next) => {
    read.current = next;
  }).current;
  useLayoutEffect(() => {
    if (hiddenAs.current !== null && read.current && read.current() !== hiddenAs.current)
      stale.current();
    hiddenAs.current = null;
    const element = host.current;
    return () => {
      element
        ?.querySelectorAll('audio, video')
        .forEach((media) => (media as HTMLMediaElement).pause());
      hiddenAs.current = read.current?.() ?? '';
    };
  }, []);
  return (
    <KeptPageContext.Provider value={register}>
      <HoldingsContext.Provider value={holdings ?? null}>
        <div ref={host} data-slot="kept-page" className="contents">
          {children}
        </div>
      </HoldingsContext.Provider>
    </KeptPageContext.Provider>
  );
}
