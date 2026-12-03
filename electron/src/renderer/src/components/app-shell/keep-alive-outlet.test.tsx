import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const where = vi.hoisted(() => ({ path: '/dub', address: '' }));

vi.mock('@tanstack/react-router', () => ({
  Outlet: () => <main data-page="live" />,
  CatchBoundary: ({ children }: { children: unknown }) => <>{children as never}</>,
  useRouter: () => ({
    routesByPath: { '/dub': { options: { component: () => <main data-page="dub" /> } } },
    options: {},
  }),
  useRouterState: ({ select }: { select: (s: unknown) => unknown }) =>
    select({
      location: { pathname: where.address || where.path },
      matches: [{ fullPath: '/' }, { fullPath: where.path }],
    }),
}));
import { KeepAliveOutlet } from './keep-alive-outlet';

afterEach(cleanup);

it('puts the page you are on ahead of a hidden kept page', () => {
  // `document.querySelector('main')` (and similar lookups in app code and the
  // smokes) must find the visible page, not Dubbing kept hidden behind it.
  where.path = '/dub';
  const { container, rerender } = render(<KeepAliveOutlet />);
  expect(container.querySelector('main')?.dataset.page).toBe('dub');
  where.path = '/clone';
  rerender(<KeepAliveOutlet />);
  expect(container.querySelectorAll('main')).toHaveLength(2);
  expect(container.querySelector('main')?.dataset.page).toBe('live');
  where.path = '/dub';
  rerender(<KeepAliveOutlet />);
  expect(container.querySelector('main')?.dataset.page).toBe('dub');
});

it('keeps showing the current page until the next one has loaded', () => {
  // While /dub's code loads, the address is /dub but the router still renders
  // the previous match; the kept page must not render (and suspend) early.
  where.path = '/clone';
  where.address = '/dub';
  const { container } = render(<KeepAliveOutlet />);
  expect(container.querySelector('main')?.dataset.page).toBe('live');
  expect(container.querySelectorAll('main')).toHaveLength(1);
  where.address = '';
});
