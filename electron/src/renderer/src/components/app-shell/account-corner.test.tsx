import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import i18n, * as locales from '@/i18n';

const mock = vi.hoisted(() => ({ mac: false }));
vi.mock('@/components/bridge', () => ({ isMac: () => mock.mac }));
vi.mock('./account-menu', () => ({ AccountMenu: () => <button type="button">account</button> }));
vi.mock('./update-pill', () => ({ UpdatePill: () => <button type="button">update</button> }));
vi.mock('./system-notifications', () => ({
  SystemNotifications: ({ enabled, titlebar }: { enabled: boolean; titlebar?: boolean }) => (
    <button type="button" data-enabled={String(enabled)} data-titlebar={String(Boolean(titlebar))}>
      bell
    </button>
  ),
}));

import { AccountCorner } from './account-corner';

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  await i18n.changeLanguage('en');
  localStorage.removeItem('voicestudio.locale');
  mock.mac = false;
  document.documentElement.style.removeProperty('--corner-space');
});

it('keeps the globe between update and account with the bell at the edge', () => {
  render(<AccountCorner backendStage="ready" />);
  const [update, language, account, bell] = screen.getAllByRole('button');
  expect(update).toHaveTextContent('update');
  expect(language).toHaveAccessibleName(/interface.*English/);
  expect(language.querySelector('.lucide-globe')).toBeInTheDocument();
  expect(account).toHaveTextContent('account');
  expect(bell).toHaveTextContent('bell');
  expect(bell).toHaveAttribute('data-enabled', 'true');
  expect(bell).toHaveAttribute('data-titlebar', 'true');
});

it.each(['setup_required', 'installing'] as const)(
  'omits the bell during %s and restores it when ready',
  (stage) => {
    const { rerender } = render(<AccountCorner backendStage={stage} />);
    expect(screen.getByRole('button', { name: /interface.*English/ })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'bell' })).toBeNull();
    expect(Boolean(screen.queryByRole('button', { name: 'update' }))).toBe(stage === 'installing');
    rerender(<AccountCorner backendStage="ready" />);
    expect(screen.getByRole('button', { name: 'bell' })).toHaveAttribute('data-enabled', 'true');
  },
);

it('searches by native name, English name or code, then switches without leaving the page', async () => {
  const { container } = render(<AccountCorner backendStage="ready" />);
  const trigger = screen.getByRole('button', { name: /interface.*English/ });
  fireEvent.keyDown(trigger, { key: 'ArrowDown' });
  const input = screen.getByRole('combobox');
  const list = screen.getByRole('listbox');
  expect(container).not.toContainElement(list);
  expect(within(list).getAllByRole('option')).toHaveLength(locales.SUPPORTED_LOCALES.length);
  for (const query of ['de', 'Deutsch', 'German']) {
    fireEvent.change(input, { target: { value: query } });
    expect(within(list).getByRole('option', { name: 'Deutsch' })).toBeVisible();
  }
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(localStorage.getItem('voicestudio.locale')).toBe('de'));
  expect(trigger).toHaveAccessibleName(/Deutsch/);
  expect(trigger).toHaveFocus();
  expect(screen.queryByRole('listbox')).toBeNull();
});

it('shows a failed language change without moving the globe and clears it on retry', async () => {
  vi.spyOn(locales, 'setAppLanguage').mockResolvedValueOnce(false);
  render(<AccountCorner backendStage="setup_required" />);
  const trigger = screen.getByRole('button', { name: /interface.*English/ });
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole('option', { name: 'Deutsch' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(i18n.t('settings.save_failed'));
  expect(trigger).toHaveAccessibleName(/English/);
  fireEvent.click(trigger);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('sits left of the Windows/Linux window buttons, and at the corner on macOS', () => {
  const { unmount } = render(<AccountCorner backendStage="starting" />);
  const corner = () => document.querySelector('[data-slot="account-corner"]')!;
  expect(corner().className).toMatch(/fixed/);
  expect(corner().className).toMatch(/app-no-drag/);
  expect(corner().className).toMatch(/right-\[148px\]/);
  unmount();
  mock.mac = true;
  render(<AccountCorner backendStage="starting" />);
  expect(corner().className).toMatch(/right-3\.5/);
});

it('reserves title-bar space while it shows and frees it when it goes', () => {
  const { unmount } = render(<AccountCorner backendStage="ready" />);
  expect(document.documentElement.style.getPropertyValue('--corner-space')).toMatch(/px$/);
  unmount();
  expect(document.documentElement.style.getPropertyValue('--corner-space')).toBe('');
});
