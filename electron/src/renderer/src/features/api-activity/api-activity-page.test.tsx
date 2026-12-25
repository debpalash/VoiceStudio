import type { ReactNode } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiJson } from '@/lib/api/client';
import { ApiActivityPage } from './api-activity-page';
import type { ApiActivityRequest, ApiActivitySnapshot } from './types';

const backendStatus = vi.hoisted(() => ({ stage: 'ready', baseUrl: 'http://first.test' }));

vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: { children: ReactNode }) => <header>{children}</header>,
}));
vi.mock('@/hooks/use-backend-status', () => ({
  useBackendStatus: () => backendStatus,
  isBackendReachable: (stage: string) => stage === 'ready',
}));
vi.mock('@/lib/api/client', () => ({
  apiJson: vi.fn(),
  ApiError: class extends Error {
    constructor(
      public status: number,
      message: string,
    ) {
      super(message);
    }
  },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: { count?: number }) =>
      key === 'api_activity.dropped' ? `Dropped: ${options?.count}` : key,
    i18n: { language: 'en' },
  }),
}));

const START = 1_795_878_000;
function request(overrides: Partial<ApiActivityRequest> = {}): ApiActivityRequest {
  return {
    id: 'request-one',
    method: 'POST',
    path: '/v1/audio/speech',
    source: 'openai',
    status: 'running',
    stage: 'generating',
    engine: 'voxcpm2',
    model: 'openbmb/VoxCPM2',
    started_at: START,
    finished_at: null,
    elapsed_ms: 1_500,
    http_status: null,
    response_bytes: 0,
    error_code: null,
    ...overrides,
  };
}
const clients: QueryClient[] = [];
function mount(snapshot: ApiActivitySnapshot = { requests: [], dropped: 0, limit: 200 }) {
  vi.mocked(apiJson).mockResolvedValue(snapshot);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  const view = render(
    <QueryClientProvider client={client}>
      <ApiActivityPage />
    </QueryClientProvider>,
  );
  return {
    ...view,
    rerenderPage: () =>
      view.rerender(
        <QueryClientProvider client={client}>
          <ApiActivityPage />
        </QueryClientProvider>,
      ),
  };
}

beforeEach(() => {
  vi.mocked(apiJson).mockReset();
  Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
  backendStatus.stage = 'ready';
  backendStatus.baseUrl = 'http://first.test';
});
afterEach(() => {
  cleanup();
  for (const client of clients.splice(0)) client.clear();
  vi.useRealTimers();
});

describe('API activity', () => {
  it('shows metadata, live stages, expandable details, and the privacy boundary', async () => {
    mount({ requests: [request()], dropped: 3, limit: 200 });
    expect(await screen.findByText('/v1/audio/speech')).toBeInTheDocument();
    expect(screen.getByText('api_activity.stage_generating')).toBeInTheDocument();
    expect(screen.getByText('voxcpm2')).toBeInTheDocument();
    expect(screen.getByText('openbmb/VoxCPM2')).toBeInTheDocument();
    expect(screen.getByText('api_activity.session_note')).toBeInTheDocument();
    expect(screen.getByText('Dropped: 3')).toBeInTheDocument();
    const details = screen.getByText('/v1/audio/speech').closest('details');
    const summary = details?.querySelector('summary');
    expect(summary).toBeInTheDocument();
    expect(summary).not.toHaveTextContent('openbmb/VoxCPM2');
    expect(summary).not.toHaveTextContent('api_activity.source_openai');
    expect(screen.getByText('api_activity.session_note')).not.toBeVisible();
    expect(details?.querySelector('dd')?.textContent).toBe('request-one');
    expect(document.querySelector('audio')).toBeNull();
    expect(apiJson).toHaveBeenCalledWith('/system/api-activity', {
      signal: expect.any(AbortSignal),
    });
  });

  it('filters finished and cancelled requests without losing active counts', async () => {
    mount({
      requests: [
        request(),
        request({
          id: 'done',
          path: '/generate',
          status: 'completed',
          stage: 'completed',
          http_status: 200,
        }),
        request({
          id: 'cancelled',
          path: '/v1/text-to-speech/voice',
          status: 'cancelled',
          stage: 'cancelled',
          source: 'elevenlabs',
        }),
      ],
      dropped: 0,
      limit: 200,
    });
    await screen.findByText('/generate');
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.completed 1' }));
    expect(screen.queryByText('/v1/audio/speech')).toBeNull();
    expect(screen.getByText('/generate')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'api_activity.running 1' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.cancelled 1' }));
    expect(screen.getByText('/v1/text-to-speech/voice')).toBeInTheDocument();
    expect(screen.queryByText('/generate')).toBeNull();
  });

  it('keeps polling paused until resumed, supports manual refresh, and stops on unmount', async () => {
    vi.useFakeTimers();
    const view = mount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(apiJson).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.refresh' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(apiJson).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.resume' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(apiJson).toHaveBeenCalledTimes(4);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(5);
    view.unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(5);
  });

  it.each(['resume', 'refresh'])(
    'recovers with %s after pausing the initial request',
    async (action) => {
      vi.useFakeTimers();
      let resolveInitial!: (snapshot: ApiActivitySnapshot) => void;
      vi.mocked(apiJson).mockReturnValueOnce(
        new Promise((resolve) => {
          resolveInitial = resolve;
        }),
      );
      mount({ requests: [request()], dropped: 0, limit: 200 });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(apiJson).toHaveBeenCalledTimes(1);
      expect(screen.getByText('api_activity.loading')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
      expect(screen.queryByText('api_activity.loading')).toBeNull();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(screen.getByRole('button', { name: 'api_activity.resume' })).toBeEnabled();
      expect(screen.getByRole('button', { name: 'api_activity.refresh' })).toBeEnabled();
      await act(async () => {
        resolveInitial({ requests: [request({ path: '/generate' })], dropped: 0, limit: 200 });
        await vi.advanceTimersByTimeAsync(2_000);
      });
      expect(screen.queryByText('/generate')).toBeNull();
      expect(apiJson).toHaveBeenCalledTimes(1);
      fireEvent.click(screen.getByRole('button', { name: `api_activity.${action}` }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
      expect(apiJson).toHaveBeenCalledTimes(2);
      expect(screen.getByRole('status')).toHaveTextContent(
        action === 'resume' ? 'api_activity.live' : 'api_activity.paused',
      );
    },
  );

  it('can resume after changing backends while paused without showing a stale loading state', async () => {
    vi.useFakeTimers();
    const view = mount({ requests: [request()], dropped: 0, limit: 200 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    backendStatus.baseUrl = 'http://second.test';
    view.rerenderPage();
    expect(screen.queryByText('/v1/audio/speech')).toBeNull();
    expect(screen.queryByText('api_activity.loading')).toBeNull();
    expect(screen.getByRole('button', { name: 'api_activity.resume' })).toBeEnabled();
    expect(apiJson).toHaveBeenCalledTimes(1);
    vi.mocked(apiJson).mockResolvedValue({
      requests: [request({ path: '/generate' })],
      dropped: 0,
      limit: 200,
    });
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.resume' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('/generate')).toBeInTheDocument();
    expect(apiJson).toHaveBeenCalledTimes(2);
  });

  it('updates elapsed time for active requests without waiting for a server response', async () => {
    vi.useFakeTimers();
    vi.setSystemTime((START + 2) * 1_000);
    mount({ requests: [request()], dropped: 0, limit: 200 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const elapsed = document.querySelector('summary .tabular-nums');
    const before = elapsed?.textContent;
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_000);
    });
    expect(elapsed?.textContent).toBe(before);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.resume' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(elapsed?.textContent).not.toBe(before);
  });

  it('keeps rows and durations fixed when a poll resolves after Pause, until Refresh', async () => {
    vi.useFakeTimers();
    vi.setSystemTime((START + 2) * 1_000);
    mount({ requests: [request()], dropped: 0, limit: 200 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    let resolvePoll!: (snapshot: ApiActivitySnapshot) => void;
    vi.mocked(apiJson).mockReturnValueOnce(
      new Promise((resolve) => {
        resolvePoll = resolve;
      }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    const elapsed = document.querySelector('summary .tabular-nums')?.textContent;
    const refreshed = {
      requests: [request({ id: 'later', path: '/generate', elapsed_ms: 9_000 })],
      dropped: 0,
      limit: 200,
    };
    await act(async () => {
      resolvePoll(refreshed);
      await vi.advanceTimersByTimeAsync(4_000);
    });
    expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
    expect(screen.queryByText('/generate')).toBeNull();
    expect(document.querySelector('summary .tabular-nums')?.textContent).toBe(elapsed);
    vi.mocked(apiJson).mockResolvedValueOnce(refreshed);
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.refresh' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByText('/generate')).toBeInTheDocument();
    expect(screen.queryByText('/v1/audio/speech')).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('api_activity.paused');
  });

  it('stops the duration clock while hidden and catches up when shown', async () => {
    vi.useFakeTimers();
    vi.setSystemTime((START + 2) * 1_000);
    mount({ requests: [request()], dropped: 0, limit: 200 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_001);
    });
    const before = document.querySelector('summary .tabular-nums')?.textContent;
    act(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(document.querySelector('summary .tabular-nums')?.textContent).toBe(before);
    act(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(document.querySelector('summary .tabular-nums')?.textContent).not.toBe(before);
  });

  it('clears finished requests and refreshes without clearing active work', async () => {
    const active = request();
    mount({
      requests: [
        active,
        request({ id: 'done', path: '/generate', status: 'completed', stage: 'completed' }),
      ],
      dropped: 0,
      limit: 200,
    });
    await screen.findByText('/generate');
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    vi.mocked(apiJson)
      .mockResolvedValueOnce({ cleared: 1 })
      .mockResolvedValue({ requests: [active], dropped: 0, limit: 200 });
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.clear_finished' }));
    await waitFor(() => expect(screen.queryByText('/generate')).toBeNull());
    expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
    expect(apiJson).toHaveBeenCalledWith('/system/api-activity', { method: 'DELETE' });
    expect(screen.getByRole('button', { name: 'api_activity.clear_finished' })).toBeDisabled();
    expect(screen.getByRole('status')).toHaveTextContent('api_activity.paused');
  });

  it('hides cached rows if a manual refresh while paused loses administrator access', async () => {
    mount({ requests: [request()], dropped: 0, limit: 200 });
    await screen.findByText('/v1/audio/speech');
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.pause' }));
    vi.mocked(apiJson).mockRejectedValueOnce(new ApiError(403, 'private server detail'));
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.refresh' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('api_activity.admin_only');
    expect(screen.queryByText('/v1/audio/speech')).toBeNull();
    expect(screen.queryByText('private server detail')).toBeNull();
    expect(screen.getByRole('button', { name: 'api_activity.resume' })).toBeDisabled();
  });

  it('distinguishes failed polls from a manual pause and freezes cached request durations until recovery', async () => {
    vi.useFakeTimers();
    vi.setSystemTime((START + 2) * 1_000);
    const snapshot = { requests: [request()], dropped: 0, limit: 200 };
    mount(snapshot);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const seconds = () =>
      Number.parseFloat(document.querySelector('summary .tabular-nums')?.textContent ?? '');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    const beforeFailure = seconds();
    expect(beforeFailure).toBeGreaterThan(1.5);
    vi.mocked(apiJson).mockRejectedValue(new Error('connection lost'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('api_activity.load_error');
    // A failed poll freezes the shown duration; it never jumps back to the last sample.
    expect(seconds()).toBeGreaterThanOrEqual(beforeFailure);
    expect(screen.getByRole('status')).toHaveTextContent('modelSettings.unavailable');
    expect(screen.getByRole('button', { name: 'api_activity.pause' })).toBeDisabled();
    expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
    const elapsed = document.querySelector('summary .tabular-nums');
    const frozen = elapsed?.textContent;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4_000);
    });
    expect(elapsed?.textContent).toBe(frozen);
    vi.mocked(apiJson).mockResolvedValue(snapshot);
    fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByRole('status')).toHaveTextContent('api_activity.live');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('stops polling forbidden access and hides raw server details', async () => {
    vi.useFakeTimers();
    mount();
    vi.mocked(apiJson).mockRejectedValue(new ApiError(403, 'private server detail'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.refresh' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('api_activity.admin_only');
    const calls = vi.mocked(apiJson).mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(calls);
    expect(screen.queryByText('private server detail')).toBeNull();
  });

  it('does not show the previous server activity while a new backend is connecting', async () => {
    const view = mount({ requests: [request()], dropped: 0, limit: 200 });
    await screen.findByText('/v1/audio/speech');
    vi.mocked(apiJson).mockReturnValueOnce(new Promise<never>(() => {}));
    backendStatus.baseUrl = 'http://second.test';
    view.rerenderPage();
    expect(screen.queryByText('/v1/audio/speech')).toBeNull();
    expect(screen.getByText('api_activity.loading')).toBeInTheDocument();
  });

  it('freezes cached activity and disables refresh while the backend is unreachable', async () => {
    vi.useFakeTimers();
    const view = mount({ requests: [request()], dropped: 0, limit: 200 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    backendStatus.stage = 'stopped';
    view.rerenderPage();
    expect(screen.getByRole('status')).toHaveTextContent('modelMaintenance.offline');
    expect(screen.getByRole('alert')).toHaveTextContent('api_activity.load_error');
    expect(screen.getByRole('button', { name: 'api_activity.refresh' })).toBeDisabled();
    const elapsed = document.querySelector('summary .tabular-nums');
    const frozen = elapsed?.textContent;
    const calls = vi.mocked(apiJson).mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4_000);
    });
    expect(apiJson).toHaveBeenCalledTimes(calls);
    expect(elapsed?.textContent).toBe(frozen);
  });

  it('shows empty and recoverable error states without exposing raw server details', async () => {
    mount();
    expect(await screen.findByText('api_activity.empty_title')).toBeInTheDocument();
    vi.mocked(apiJson).mockRejectedValueOnce(new Error('sensitive exception'));
    fireEvent.click(screen.getByRole('button', { name: 'api_activity.refresh' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('api_activity.load_error');
    expect(screen.queryByText('sensitive exception')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });
});

it('searches request metadata locally and resets without refetching', async () => {
  mount({ requests: [request()], dropped: 0, limit: 200 });
  await screen.findByText('/v1/audio/speech');
  const search = screen.getByRole('searchbox');
  fireEvent.change(search, { target: { value: 'no-match' } });
  expect(screen.getByRole('heading', { name: 'api_activity.no_matches' })).toBeInTheDocument();
  const announced = screen.getByText('api_activity.no_matches', { selector: '[aria-live]' });
  fireEvent.change(search, { target: { value: 'VOXCPM' } });
  expect(announced).toBeInTheDocument();
  expect(announced).toBeEmptyDOMElement();
  expect(screen.getByText('/v1/audio/speech')).toBeInTheDocument();
  expect(apiJson).toHaveBeenCalledTimes(1);
});
