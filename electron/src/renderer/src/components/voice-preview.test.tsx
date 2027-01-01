import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  player: null as Record<string, () => void> | null,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./media-player', () => ({
  audioSource: (src: string) => ({ src }),
  audioLoaders: [],
  MediaProvider: () => null,
  StudioMediaPlayer: (props: Record<string, () => void>) => {
    mocks.player = props;
    return null;
  },
}));
vi.mock('@/lib/api/client', () => ({
  ApiError: class extends Error {
    constructor(
      public status: number,
      message: string,
      public payload: unknown,
    ) {
      super(message);
    }
  },
  apiFetch: mocks.apiFetch,
  apiPath: (path: string) => path,
  describeError: (error: Error) => error.message,
}));
import { ApiError } from '@/lib/api/client';
import { VoicePreview } from './voice-preview';

it('asks for the licence again when Retry plays the local fallback', async () => {
  const licence = new (ApiError as any)(403, 'licence', {
    detail: { code: 'model_licence_required', models: [{ repo_id: 'm', fingerprint: 'f' }] },
  });
  mocks.apiFetch.mockImplementation(async (path: string) => {
    if (path === '/clip?local') throw licence;
    return { body: null };
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VoicePreview
        path="/clip"
        fallbackPath="/clip?local"
        source="s"
        onInteract={() => {}}
        onPlaying={() => {}}
      />
    </QueryClientProvider>,
  );
  const probed = () => mocks.apiFetch.mock.calls.map(([path]) => path);

  fireEvent.click(screen.getByRole('button'));
  await waitFor(() => expect(mocks.player).not.toBeNull());
  await act(async () => mocks.player!.onError());
  expect(probed()).toEqual(['/clip', '/clip?local']);
  await act(async () => mocks.player!.onError());

  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'player.unavailable · common.retry' }));
  });
  expect(probed()).toEqual(['/clip', '/clip?local', '/clip?local']);
});
