import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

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

afterEach(() => {
  cleanup();
  mock.mac = false;
  document.documentElement.style.removeProperty('--corner-space');
});

it('puts the update pill left of the account control and the bell to its right', () => {
  render(<AccountCorner backendStage="ready" />);
  const [update, account, bell] = screen.getAllByRole('button');
  expect(update).toHaveTextContent('update');
  expect(account).toHaveTextContent('account');
  expect(bell).toHaveTextContent('bell');
  expect(bell).toHaveAttribute('data-enabled', 'true');
  expect(bell).toHaveAttribute('data-titlebar', 'true');
});

it.each(['setup_required', 'installing'] as const)(
  'omits the bell during %s and restores it when ready',
  (stage) => {
    const { rerender } = render(<AccountCorner backendStage={stage} />);
    expect(screen.queryByRole('button', { name: 'bell' })).toBeNull();
    expect(Boolean(screen.queryByRole('button', { name: 'update' }))).toBe(stage === 'installing');
    rerender(<AccountCorner backendStage="ready" />);
    expect(screen.getByRole('button', { name: 'bell' })).toHaveAttribute('data-enabled', 'true');
  },
);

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
