import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

const route = vi.hoisted(() => ({ pathname: '/gallery' }));
vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: any) => select({ location: route }),
  Link: ({
    to,
    activeProps: _activeProps,
    activeOptions: _activeOptions,
    children,
    ...props
  }: any) => (
    <a href={to} {...props}>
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
  expect(screen.getByRole('link', { name: 'workflows.title' })).toHaveAttribute(
    'href',
    '/workflows',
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

it('links to API activity from expanded navigation and the compact rail', async () => {
  const { rerender } = render(<WorkspaceNavigation />);
  expect(screen.getByRole('link', { name: 'nav.api_activity' })).toHaveAttribute(
    'href',
    '/api-activity',
  );
  rerender(<WorkspaceNavigation compact />);
  fireEvent.click(screen.getByRole('button', { name: 'nav.more_workspaces' }));
  expect(await screen.findByRole('link', { name: 'nav.api_activity' })).toHaveAttribute(
    'href',
    '/api-activity',
  );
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

it('lets a compact rail keep a workspace pinned and marks More when the current workspace is unpinned', async () => {
  route.pathname = '/integrations';
  render(<WorkspaceNavigation compact />);
  const more = screen.getByRole('button', { name: 'nav.more_workspaces' });
  expect(more).toHaveAttribute('data-active', 'true');
  fireEvent.click(more);
  const integration = await screen.findByRole('link', { name: 'integrationCatalog.title' });
  const pin = within(integration.parentElement!).getByRole('button', { name: 'nav.pin_workspace' });
  fireEvent.click(pin);
  expect(pin).toHaveAttribute('aria-pressed', 'true');
  expect(more).toHaveAttribute('data-active', 'false');
  expect(document.querySelector('nav a[href="/integrations"]')).not.toBeNull();
  fireEvent.click(pin);
  expect(document.querySelector('nav a[href="/integrations"]')).toBeNull();
  expect(more).toHaveAttribute('data-active', 'true');
});
