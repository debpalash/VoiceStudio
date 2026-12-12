import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WebAuthGate } from './web-auth-gate';

vi.mock('@/lib/api/client', () => ({
  apiFetch: () => new Promise(() => {}),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('offers the language picker before sign-in and keeps the menu inside the modal', () => {
  vi.stubGlobal('__WEB_DEPLOYMENT__', true);
  render(<WebAuthGate>workspace</WebAuthGate>);
  expect(screen.getByRole('button', { name: /interface.*English/ })).toBeVisible();
  fireEvent(window, new CustomEvent('ov:auth-required', { detail: { mode: 'pin' } }));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.click(dialog.getByRole('button', { name: /interface.*English/ }));
  expect(dialog.getByRole('combobox')).toBeVisible();
  expect(dialog.getByRole('option', { name: 'Deutsch' })).toBeVisible();
  expect(screen.queryByText('workspace')).toBeNull();
});
