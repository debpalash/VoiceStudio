import { expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@/i18n';
import { ApiError } from '@/lib/api/client';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import type { Draft } from './longform-session';
import { StorySoundtrack, suggestSoundCues } from './story-soundtrack';

const api = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiFetch: api,
}));
vi.mock('@/hooks/use-history', () => ({ useHistory: () => ({ data: [] }) }));
vi.mock('@/lib/api/sfx', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/sfx')>()),
  fetchSfxStatus: async () => ({
    available: true,
    default_seconds: 10,
    min_seconds: 1,
    max_seconds: 30,
    max_prompt_chars: 500,
  }),
}));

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
