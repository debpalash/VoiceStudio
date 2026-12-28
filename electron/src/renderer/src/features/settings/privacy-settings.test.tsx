import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  api: vi.fn(),
  diagnostics: { status: null, loading: false, saving: false, error: false },
}));

// The real store outlives a test, so its state is set here instead.
vi.mock('@/hooks/use-diagnostics', () => ({ useDiagnostics: () => mock.diagnostics }));

vi.mock('@/lib/api/client', async (load) => {
  const actual = await load<typeof import('@/lib/api/client')>();
  return { ...actual, apiJson: mock.api };
});
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, className }: { children: ReactNode; className?: string }) => (
    <a className={className}>{children}</a>
  ),
}));

import { NetworkSettings } from './network-settings';
import { PrivacySettings } from './privacy-settings';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  mock.diagnostics.error = false;
});

function renderWith(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

it('labels the translator status and its link plainly', async () => {
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(
      path === '/system/info'
        ? { translate_provider: 'argos' }
        : path === '/api/settings/history-retention'
          ? { cap: 50, default: 50 }
          : {},
    ),
  );
  renderWith(<PrivacySettings showAnalytics={false} />);
  expect(await screen.findByText('privacy.translator_offline')).toBeInTheDocument();
  expect(screen.getByText('privacy.change_translator')).toBeInTheDocument();
});

it('enables Save for takes-to-keep only after the value changes', async () => {
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(path === '/api/settings/history-retention' ? { cap: 50, default: 50 } : {}),
  );
  renderWith(<PrivacySettings showAnalytics={false} />);
  const input = await screen.findByRole('spinbutton', { name: 'settings.history_retention_cap' });
  await waitFor(() => expect(input).toHaveValue(50));
  const save = screen.getByRole('button', { name: 'common.save' });
  expect(save).toBeDisabled();
  fireEvent.change(input, { target: { value: '80' } });
  expect(save).toBeEnabled();
  fireEvent.change(input, { target: { value: '50' } });
  expect(save).toBeDisabled();
});

it('explains retention once: the hint in the row, the full text only when lowering the cap', async () => {
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(path === '/api/settings/history-retention' ? { cap: 50, default: 50 } : {}),
  );
  renderWith(<PrivacySettings showAnalytics={false} />);
  const input = await screen.findByRole('spinbutton', { name: 'settings.history_retention_cap' });
  await waitFor(() => expect(input).toHaveValue(50));
  expect(screen.getByText('settings.history_retention_cap_hint')).toBeVisible();
  expect(screen.queryByText('settings.history_retention_help')).not.toBeInTheDocument();
  fireEvent.change(input, { target: { value: '10' } });
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  expect(await screen.findByText('settings.history_retention_help')).toBeInTheDocument();
});

it('enables the proxy Save only after the proxy changes', async () => {
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(path === '/system/info' ? { proxy_url: 'http://proxy:8080' } : {}),
  );
  renderWith(<NetworkSettings />);
  const input = await screen.findByRole('textbox', { name: 'settings.proxy' });
  await waitFor(() => expect(input).toHaveValue('http://proxy:8080'));
  const save = screen.getByRole('button', { name: 'common.save' });
  expect(save).toBeDisabled();
  fireEvent.change(input, { target: { value: 'http://other:8080' } });
  expect(save).toBeEnabled();
});

it('renders only privacy copy that exists in the English catalog', async () => {
  const { default: en } = await import('@/i18n/locales/en.json');
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(
      path === '/watermark/status'
        ? { audioseal_available: true, invisible_enabled: true }
        : path === '/api/settings/analytics'
          ? { available: true, opted_in: false }
          : path === '/api/settings/history-retention'
            ? { cap: 50, default: 50 }
            : {},
    ),
  );
  renderWith(<PrivacySettings showAnalytics />);
  expect(await screen.findByText('privacy.watermark_subtitle')).toBeInTheDocument();
  expect(await screen.findByText('privacy.analytics_subtitle')).toBeInTheDocument();
  const privacy = (en as { privacy: Record<string, string> }).privacy;
  for (const key of [
    'watermark_title',
    'watermark_subtitle',
    'analytics_title',
    'analytics_subtitle',
  ])
    expect(privacy[key], key).toBeTruthy();
});

const names = ['privacy.watermark_title', 'privacy.analytics_title', 'diagnostics.title'];

it('asserts no value while the settings are still loading', () => {
  mock.api.mockImplementation(() => new Promise(() => {}));
  renderWith(<PrivacySettings showAnalytics />);
  for (const name of names) expect(screen.queryByRole('switch', { name })).not.toBeInTheDocument();
  expect(screen.queryByText('privacy.translator_unknown')).not.toBeInTheDocument();
  expect(screen.getByText('common.loading')).toBeInTheDocument();
  expect(screen.getAllByRole('status', { name: 'common.loading' })).toHaveLength(names.length);
});

it('reports a failed load instead of showing a value', async () => {
  mock.api.mockImplementation(() => Promise.reject(new Error('down')));
  mock.diagnostics.error = true;
  renderWith(<PrivacySettings showAnalytics />);
  // Translator, watermark, analytics, diagnostics and history retention.
  await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(5));
  for (const name of names) expect(screen.queryByRole('switch', { name })).not.toBeInTheDocument();
  expect(screen.queryByText('privacy.translator_unknown')).not.toBeInTheDocument();
  expect(screen.queryByRole('status', { name: 'common.loading' })).not.toBeInTheDocument();
});
