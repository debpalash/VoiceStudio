import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { DiagnosticsSettings } from './diagnostics-settings';
import { SettingsPageTitleContext } from './settings-layout';

const { api } = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: api, describeError: String }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, to }: { children: ReactNode; to: string }) => <a href={to}>{children}</a>,
}));
vi.mock('@/components/bridge', () => ({ getBridge: () => undefined }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('runs a local check on entry, opens system info and copies the displayed report', async () => {
  const report = (label: string) => ({
    app_version: '1',
    platform: 'Test',
    checks: [{ id: 'test', label, status: 'warn', detail: 'Passed' }],
    summary: { ok: true, passed: 0, warnings: 1, failures: 0 },
  });
  api.mockImplementation(async (path: string) =>
    path === '/system/info'
      ? { device: 'cpu', gpu_name: 'AMD Radeon RX 6600 XT' }
      : report(path.endsWith('false') ? 'Local result' : 'Manual result'),
  );
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { platform: 'Linux', clipboard: { writeText } });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SettingsPageTitleContext.Provider value="Diagnostics">
        <DiagnosticsSettings />
      </SettingsPageTitleContext.Provider>
    </QueryClientProvider>,
  );
  await screen.findByRole('heading', { name: 'Local result' });
  expect(api.mock.calls.some(([path]) => path.endsWith('network=true'))).toBe(false);
  expect(screen.getByText('about.self_check_warn · 1')).toBeVisible();
  const system = screen.getByText('preferences.audio_tools_origin_system').closest('details')!;
  expect(system.open).toBe(true);
  expect(await screen.findByText('about.compute_device')).toBeVisible();
  expect(screen.getByText('about.gpu_active')).toBeVisible();
  fireEvent.click(system.querySelector('summary')!);
  const copy = screen.getByRole('button', { name: 'about.copy_diagnostics' });
  expect(copy).toHaveAttribute('data-variant', 'default');
  fireEvent.click(copy);
  await waitFor(() =>
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('Local result')),
  );
  await waitFor(() => expect(copy).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'about.self_check' }));
  await screen.findByRole('heading', { name: 'Manual result' });
  expect(system.open).toBe(false);
  fireEvent.click(copy);
  await waitFor(() =>
    expect(writeText).toHaveBeenLastCalledWith(expect.stringContaining('Manual result')),
  );
});

it('shows an actionable system-info error and resolves absent fields after a retry', async () => {
  let available = false;
  api.mockImplementation(async (path: string) => {
    if (path === '/system/info') {
      if (!available) throw new Error('System service unavailable');
      return { python: '3.12' };
    }
    return { checks: [], summary: { ok: true, passed: 0, warnings: 0, failures: 0 } };
  });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DiagnosticsSettings />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('System service unavailable');
  expect(screen.queryByText('common.loading')).toBeNull();
  available = true;
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  expect(await screen.findByText('3.12')).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryAllByText('common.loading')).toHaveLength(0);
});
