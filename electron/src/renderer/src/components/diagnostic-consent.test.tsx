import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  state: {
    enabled: false,
    opted_in: false,
    available: true,
    prompted: false,
    grant_epoch: null as string | null,
  },
  capture: vi.fn(async () => {}),
  save: vi.fn(),
  read: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => ({ stage: 'setup_required' }),
  isBackendReachable: () => false,
}));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({
    diagnostics: {
      getStatus: () => mock.read(),
      setConsent: (...args: unknown[]) => mock.save(...args),
      capture: mock.capture,
    },
  }),
}));
let DiagnosticConsent: typeof import('./diagnostic-consent').DiagnosticConsent;
let DiagnosticPrivacySetting: typeof import('./diagnostic-consent').DiagnosticPrivacySetting;
let captureDiagnosticException: typeof import('@/lib/diagnostic-reports').captureDiagnosticException;
let setDiagnosticConsent: typeof import('@/lib/diagnostic-reports').setDiagnosticConsent;

beforeEach(async () => {
  vi.resetModules();
  vi.clearAllMocks();
  mock.state = {
    enabled: false,
    opted_in: false,
    available: true,
    prompted: false,
    grant_epoch: null,
  };
  mock.read.mockImplementation(async () => mock.state);
  mock.save.mockImplementation(async (enabled: boolean) => {
    mock.state = {
      ...mock.state,
      enabled,
      opted_in: enabled,
      prompted: true,
      grant_epoch: enabled ? 'a'.repeat(32) : null,
    };
    return mock.state;
  });
  ({ DiagnosticConsent, DiagnosticPrivacySetting } = await import('./diagnostic-consent'));
  ({ captureDiagnosticException, setDiagnosticConsent } = await import('@/lib/diagnostic-reports'));
});
afterEach(cleanup);

it('shows a failed initial status read and retries without choosing consent', async () => {
  mock.read.mockRejectedValueOnce(new Error('private startup detail'));
  render(<DiagnosticConsent />);
  expect(await screen.findByRole('alert')).toHaveTextContent('diagnostics.save_failed');
  expect(screen.queryByText('private startup detail')).not.toBeInTheDocument();
  expect(screen.queryByRole('switch', { name: 'diagnostics.title' })).not.toBeInTheDocument();
  captureDiagnosticException(new Error('private text'), 'renderer_crash', 'render');
  expect(mock.capture).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  expect(await screen.findByRole('switch', { name: 'diagnostics.title' })).toBeEnabled();
  expect(screen.getByRole('switch', { name: 'diagnostics.title' })).not.toBeChecked();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(mock.read).toHaveBeenCalledTimes(2);
  expect(mock.save).not.toHaveBeenCalled();
});

it('defaults off and remembers a changed choice independently of analytics', async () => {
  localStorage.setItem('voicestudio.setup.analytics-consent.v1', JSON.stringify({ enabled: true }));
  const first = render(<DiagnosticConsent />);
  const toggle = await screen.findByRole('switch', { name: 'diagnostics.title' });
  expect(toggle).not.toBeChecked();
  captureDiagnosticException(new Error('private text'), 'renderer_crash', 'render');
  expect(mock.capture).not.toHaveBeenCalled();
  expect(mock.save).not.toHaveBeenCalled();
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).toBeChecked());
  fireEvent.click(toggle);
  await waitFor(() => expect(mock.save).toHaveBeenCalledWith(false));
  first.unmount();
  render(<DiagnosticConsent />);
  expect(await screen.findByRole('switch', { name: 'diagnostics.title' })).not.toBeChecked();
  localStorage.clear();
});

it('shows an unanswered welcome choice as off and requires a separate grant', async () => {
  const view = render(<DiagnosticConsent askUnanswered />);
  const toggle = await screen.findByRole('switch');
  expect(toggle).not.toBeChecked();
  expect(mock.save).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'diagnostics.keep_off' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'diagnostics.allow' }));
  await waitFor(() => expect(mock.save).toHaveBeenCalledWith(true));
  await waitFor(() =>
    expect(screen.queryByRole('button', { name: 'diagnostics.allow' })).toBeNull(),
  );
  fireEvent.click(toggle);
  await waitFor(() => expect(mock.save).toHaveBeenCalledWith(false));
  view.unmount();
  render(<DiagnosticConsent askUnanswered />);
  expect(await screen.findByRole('switch')).not.toBeChecked();
});

it('a failed Yes keeps collection off and the choice retryable', async () => {
  mock.save.mockRejectedValue(new Error('private failure detail'));
  render(<DiagnosticConsent />);
  fireEvent.click(await screen.findByRole('switch', { name: 'diagnostics.title' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('diagnostics.save_failed');
  expect(screen.getByRole('switch', { name: 'diagnostics.title' })).not.toBeChecked();
  captureDiagnosticException(new Error('private text'), 'renderer_crash', 'render');
  expect(mock.capture).not.toHaveBeenCalled();
  expect(screen.queryByText('private failure detail')).not.toBeInTheDocument();
});

it('Privacy withdraws collection immediately before its save completes', async () => {
  mock.state = {
    enabled: true,
    opted_in: true,
    available: true,
    prompted: true,
    grant_epoch: 'a'.repeat(32),
  };
  await setDiagnosticConsent(true);
  captureDiagnosticException(new TypeError('fixture'), 'renderer_crash', 'render');
  await waitFor(() => expect(mock.capture).toHaveBeenCalledOnce());
  mock.capture.mockClear();
  let finish!: (value: typeof mock.state) => void;
  mock.save.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  render(<DiagnosticPrivacySetting />);
  const toggle = screen.getByRole('switch', { name: 'diagnostics.title' });
  await waitFor(() => expect(toggle).toBeChecked());
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).not.toBeChecked());
  captureDiagnosticException(new Error('private text'), 'renderer_crash', 'render');
  expect(mock.capture).not.toHaveBeenCalled();
  finish({ enabled: false, opted_in: false, available: true, prompted: true, grant_epoch: null });
  await waitFor(() => expect(toggle).toBeEnabled());
});

it('keeps an off control available after Yes while the backend is unavailable', async () => {
  await setDiagnosticConsent(true);
  render(<DiagnosticConsent />);
  const toggle = await screen.findByRole('switch', { name: 'diagnostics.title' });
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(screen.queryByRole('button', { name: 'diagnostics.allow' })).not.toBeInTheDocument();
});

it('Retry persists a failed withdrawal instead of merely reading old consent', async () => {
  await setDiagnosticConsent(true);
  captureDiagnosticException(new TypeError('fixture'), 'renderer_crash', 'render');
  await waitFor(() => expect(mock.capture).toHaveBeenCalledOnce());
  mock.capture.mockClear();
  mock.save.mockClear().mockRejectedValueOnce(new Error('disk full'));
  render(<DiagnosticPrivacySetting />);
  const toggle = screen.getByRole('switch', { name: 'diagnostics.title' });
  await waitFor(() => expect(toggle).toBeChecked());
  fireEvent.click(toggle);
  await screen.findByRole('alert');
  captureDiagnosticException(new Error('withdrawn fixture'), 'renderer_crash', 'render');
  expect(mock.capture).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  await waitFor(() => expect(mock.save).toHaveBeenCalledTimes(2));
  expect(mock.save).toHaveBeenNthCalledWith(1, false);
  expect(mock.save).toHaveBeenNthCalledWith(2, false);
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
});

it('later setup screens do not repeat an answered question', async () => {
  mock.state = { ...mock.state, prompted: true, opted_in: false, available: true };
  await setDiagnosticConsent(false);
  const view = render(<DiagnosticConsent onlyUnanswered />);
  await act(async () => {});
  expect(screen.queryByRole('switch')).toBeNull();
  view.unmount();
  render(<DiagnosticConsent />);
  expect(await screen.findByRole('switch')).toBeVisible();
});

it('a later screen opened while the answer is still saving hides it once saved', async () => {
  mock.state = { ...mock.state, prompted: false, opted_in: false, available: true };
  const welcome = render(<DiagnosticConsent />);
  await screen.findByRole('switch');
  welcome.unmount();
  let saved: (() => void) | undefined;
  mock.save.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        saved = () => resolve({ ...mock.state, prompted: true });
      }),
  );
  const saving = setDiagnosticConsent(false);
  render(<DiagnosticConsent onlyUnanswered />);
  await act(async () => {});
  mock.state = { ...mock.state, prompted: true };
  saved!();
  await act(async () => void (await saving));
  expect(screen.queryByRole('switch')).toBeNull();
});
