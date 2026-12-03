import { expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@/i18n';
import { SaveDiagnosticsButton } from './save-diagnostics-button';

const mocks = vi.hoisted(() => ({
  apiJson: vi.fn(),
  revealPath: vi.fn(),
  desktop: true,
  remote: false,
}));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => ({ remote: mocks.remote }),
}));
vi.mock('@/lib/api/client', () => ({ apiJson: mocks.apiJson, describeError: String }));
vi.mock('@/components/bridge', () => ({
  getBridge: () => (mocks.desktop ? { files: { revealPath: mocks.revealPath } } : undefined),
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

it.each([
  ['the web', false, false],
  ['a remote backend', true, true],
])('stays hidden on %s, where the saved file is out of reach', (_, desktop, remote) => {
  Object.assign(mocks, { desktop, remote });
  const { container } = render(<SaveDiagnosticsButton />);
  expect(container).toBeEmptyDOMElement();
  Object.assign(mocks, { desktop: true, remote: false });
});
