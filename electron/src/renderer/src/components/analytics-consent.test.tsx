import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
const mock = vi.hoisted(() => ({
  api: vi.fn(),
  status: { stage: 'setup_required' } as Record<string, unknown>,
}));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api }));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => mock.status,
  getBackendStatusSnapshot: () => mock.status,
}));
vi.mock('@shared/utils/analytics', () => ({
  analyticsAvailable: () => true,
  capture: vi.fn(),
  capturePageview: vi.fn(),
  disableAnalytics: vi.fn(),
  enableAnalytics: vi.fn(async () => {}),
  setAnalyticsSender: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
import {
  AnalyticsConsent,
  AnalyticsConsentBanner,
  AnalyticsRuntime,
  confirmSetupAnalytics,
  SetupAnalyticsConsent,
} from './analytics-consent';
import { capture, enableAnalytics } from '@shared/utils/analytics';
import { readSetupAnalytics, rememberSetupAnalytics } from '@/lib/setup-analytics';
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
  mock.status = { stage: 'setup_required' };
});
function mount() {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <AnalyticsConsent />
    </QueryClientProvider>,
  );
  return client;
}
it.each([true, false])(
  'persists only an explicit %s choice and marks it prompted',
  async (enabled) => {
    mock.api.mockResolvedValue({ available: true, prompted: false, opted_in: false });
    const client = mount();
    const yes = await screen.findByRole('button', { name: 'consent.yes' });
    const no = screen.getByRole('button', { name: 'consent.no' });
    expect(yes.className).toBe(no.className);
    expect(mock.api).toHaveBeenCalledTimes(1);
    fireEvent.click(enabled ? yes : no);
    await waitFor(() =>
      expect(client.getQueryData(['privacy', 'analytics'])).toMatchObject({
        prompted: true,
        opted_in: enabled,
      }),
    );
    expect(mock.api).toHaveBeenLastCalledWith('/api/settings/analytics', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    });
    expect(screen.queryByRole('button', { name: 'consent.yes' })).not.toBeInTheDocument();
  },
);
it('leaves consent unprompted and retryable after a failed write', async () => {
  mock.api
    .mockResolvedValueOnce({ available: true, prompted: false, opted_in: false })
    .mockRejectedValue(new Error('offline'));
  const client = mount();
  fireEvent.click(await screen.findByRole('button', { name: 'consent.no' }));
  await screen.findByRole('alert');
  expect(client.getQueryData(['privacy', 'analytics'])).toMatchObject({
    prompted: false,
    opted_in: false,
  });
  expect(screen.getByRole('button', { name: 'consent.yes' })).toBeEnabled();
});
it('does not ask again after an earlier choice', async () => {
  mock.api.mockResolvedValue({ available: true, prompted: true, opted_in: false });
  mount();
  await waitFor(() => expect(mock.api).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('button', { name: 'consent.yes' })).not.toBeInTheDocument();
});

function runtime() {
  const client = new QueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <AnalyticsRuntime />
    </QueryClientProvider>,
  );
  return { client, view };
}
const failedSetup = {
  stage: 'setup_required',
  failure: {
    code: 'EXEC_REFUSED',
    stage: 'setup_required',
    program: 'python.exe',
    antivirus: ['Secret AV'],
    blockedFiles: ['private.dll'],
  },
};

it('keeps setup analytics off until enabled and lets the user withdraw before installing', () => {
  const { unmount } = render(<SetupAnalyticsConsent />);
  const toggle = screen.getByRole('switch');
  expect(toggle).not.toBeChecked();
  expect(readSetupAnalytics()).toBeNull();
  expect(enableAnalytics).not.toHaveBeenCalled();
  fireEvent.click(toggle);
  expect(toggle).toBeChecked();
  expect(readSetupAnalytics()).toEqual({ enabled: true, settled: false });
  unmount();
  render(<SetupAnalyticsConsent />);
  const saved = screen.getByRole('switch');
  expect(saved).toBeChecked();
  fireEvent.click(saved);
  expect(saved).not.toBeChecked();
  expect(readSetupAnalytics()).toEqual({ enabled: false, settled: false });
});

it('shows unanswered welcome analytics as off, with an equal yes and no', () => {
  const view = render(<SetupAnalyticsConsent askUnanswered />);
  expect(screen.getByRole('switch')).not.toBeChecked();
  expect(readSetupAnalytics()).toBeNull();
  expect(enableAnalytics).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'consent.no' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'consent.yes' }));
  expect(readSetupAnalytics()).toEqual({ enabled: true, settled: false });
  expect(screen.getByRole('switch')).toBeChecked();
  expect(enableAnalytics).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('switch'));
  view.unmount();
  render(<SetupAnalyticsConsent askUnanswered />);
  expect(screen.getByRole('switch')).not.toBeChecked();
});

it('confirms an untouched switch as off on install and preserves previously saved choices', () => {
  confirmSetupAnalytics(true);
  expect(readSetupAnalytics()).toBeNull();
  confirmSetupAnalytics();
  expect(readSetupAnalytics()).toEqual({ enabled: false, settled: false });
  rememberSetupAnalytics({ enabled: true, settled: true });
  confirmSetupAnalytics();
  expect(readSetupAnalytics()).toEqual({ enabled: true, settled: true });
  expect(enableAnalytics).not.toHaveBeenCalled();
});

it('does not ask when analytics is switched off for this machine', () => {
  render(<SetupAnalyticsConsent analyticsDisabled />);
  expect(screen.queryByTestId('setup-analytics-consent')).not.toBeInTheDocument();
});

it('sends a failed setup with only the code and stage after a yes', async () => {
  rememberSetupAnalytics({ enabled: true, settled: false });
  mock.status = failedSetup;
  runtime();
  await waitFor(() => expect(capture).toHaveBeenCalledTimes(1));
  const [event, props] = vi.mocked(capture).mock.calls[0]!;
  expect(event).toBe('setup_failed');
  expect(props).toMatchObject({ stage: 'setup_required', error_class: 'EXEC_REFUSED' });
  expect(JSON.stringify(props)).not.toMatch(/python\.exe|Secret AV|private\.dll/);
});

it.each([
  ['unanswered', undefined, undefined],
  ['declined', { enabled: false, settled: false }, undefined],
  ['kill-switched', { enabled: true, settled: false }, true],
  ['settled by the backend', { enabled: true, settled: true }, undefined],
])('sends nothing when consent is %s', async (_name, choice, analyticsDisabled) => {
  if (choice) rememberSetupAnalytics(choice);
  mock.status = { ...failedSetup, analyticsDisabled };
  runtime();
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(enableAnalytics).not.toHaveBeenCalled();
  expect(capture).not.toHaveBeenCalled();
});

it('hands an early answer to the backend once', async () => {
  rememberSetupAnalytics({ enabled: false, settled: false });
  mock.status = { stage: 'ready' };
  mock.api.mockResolvedValue({ available: true, prompted: false, opted_in: false });
  runtime();
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/api/settings/analytics', {
      method: 'PUT',
      body: JSON.stringify({ enabled: false }),
    }),
  );
  expect(readSetupAnalytics()).toEqual({ enabled: false, settled: true });
});

it('lets a choice the backend already holds win over the early answer', async () => {
  rememberSetupAnalytics({ enabled: true, settled: false });
  mock.status = { stage: 'ready' };
  mock.api.mockResolvedValue({ available: true, prompted: true, opted_in: false });
  runtime();
  await waitFor(() => expect(readSetupAnalytics()).toEqual({ enabled: false, settled: true }));
  expect(mock.api).toHaveBeenCalledTimes(1);
});

it('honors the kill switch for a user who opted in earlier', async () => {
  mock.status = { stage: 'ready', analyticsDisabled: true };
  mock.api.mockResolvedValue({ available: true, prompted: true, opted_in: true });
  const { client } = runtime();
  await waitFor(() => expect(client.getQueryData(['privacy', 'analytics'])).toBeTruthy());
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(enableAnalytics).not.toHaveBeenCalled();
  expect(capture).not.toHaveBeenCalled();
});

it('answers the wizard before saving, so it cannot race the early answer', async () => {
  rememberSetupAnalytics({ enabled: true, settled: false });
  mock.status = { stage: 'ready' };
  let finishSave = () => {};
  mock.api.mockImplementation((_path: string, init?: { method?: string }) =>
    init?.method === 'PUT'
      ? new Promise((resolve) => {
          finishSave = () => resolve({});
        })
      : Promise.resolve({ available: true, prompted: false, opted_in: false }),
  );
  const { client } = runtime();
  await waitFor(() =>
    expect(client.getQueryData(['privacy', 'analytics'])).toMatchObject({ prompted: true }),
  );
  finishSave();
});

it('asks again and stays off when saving the early answer fails', async () => {
  rememberSetupAnalytics({ enabled: true, settled: false });
  mock.status = { stage: 'ready' };
  let failSave = () => {};
  mock.api.mockImplementation((_path: string, init?: { method?: string }) =>
    init?.method === 'PUT'
      ? new Promise((_resolve, reject) => {
          failSave = () => reject(new Error('offline'));
        })
      : Promise.resolve({ available: true, prompted: false, opted_in: false }),
  );
  const { client } = runtime();
  await waitFor(() => expect(readSetupAnalytics()).toEqual({ enabled: true, settled: true }));
  failSave();
  await waitFor(() => expect(readSetupAnalytics()).toEqual({ enabled: true, settled: false }));
  await waitFor(() =>
    expect(client.getQueryData(['privacy', 'analytics'])).toMatchObject({
      opted_in: false,
      prompted: false,
    }),
  );
  expect(vi.mocked(mock.api).mock.calls.filter(([, init]) => init?.method === 'PUT')).toHaveLength(
    1,
  );
});

it('holds first-run events while setup runs and sends them once the backend answers', async () => {
  const { sendAnalytics: sender } = await import('./analytics-consent');
  const { apiJson } = await import('@/lib/api/client');
  vi.mocked(apiJson).mockClear();
  const before = mock.status;
  mock.status = { ...before, stage: 'installing' } as typeof before;
  await sender({ event: 'setup_started', props: {} });
  expect(apiJson).not.toHaveBeenCalled();
  mock.status = { ...before, stage: 'ready' } as typeof before;
  await sender({ event: 'setup_completed', props: {} });
  const sent = vi.mocked(apiJson).mock.calls.map((call) => JSON.parse(String(call[1]?.body)).event);
  expect(sent).toEqual(['setup_started', 'setup_completed']);
  mock.status = before;
});

it('keeps the workspace prompt compact until opened, and expanding it sends no choice', async () => {
  mock.status = { stage: 'ready' };
  mock.api.mockImplementation(async (path) =>
    path === '/setup/status'
      ? { models_ready: true }
      : { available: true, prompted: false, opted_in: false },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <AnalyticsConsentBanner />
    </QueryClientProvider>,
  );
  const banner = await screen.findByRole('complementary', { name: 'consent.title' });
  const details = banner.querySelector('details')!;
  expect(details).toBeInTheDocument();
  expect(details.open).toBe(false);
  fireEvent.click(banner.querySelector('summary')!);
  expect(details.open).toBe(true);
  expect(mock.api.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'consent.no' }));
  await waitFor(() => expect(banner).not.toBeInTheDocument());
  expect(mock.api).toHaveBeenCalledWith('/api/settings/analytics', {
    method: 'PUT',
    body: JSON.stringify({ enabled: false }),
  });
});
