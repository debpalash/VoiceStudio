import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

const route = vi.hoisted(() => ({ pathname: '/gallery' }));
vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: any) => select({ location: route }),
  Link: ({
    to,
    search,
    activeProps: _activeProps,
    activeOptions: _activeOptions,
    children,
    ...props
  }: any) => (
    <a href={search?.tool ? to + '?tool=' + search.tool : to} {...props}>
      {children}
    </a>
  ),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
import { WorkspaceNavigation } from './workspace-menu';

it('opens the current workflow, lets users collapse it, and follows route changes', () => {
  const { rerender } = render(<WorkspaceNavigation />);
  const voice = screen.getByRole('button', { name: 'nav.voice' });
  expect(voice).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('link', { name: 'nav.gallery' })).toHaveAttribute('href', '/gallery');
  // Groups away from the current page start closed.
  expect(screen.getByRole('button', { name: 'nav.automate' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  fireEvent.click(voice);
  expect(voice).toHaveAttribute('aria-expanded', 'false');
  route.pathname = '/audiobook';
  rerender(<WorkspaceNavigation />);
  expect(screen.getByRole('button', { name: 'nav.stories' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  expect(screen.getByRole('link', { name: 'audiobook.title' })).toHaveAttribute(
    'href',
    '/audiobook',
  );
});

it('keeps grouped destinations reachable from the compact rail', async () => {
  render(<WorkspaceNavigation compact />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.voice' }));
  expect(await screen.findByRole('link', { name: 'nav.clone_short' })).toHaveAttribute(
    'href',
    '/clone',
  );
  expect(screen.getByRole('link', { name: 'nav.gallery' })).toHaveAttribute('href', '/gallery');
});

it('opens a compact group for a mouse hover while ignoring touch hover', async () => {
  render(<WorkspaceNavigation compact />);
  const voice = screen.getByRole('button', { name: 'nav.voice' });
  fireEvent.pointerEnter(voice, { pointerType: 'touch' });
  expect(screen.queryByRole('link', { name: 'nav.clone_short' })).toBeNull();
  fireEvent.pointerEnter(voice, { pointerType: 'mouse' });
  fireEvent.mouseEnter(voice);
  fireEvent.mouseMove(voice);
  expect(await screen.findByRole('link', { name: 'nav.clone_short' })).toBeInTheDocument();
  expect(voice).toHaveAttribute('aria-expanded', 'true');
});

it('switches compact groups without leaving two navigation panels open', async () => {
  render(<WorkspaceNavigation compact />);
  const voice = screen.getByRole('button', { name: 'nav.voice' });
  fireEvent.click(voice);
  await screen.findByRole('link', { name: 'nav.gallery' });
  const stories = screen.getByRole('button', { name: 'nav.stories' });
  fireEvent.pointerEnter(stories, { pointerType: 'mouse' });
  fireEvent.mouseEnter(stories);
  fireEvent.mouseMove(stories);
  await screen.findByRole('link', { name: 'audiobook.title' });
  expect(stories).toHaveAttribute('aria-expanded', 'true');
  expect(voice).toHaveAttribute('aria-expanded', 'false');
});

it('keeps the compact flyout mounted until navigation changes the route', async () => {
  route.pathname = '/gallery';
  const { rerender } = render(<WorkspaceNavigation compact />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.voice' }));
  const clone = await screen.findByRole('link', { name: 'nav.clone_short' });
  fireEvent.click(clone);
  expect(clone).toBeInTheDocument();
  route.pathname = '/clone';
  rerender(<WorkspaceNavigation compact />);
  await waitFor(() => expect(screen.queryByRole('link', { name: 'nav.clone_short' })).toBeNull());
});

it('closes the compact flyout when choosing the current route again', async () => {
  route.pathname = '/gallery';
  render(<WorkspaceNavigation compact />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.voice' }));
  fireEvent.click(await screen.findByRole('link', { name: 'nav.gallery' }));
  await waitFor(() => expect(screen.queryByRole('link', { name: 'nav.gallery' })).toBeNull());
});

it('links to API activity from expanded navigation and the compact Automate group', async () => {
  const { rerender } = render(<WorkspaceNavigation />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.automate' }));
  expect(screen.getByRole('link', { name: 'nav.api_activity' })).toHaveAttribute(
    'href',
    '/api-activity',
  );
  rerender(<WorkspaceNavigation compact />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.automate' }));
  expect(await screen.findByRole('link', { name: 'nav.api_activity' })).toHaveAttribute(
    'href',
    '/api-activity',
  );
});

it('orders the compact rail: make, then projects, then tools and automation', () => {
  render(<WorkspaceNavigation compact />);
  const nav = screen.getByRole('navigation');
  const names = Array.from(nav.querySelectorAll('a, button')).map((node) =>
    node.getAttribute('aria-label'),
  );
  expect(names).toEqual([
    'nav.home',
    'nav.voice',
    'nav.stories',
    'nav.music',
    'nav.dub',
    'nav.transcribe',
    'projects.title',
    'tools.title',
    'nav.automate',
  ]);
});

it('moves focus between compact group links with arrow keys and returns to the trigger', async () => {
  render(<WorkspaceNavigation compact />);
  const group = screen.getByRole('button', { name: 'nav.voice' });
  group.focus();
  fireEvent.keyDown(group, { key: 'ArrowRight' });
  const first = await screen.findByRole('link', { name: 'nav.clone_short' });
  const last = screen.getByRole('link', { name: 'nav.gallery' });
  await waitFor(() => expect(first).toHaveFocus());
  fireEvent.keyDown(first, { key: 'ArrowUp' });
  expect(last).toHaveFocus();
  fireEvent.keyDown(last, { key: 'ArrowDown' });
  expect(first).toHaveFocus();
  fireEvent.keyDown(first, { key: 'ArrowLeft' });
  await waitFor(() => expect(group).toHaveAttribute('aria-expanded', 'false'));
  expect(group).toHaveFocus();
});

it('marks Automate as current on any of its pages', () => {
  route.pathname = '/integrations';
  render(<WorkspaceNavigation compact />);
  expect(screen.getByRole('button', { name: 'nav.automate' })).toHaveAttribute(
    'data-active',
    'true',
  );
});

it.each([false, true])(
  'opens the Tools picker and individual tools (compact=%s)',
  async (compact) => {
    route.pathname = '/projects';
    render(<WorkspaceNavigation compact={compact} />);
    fireEvent.click(screen.getByRole('button', { name: 'tools.title' }));
    const picker = await screen.findByRole('link', { name: 'homeUi.all' });
    expect(picker).toHaveAttribute('href', '/tools');
    const destinations = screen
      .getAllByRole('link')
      .map((link) => link.getAttribute('href'))
      .filter((href) => href?.startsWith('/tools?tool='));
    expect(new Set(destinations).size).toBe(9);
    expect(destinations).toContain('/tools?tool=effects');
  },
);

it.each([true, false])(
  'links Music to its editor and local gallery (compact %s)',
  async (compact) => {
    route.pathname = '/music/gallery';
    render(<WorkspaceNavigation compact={compact} />);
    const group = screen.getByRole('button', { name: 'nav.music' });
    if (compact) fireEvent.click(group);
    expect(await screen.findByRole('link', { name: 'music.make' })).toHaveAttribute(
      'href',
      '/music/create',
    );
    expect(screen.getByRole('link', { name: 'nav.gallery' })).toHaveAttribute(
      'href',
      '/music/gallery',
    );
  },
);
