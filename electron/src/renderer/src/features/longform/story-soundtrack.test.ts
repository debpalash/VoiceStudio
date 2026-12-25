import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { focusManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@/i18n';
import { ApiError } from '@/lib/api/client';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import type { SfxStatus } from '@/lib/api/sfx';
import type { Draft } from './longform-session';
import { StorySoundtrack, suggestSoundCues } from './story-soundtrack';

const api = vi.hoisted(() => vi.fn());
const fetchStatus = vi.hoisted(() => vi.fn());
const listMusicHistory = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiFetch: api,
}));
vi.mock('@/lib/api/history', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/history')>()),
  listMusicHistory,
}));
vi.mock('@/lib/api/sfx', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/sfx')>()),
  fetchSfxStatus: fetchStatus,
}));
vi.mock('@/features/settings/engine-install', () => ({ EngineInstall: () => null }));

const ready: SfxStatus = {
  engine_id: 'moss-soundeffect',
  available: true,
  installed: true,
  supported: true,
  reason: null,
  reason_code: null,
  install_allowed: true,
  download_bytes: 1,
  license: 'Apache-2.0',
  default_seconds: 10,
  min_seconds: 1,
  max_seconds: 30,
  max_prompt_chars: 500,
};

beforeEach(() => {
  fetchStatus.mockReset().mockResolvedValue(ready);
  listMusicHistory.mockReset().mockResolvedValue([]);
});
afterEach(() => {
  vi.useRealTimers();
  focusManager.setFocused(undefined);
});

function renderSoundtrack() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 10_000 } },
  });
  const view = render(
    createElement(
      QueryClientProvider,
      { client },
      createElement(StorySoundtrack, {
        draft: { output: 'story_fixture.mp3', outputChapters: [], lines: [] } as unknown as Draft,
        mode: 'stories',
        timeline: { starts: [], clips: [], total: 3, measured: true },
        disabled: false,
        onBusy: vi.fn(),
      }),
    ),
  );
  const details = view.container.querySelector('details')!;
  return {
    ...view,
    client,
    toggle(open: boolean) {
      details.open = open;
      fireEvent(details, new Event('toggle'));
    },
  };
}

const tick = async (ms = 0) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};

it('makes no SFX status requests on a music-only soundtrack', async () => {
  vi.useFakeTimers();
  focusManager.setFocused(true);
  fetchStatus.mockResolvedValue({ ...ready, available: false, supported: false });
  const view = renderSoundtrack();
  await tick(15_000);
  expect(fetchStatus).not.toHaveBeenCalled();
  view.toggle(true);
  await tick(15_000);
  expect(fetchStatus).not.toHaveBeenCalled();
});

it('checks an unsupported host once, with no repeated status polling', async () => {
  vi.useFakeTimers();
  focusManager.setFocused(true);
  fetchStatus.mockResolvedValue({ ...ready, available: false, supported: false, installed: false });
  const view = renderSoundtrack();
  view.toggle(true);
  fireEvent.click(screen.getByRole('button', { name: 'Add effect' }));
  await tick(10);
  expect(fetchStatus).toHaveBeenCalledTimes(1);
  await tick(15_000);
  expect(fetchStatus).toHaveBeenCalledTimes(1);
});

it('pauses status polling on collapse and resumes with the retained cue on reopen', async () => {
  vi.useFakeTimers();
  focusManager.setFocused(true);
  fetchStatus.mockResolvedValue({ ...ready, available: false, installed: false });
  const view = renderSoundtrack();
  view.toggle(true);
  fireEvent.click(screen.getByRole('button', { name: 'Add effect' }));
  fireEvent.change(screen.getByLabelText('Describe the sound'), { target: { value: 'Rain' } });
  await tick(10);
  expect(fetchStatus).toHaveBeenCalledTimes(1);
  await tick(5000);
  expect(fetchStatus).toHaveBeenCalledTimes(2);
  view.toggle(false);
  await tick(15_000);
  expect(fetchStatus).toHaveBeenCalledTimes(2);
  expect(listMusicHistory).toHaveBeenCalledTimes(1);
  await act(async () => {
    await view.client.invalidateQueries({ queryKey: ['history'] });
  });
  expect(listMusicHistory).toHaveBeenCalledTimes(1);
  fetchStatus.mockResolvedValue(ready);
  view.toggle(true);
  await tick(10);
  expect(fetchStatus).toHaveBeenCalledTimes(3);
  expect(listMusicHistory).toHaveBeenCalledTimes(2);
  expect(screen.getByLabelText('Describe the sound')).toHaveValue('Rain');
  expect(screen.getByRole('button', { name: 'Download' })).toBeEnabled();
  await tick(15_000);
  expect(fetchStatus).toHaveBeenCalledTimes(3);
});

it('recovers from a failed status check while a cue needs the engine and stops when removed', async () => {
  vi.useFakeTimers();
  focusManager.setFocused(true);
  fetchStatus.mockRejectedValueOnce(new Error('Backend reconnecting'));
  fetchStatus.mockResolvedValue({ ...ready, available: false, installed: false });
  const view = renderSoundtrack();
  view.toggle(true);
  fireEvent.click(screen.getByRole('button', { name: 'Add effect' }));
  await tick(10);
  expect(fetchStatus).toHaveBeenCalledTimes(1);
  await tick(5000);
  expect(fetchStatus).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', { name: /Remove Sound effects/i }));
  await tick(15_000);
  expect(fetchStatus).toHaveBeenCalledTimes(2);
});

it('uses contextual cues only from lines present in the narration', () => {
  const cues = suggestSoundCues(
    [
      { id: '1', text: 'Hello, friend.', profileId: null },
      { id: '2', text: 'Suddenly, the door slammed.', profileId: null },
      { id: '3', text: 'Thunder rolled.', profileId: null },
    ],
    {
      starts: [0, 1, 3],
      total: 3,
      measured: true,
      clips: [
        { id: '1', start: 0, end: 1 },
        { id: '2', start: 1, end: 3 },
      ],
    },
  );
  expect(cues).toEqual([
    expect.objectContaining({
      id: '2',
      prompt: expect.stringContaining('the door slammed'),
      seconds: expect.any(Number),
    }),
  ]);
  expect(cues[0].seconds).toBeGreaterThan(1);
  expect(cues[0].seconds).toBeLessThan(3);
});

it.each([
  ['sfx_timeout', 'Generating this sound effect took too long. Try a shorter duration.'],
  [
    'soundtrack_probe_failed',
    'FFprobe is unavailable. Download or repair it in Audio tools, then retry.',
  ],
])('localizes %s during export and releases synthesis admission', async (code, message) => {
  api.mockImplementation(async (_path: string, init: RequestInit) => {
    expect(acquireSynthesis()).toBeNull();
    expect(JSON.parse(String(init.body)).effects).toEqual([
      { prompt: 'Rain', duration: 10, seconds: 0 },
    ]);
    throw new ApiError(503, 'English raw backend message', {
      detail: { code, message: 'English raw backend message' },
    });
  });
  const view = render(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(StorySoundtrack, {
        draft: { output: 'story_fixture.mp3', outputChapters: [], lines: [] } as unknown as Draft,
        mode: 'stories',
        timeline: { starts: [], clips: [], total: 3, measured: true },
        disabled: false,
        onBusy: vi.fn(),
      }),
    ),
  );
  const details = view.container.querySelector('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  fireEvent.click(await screen.findByRole('button', { name: 'Add effect' }));
  fireEvent.change(screen.getByLabelText('Describe the sound'), { target: { value: 'Rain' } });
  const download = screen.getByRole('button', { name: 'Download' });
  await waitFor(() => expect(download).toBeEnabled());
  fireEvent.click(download);
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByText('English raw backend message')).toBeNull();
  const release = acquireSynthesis();
  expect(release).not.toBeNull();
  release?.();
});
