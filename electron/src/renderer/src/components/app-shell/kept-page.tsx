import { createContext, useContext, useLayoutEffect, useRef, type ReactNode } from 'react';

type Register = (read: () => string) => void;
const KeptPageContext = createContext<Register | null>(null);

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
export function KeptPage({ children, onStale }: { children: ReactNode; onStale: () => void }) {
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
      element?.querySelectorAll('audio, video').forEach((media) => (media as HTMLMediaElement).pause());
      hiddenAs.current = read.current?.() ?? '';
    };
  }, []);
  return (
    <KeptPageContext.Provider value={register}>
      <div ref={host} data-slot="kept-page" className="contents">
        {children}
      </div>
    </KeptPageContext.Provider>
  );
}
