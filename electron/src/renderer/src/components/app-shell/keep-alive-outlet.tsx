import { Activity, Suspense, useEffect, useRef, useState, type ComponentType } from 'react';
import { CatchBoundary, Outlet, useRouter, useRouterState } from '@tanstack/react-router';
import { KeptPage } from './kept-page';

/**
 * Pages kept mounted, hidden, after you leave them, so going back shows them at
 * once with their scroll position and work in progress instead of rebuilding
 * them (Dubbing took ~250 ms at 4x CPU to rebuild, ~30 ms to show again).
 *
 * A page may join only if it reads no route params or search (a hidden page
 * still renders, against whatever address is current) and it names what it
 * shows with useKeptPageIdentity when it holds state about that content.
 */
export const KEPT_PATHS: readonly string[] = ['/dub'];

export function KeepAliveOutlet({ parked = false }: { parked?: boolean }) {
  const router = useRouter();
  // What each kept page holds until it is really discarded (see useReleaseOnDiscard).
  const holdings = useRef(new Map<string, Set<() => void>>());
  const holdingsOf = (path: string) => {
    let set = holdings.current.get(path);
    if (!set) holdings.current.set(path, (set = new Set()));
    return set;
  };
  const discard = (path: string) => {
    const set = holdings.current.get(path);
    set?.forEach((release) => release());
    set?.clear();
  };
  useEffect(
    () => () => {
      for (const path of holdings.current.keys()) discard(path);
    },
    [],
  );
  // The route the router has finished loading, not the address: the address
  // changes before the page's code arrives, and rendering a lazy page then
  // suspends it mid-load (React reports a conditional use()). <Outlet> follows
  // these same matches, so both always agree on the page.
  const pathname = useRouterState({ select: (state) => state.matches.at(-1)?.fullPath ?? '' });
  const [kept, setKept] = useState<{ path: string; generation: number }[]>([]);
  const current = KEPT_PATHS.includes(pathname) ? pathname : null;
  if (current && !kept.some((page) => page.path === current))
    setKept((pages) => [...pages, { path: current, generation: 0 }]);
  const rebuild = (path: string) => {
    discard(path);
    setKept((pages) =>
      pages.map((page) =>
        page.path === path ? { ...page, generation: page.generation + 1 } : page,
      ),
    );
  };
  // The page you are on comes first in the document, so lookups that take the
  // first match (`document.querySelector('main')`, landmarks, tests) find it
  // rather than a hidden kept page. Keyed, so reordering keeps each page's state.
  const order = [...kept].sort((a, b) => Number(b.path === current) - Number(a.path === current));
  return (
    <>
      {/* Parked: Settings or Pro is showing elsewhere; keep the kept pages, hidden. */}
      {!current && !parked && <Outlet />}
      {order.map(({ path, generation }) => {
        const Page = router.routesByPath[path as keyof typeof router.routesByPath]?.options
          .component as ComponentType | undefined;
        if (!Page) return null;
        return (
          <Activity key={path} mode={path === current ? 'visible' : 'hidden'}>
            <KeptPage key={generation} holdings={holdingsOf(path)} onStale={() => rebuild(path)}>
              <CatchBoundary
                getResetKey={() => `${path}:${generation}`}
                errorComponent={router.options.defaultErrorComponent}
              >
                <Suspense fallback={null}>
                  <Page />
                </Suspense>
              </CatchBoundary>
            </KeptPage>
          </Activity>
        );
      })}
    </>
  );
}
