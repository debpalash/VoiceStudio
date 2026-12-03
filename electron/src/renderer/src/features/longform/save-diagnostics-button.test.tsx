import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@/i18n';
import { SaveDiagnosticsButton } from './save-diagnostics-button';

const mocks = vi.hoisted(() => ({ apiJson: vi.fn(), revealPath: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mocks.apiJson, describeError: String }));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ files: { revealPath: mocks.revealPath } }),
}));

it('saves the diagnostic bundle and reveals the file', async () => {
  mocks.apiJson.mockResolvedValue({ path: '/tmp/bundle.zip', filename: 'bundle.zip' });
  render(<SaveDiagnosticsButton />);
  fireEvent.click(screen.getByRole('button', { name: 'Save diagnostic bundle' }));
  await waitFor(() => expect(mocks.revealPath).toHaveBeenCalledWith('/tmp/bundle.zip'));
  expect(mocks.apiJson).toHaveBeenCalledWith('/system/diagnostic-bundle?network=false', {
    method: 'POST',
  });
});
