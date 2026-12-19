import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const navigate = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, opts?: { name?: string }) => (opts?.name ? `${key}:${opts.name}` : key),
  }),
}));
const present = vi.hoisted(() => ({ missing: new Set<string>() }));
vi.mock('@/features/integrations/directory', () => {
  const entry = (slug: string) => ({
    slug,
    name: slug.toUpperCase(),
    logoUrl: `/${slug}.svg`,
    url: '',
  });
  return {
    directoryEntry: (slug: string) => (present.missing.has(slug) ? undefined : entry(slug)),
    directoryEntries: () => [entry('claude')],
  };
});

import { CONNECT_MENU_ITEMS } from '@/features/integrations/connectors/priority';
import { CONNECT_MENU_STORAGE_KEY, ConnectMenu } from './connect-menu';

beforeEach(() => {
  localStorage.clear();
  present.missing.clear();
});
afterEach(() => {
  cleanup();
  navigate.mockReset();
});

const open = () =>
  fireEvent.click(screen.getByRole('button', { name: 'connectMenu.choose' }));

it('defaults to Claude, is not draggable, and opens its page', () => {
  const { container } = render(<ConnectMenu />);
  expect(container.firstElementChild?.className).toContain('app-no-drag');
  const main = screen.getByRole('button', { name: 'connectMenu.connect:CLAUDE' });
  fireEvent.click(main);
  expect(navigate).toHaveBeenCalledWith({ to: '/integrations/$slug', params: { slug: 'claude' } });
});

it('lists the top ten plus More integrations, skipping slugs not in the directory', async () => {
  present.missing.add('cursor');
  render(<ConnectMenu />);
  open();
  const items = await screen.findAllByRole('menuitem');
  const labels = items.map((item) => item.textContent);
  expect(labels).toHaveLength(CONNECT_MENU_ITEMS.length - 1 + 1);
  expect(labels).not.toContain('CURSOR');
  expect(labels[0]).toBe('CLAUDE');
  expect(labels.at(-1)).toBe('connectMenu.more');
});

it('remembers a pick, navigates to it, and uses it as the new default', async () => {
  const { unmount } = render(<ConnectMenu />);
  open();
  fireEvent.click(await screen.findByRole('menuitem', { name: 'CHATGPT' }));
  expect(navigate).toHaveBeenCalledWith({ to: '/integrations/$slug', params: { slug: 'chatgpt' } });
  expect(localStorage.getItem(CONNECT_MENU_STORAGE_KEY)).toBe('chatgpt');
  expect(screen.getByRole('button', { name: 'connectMenu.connect:CHATGPT' })).toBeTruthy();
  unmount();
  render(<ConnectMenu />);
  expect(screen.getByRole('button', { name: 'connectMenu.connect:CHATGPT' })).toBeTruthy();
});

it('falls back to Claude when the remembered pick is no longer listed', () => {
  localStorage.setItem(CONNECT_MENU_STORAGE_KEY, 'gone');
  present.missing.add('gone');
  render(<ConnectMenu />);
  expect(screen.getByRole('button', { name: 'connectMenu.connect:CLAUDE' })).toBeTruthy();
});

it('More integrations opens the directory', async () => {
  render(<ConnectMenu />);
  open();
  fireEvent.click(await screen.findByRole('menuitem', { name: 'connectMenu.more' }));
  expect(navigate).toHaveBeenCalledWith({ to: '/integrations' });
});

it('only hides inline Connect on narrow screens', () => {
  const { container, rerender } = render(<ConnectMenu />);
  expect(container.firstElementChild).toHaveClass('max-md:hidden');
  rerender(<ConnectMenu overflow />);
  expect(container.firstElementChild).not.toHaveClass('max-md:hidden');
});
