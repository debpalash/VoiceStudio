import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import '@/i18n';
import { listProfiles } from '@/lib/api/profiles';
import { queryKeys } from '@/lib/query';
import type { Profile } from '@/lib/api/types';
import { useClearHistory, useDeleteHistoryItem } from '@/hooks/use-history';
import { useDeleteProfile, useProfiles } from '@/hooks/use-profiles';
import { useCloneInputsReadiness } from '@/hooks/use-clone-readiness';
import { patchCloneSettings } from '@/lib/store/clone-settings';
import { EMPTY_DRAFT, NewCallForm } from '@/features/calls/new-call-form';
import { VoicesSidebar } from '@/features/clone/voices-sidebar';
import { VoicePickList } from '@/features/longform/voice-pick-list';
import { WorkflowInputs } from '@/features/workflows/workflow-inputs';

vi.mock('@/lib/api/profiles', async (original) => ({
  ...(await original<typeof import('@/lib/api/profiles')>()),
  listProfiles: vi.fn(),
  deleteProfile: vi.fn(async () => undefined),
}));
vi.mock('@/lib/api/history', async (original) => ({
  ...(await original<typeof import('@/lib/api/history')>()),
  deleteHistoryItem: vi.fn(async () => undefined),
  clearHistory: vi.fn(async () => undefined),
}));
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => vi.fn(),
  useRouterState: ({ select }: { select: (state: unknown) => unknown }) =>
    select({ location: { pathname: '/clone' } }),
  Link: ({ children }: { children: ReactNode }) => <a href="#x">{children}</a>,
}));

const ava = { id: 'p1', name: 'Ava', kind: 'clone', ref_audio_path: 'a.wav' } as Profile;
const message = 'Could not load your voices.';

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, wrapper };
}

function PickList() {
  const profiles = useProfiles();
  return (
    <VoicePickList
      label="Voice"
      profiles={profiles.data ?? []}
      value={null}
      onSelect={() => undefined}
    />
  );
}

beforeEach(() => {
  vi.mocked(listProfiles).mockReset().mockRejectedValue(new Error('offline'));
  patchCloneSettings({ selectedProfileId: 'p1', text: 'Hello' });
});

const callForm = (
  <NewCallForm
    draft={EMPTY_DRAFT}
    onChange={() => undefined}
    voices={[]}
    disclosureTemplate=""
    ready
    starting={false}
    onStart={() => undefined}
  />
);

it.each([
  ['the story and batch picker', <PickList key="p" />],
  [
    'a workflow step',
    <WorkflowInputs
      key="w"
      step={{ id: 's', kind: 'speak' } as never}
      onChange={() => undefined}
    />,
  ],
  ['a new call', <div key="c">{callForm}</div>],
])('%s says when the voices could not be loaded, and tries again', async (_name, picker) => {
  render(picker, { wrapper: setup().wrapper });
  expect((await screen.findByText(message)).getAttribute('role')).toBe('alert');
  vi.mocked(listProfiles).mockResolvedValue([ava]);
  fireEvent.click(screen.getByText(message).querySelector('button')!);
  await waitFor(() => expect(screen.queryByText(message)).toBeNull());
});

it('does not tell someone they have no voice for calls when the list failed to load', async () => {
  render(callForm, { wrapper: setup().wrapper });
  await screen.findByText(message);
  expect(screen.queryByText('No voice can place calls yet.')).toBeNull();
});

it('keeps the loaded voices, and the chosen one usable, when a refresh fails', async () => {
  vi.mocked(listProfiles).mockResolvedValueOnce([ava]);
  const { client, wrapper } = setup();
  const readiness = renderHook(() => useCloneInputsReadiness(), { wrapper });
  render(<VoicesSidebar />, { wrapper });
  await screen.findAllByText('Ava');
  const before = readiness.result.current;
  await act(() => client.invalidateQueries({ queryKey: queryKeys.profiles }));
  await waitFor(() => expect(client.getQueryState(queryKeys.profiles)?.status).toBe('error'));
  expect(screen.getAllByText('Ava').length).toBeGreaterThan(0);
  expect(before).toBeNull();
  expect(readiness.result.current).toBe(before);
  vi.mocked(listProfiles).mockResolvedValue([ava, { ...ava, id: 'p2', name: 'Ben' }]);
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  expect((await screen.findAllByText('Ben')).length).toBeGreaterThan(0);
});

it('removes a deleted voice and deleted takes at once, even if the refresh fails', async () => {
  const { client, wrapper } = setup();
  const music = [...queryKeys.history, 'music'];
  client.setQueryData(queryKeys.profiles, [ava, { ...ava, id: 'p2' }]);
  client.setQueryData(queryKeys.history, [{ id: 'h1' }, { id: 'h2' }]);
  client.setQueryData(music, [{ id: 'h1' }, { id: 'h2' }]);
  const { result } = renderHook(
    () => ({
      voice: useDeleteProfile(),
      take: useDeleteHistoryItem(),
      clear: useClearHistory(),
    }),
    { wrapper },
  );
  await act(() => result.current.voice.mutateAsync('p1'));
  await act(() => result.current.take.mutateAsync('h1'));
  expect(client.getQueryData(queryKeys.profiles)).toMatchObject([{ id: 'p2' }]);
  expect(client.getQueryData(queryKeys.history)).toEqual([{ id: 'h2' }]);
  expect(client.getQueryData(music)).toEqual([{ id: 'h2' }]);
  await act(() => result.current.clear.mutateAsync());
  expect(client.getQueryData(queryKeys.history)).toEqual([]);
  expect(client.getQueryData(music)).toEqual([]);
});

it('offers Retry when an empty voice list could not be refreshed', async () => {
  const { client, wrapper } = setup();
  client.setQueryData(queryKeys.profiles, []);
  render(<VoicesSidebar />, { wrapper });
  await act(() => client.invalidateQueries({ queryKey: queryKeys.profiles }));
  vi.mocked(listProfiles).mockResolvedValue([ava]);
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  expect((await screen.findAllByText('Ava')).length).toBeGreaterThan(0);
});
