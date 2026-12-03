import { Activity, Suspense, useState, type ComponentType } from 'react';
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

export function KeepAliveOutlet() {
  const router = useRouter();
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const [kept, setKept] = useState<{ path: string; generation: number }[]>([]);
  const current = KEPT_PATHS.includes(pathname) ? pathname : null;
  if (current && !kept.some((page) => page.path === current))
    setKept((pages) => [...pages, { path: current, generation: 0 }]);
  const rebuild = (path: string) =>
    setKept((pages) =>
      pages.map((page) => (page.path === path ? { ...page, generation: page.generation + 1 } : page)),
    );
  return (
    <>
      {kept.map(({ path, generation }) => {
        const Page = router.routesByPath[path as keyof typeof router.routesByPath]?.options
          .component as ComponentType | undefined;
        if (!Page) return null;
        return (
          <Activity key={path} mode={path === current ? 'visible' : 'hidden'}>
            <KeptPage key={generation} onStale={() => rebuild(path)}>
              <CatchBoundary getResetKey={() => `${path}:${generation}`} errorComponent={router.options.defaultErrorComponent}>
                <Suspense fallback={null}>
                  <Page />
                </Suspense>
              </CatchBoundary>
            </KeptPage>
          </Activity>
        );
      })}
      {!current && <Outlet />}
    </>
  );
}
