import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, it, expect, vi } from 'vitest';
import '@/i18n';
import { SettingsPage } from './settings-page';

const route = vi.hoisted(() => ({ pathname: '/settings/appearance', loading: false }));
vi.mock('@tanstack/react-router', async (load) => ({
  ...(await load<typeof import('@tanstack/react-router')>()),
  useRouterState: () => route.pathname,
  useNavigate: () => vi.fn(),
  Link: ({ to, children, preload, className }: any) => (
    <a href={'#' + to} data-preload={String(preload)} className={className}>{children}</a>
  ),
  Navigate: ({ to }: { to: string }) => <p>Redirect {to}</p>,
}));
vi.mock('../account/use-account', () => ({ useAccount: () => ({ loading: route.loading }) }));
vi.mock('./palette-picker', () => ({ PalettePicker: () => null }));
vi.mock('@/hooks/use-appearance', () => ({
  appearanceScales: [100], useAppearance: () => ({ font: 'inter', glass: true, scale: 100 }),
}));
vi.mock('@/hooks/use-theme', () => ({ useTheme: () => ({ mode: 'dark' }) }));

afterEach(() => {
  cleanup();
  route.pathname = '/settings/appearance';
  route.loading = false;
});

it('keeps reset with the theme controls outside the window controls row', () => {
  render(<SettingsPage />);
  const reset = screen.getByRole('button', { name: 'Reset to default' });
  expect(reset.closest('header')).toBeNull();
  expect(reset.closest('[data-slot=settings-row]')).toContainElement(screen.getByText('Theme'));
});

it('allows a narrow settings pane to show the searchable list and return to the page', () => {
  render(<SettingsPage />);
  const header = document.querySelector('header')!;
  const back = within(header).getByRole('button', { name: 'Back' });
  fireEvent.click(back);
  const search = screen.getByRole('searchbox');
  fireEvent.change(search, { target: { value: 'Appearance' } });
  fireEvent.click(screen.getByRole('link', { name: 'Appearance' }));
  expect(back).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(back);
  expect(search).toHaveValue('Appearance');
});

it('waits for accounts to load before redirecting an unsupported deep link', () => {
  route.pathname = '/settings/account';
  route.loading = true;
  const { rerender } = render(<SettingsPage />);
  expect(screen.queryByText(/Redirect/)).toBeNull();
  expect(screen.queryByRole('heading', { name: 'General' })).toBeNull();
  route.loading = false;
  rerender(<SettingsPage />);
  expect(screen.getByText('Redirect /settings/general')).toBeInTheDocument();
});

it('moves from the Settings search field to the first matching destination with ArrowDown', () => {
  render(<SettingsPage />);
  const search = screen.getByRole('searchbox');
  search.focus();
  fireEvent.change(search, { target: { value: 'Appearance' } });
  fireEvent.keyDown(search, { key: 'ArrowDown' });
  expect(screen.getByRole('link', { name: 'Appearance' })).toHaveFocus();
});

it('avoids speculative navigation and animated hover trails while scrolling settings', () => {
  render(<SettingsPage />);
  const nav = screen.getByRole('navigation', { name: 'Settings' });
  const links = within(nav).getAllByRole('link');
  expect(links.length).toBeGreaterThan(5);
  for (const link of links) {
    expect(link).toHaveAttribute('data-preload', 'false');
    expect(link).toHaveClass('transition-none');
    expect(link.querySelector('svg')).not.toHaveClass('transition-colors');
  }
});
