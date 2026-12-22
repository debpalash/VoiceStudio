import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';
import { SettingsPageTitleContext } from '../settings-layout';

const mock = vi.hoisted(() => ({
  api: vi.fn(),
  t: vi.fn((key: string, options?: { device?: string }) =>
    key === 'modelMaintenance.installForDevice' ? 'Install for ' + options?.device : key,
  ),
}));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api, describeError: String }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } }));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => ({ stage: 'ready' }) }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: ReactNode }) => <a href={to}>{children}</a>,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mock.t }) }));
import { EngineFamilyList } from './engine-family-list';

function renderEngine(installDevice: string, routing = 'accelerated', effective = 'rocm') {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') return Promise.resolve({ models: [] });
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    if (path === '/engines/sidecar/voxcpm2/install/status')
      return Promise.resolve({ installed: false, job: null });
    if (path === '/engines')
      return Promise.resolve({
        tts: {
          active: null,
          backends: [
            {
              id: 'voxcpm2',
              display_name: 'VoxCPM2',
              available: false,
              one_click_install: true,
              effective_device: effective,
              routing_status: routing,
              install_device: installDevice,
            },
          ],
        },
      });
    return Promise.resolve({});
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SettingsPageTitleContext.Provider value="TTS">
        <EngineFamilyList family="tts" />
      </SettingsPageTitleContext.Provider>
    </QueryClientProvider>,
  );
}

it('labels a Windows CPU sidecar install as CPU when the engine device is ROCm', async () => {
  renderEngine('cpu');
  const button = await screen.findByRole('button', { name: 'Install for CPU' });
  expect(button).toHaveAttribute('data-install-device', 'cpu');
  expect(screen.queryByRole('button', { name: 'Install for AMD ROCm' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'VoxCPM2' }));
  expect(screen.getByText('AMD ROCm')).toBeTruthy();
});

it('keeps the AMD ROCm install label when the sidecar install pins ROCm', async () => {
  renderEngine('rocm');
  const button = await screen.findByRole('button', { name: 'Install for AMD ROCm' });
  expect(button).toHaveAttribute('data-install-device', 'rocm');
});

it('names the install device before the engine runtime can be probed', async () => {
  renderEngine('rocm', 'unknown', 'unknown');
  const button = await screen.findByRole('button', { name: 'Install for AMD ROCm' });
  expect(button).toHaveAttribute('data-install-device', 'rocm');
});
