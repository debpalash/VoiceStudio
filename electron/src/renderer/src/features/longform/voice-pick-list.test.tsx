import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { apiJson } from '@/lib/api/client';
import { queryKeys } from '@/lib/query';
import { VOICE_LIST_VIRTUAL_ABOVE, VoicePickList, voiceRows } from './voice-pick-list';

vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: vi.fn(),
}));

vi.mock('@/components/audio-preview-button', () => ({
  AudioPreviewButton: ({ src, onLoading }: { src: string; onLoading: (local: boolean) => void }) => (
    <button type="button" data-src={src} onClick={() => onLoading(false)}>
      preview
    </button>
  ),
}));

const page = (items: { id: string; name: string }[], total = items.length, offset = 0) => ({
  total,
  offset,
  limit: 60,
  items,
});
const headings = { yours: 'Yours', gallery: 'Gallery', loading: 'Loading', empty: 'None' };
const profiles = [
  { id: 'p1', name: 'Ava' },
  { id: 'p2', name: 'Ben' },
];

function show(props: Partial<Parameters<typeof VoicePickList>[0]> = {}) {
  const onSelect = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <VoicePickList
        label="Voice"
        defaultLabel="Default voice"
        profiles={profiles}
        value="p1"
        onSelect={onSelect}
        {...props}
      />
    </QueryClientProvider>,
  );
  return { onSelect, client };
}

beforeEach(() => vi.mocked(apiJson).mockReset());

it('lists the default, the user’s voices, then the gallery, filtered by the search', () => {
  const rows = (query: string) =>
    voiceRows({
      query,
      defaultLabel: 'Default voice',
      profiles,
      gallery: [{ id: 'a1', name: 'Bard' }],
      headings,
    }).map((row) => (row.kind === 'voice' ? row.name : `[${row.label}]`));
  expect(rows('')).toEqual(['Default voice', '[Yours]', 'Ava', 'Ben', '[Gallery]', 'Bard']);
  expect(rows('be')).toEqual(['[Yours]', 'Ben', '[Gallery]', 'Bard']);
  expect(
    voiceRows({ query: 'zz', defaultLabel: 'D', profiles, gallery: [], headings }).map(
      (row) => row.key,
    ),
  ).toEqual(['empty']);
  expect(
    voiceRows({ query: '', defaultLabel: 'D', profiles: [], gallery: null, headings }).map(
      (row) => row.key,
    ),
  ).toEqual(['default', 'h:gallery', 'loading']);
});

it('adds a picked gallery voice to the user’s voices and selects the new profile', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '') => {
    if (path.startsWith('/archetypes?')) return page([{ id: 'old-sage', name: 'Old Sage' }]);
    if (path.startsWith('/archetypes/old-sage/use')) return { profile_id: 'p9' };
    return undefined;
  });
  const { onSelect } = show();
  fireEvent.click(await screen.findByRole('option', { name: 'Old Sage' }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith('p9'));
  expect(
    vi
      .mocked(apiJson)
      .mock.calls.some(([path]) => path === '/archetypes/old-sage/use?name=Old+Sage'),
  ).toBe(true);
});

it('drops a gallery pick still saving when the picker closes', async () => {
  let save!: (value: { profile_id: string }) => void;
  vi.mocked(apiJson).mockImplementation(async (path = '') => {
    if (path.startsWith('/archetypes?')) return page([{ id: 'old-sage', name: 'Old Sage' }]);
    if (path.startsWith('/archetypes/old-sage/use'))
      return new Promise((resolve) => {
        save = resolve;
      });
    return undefined;
  });
  const onSelect = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <VoicePickList
        label="Voice"
        defaultLabel="Default voice"
        profiles={profiles}
        value={null}
        onSelect={onSelect}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('option', { name: 'Old Sage' }));
  await waitFor(() => expect(save).toBeTypeOf('function'));
  const signal = vi
    .mocked(apiJson)
    .mock.calls.find(([path]) => path?.includes('/use'))?.[1]?.signal;
  view.unmount();
  expect(signal?.aborted).toBe(true);
  save({ profile_id: 'p9' });
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(onSelect).not.toHaveBeenCalled();
});

it('picks the user’s own voices directly, and the default as null', async () => {
  vi.mocked(apiJson).mockResolvedValue(page([]));
  const { onSelect } = show();
  expect(screen.getByRole('option', { name: 'Ava' }).getAttribute('aria-selected')).toBe('true');
  fireEvent.click(screen.getByRole('option', { name: 'Ben' }));
  fireEvent.click(screen.getByRole('option', { name: 'Default voice' }));
  expect(onSelect.mock.calls).toEqual([['p2'], [null]]);
  expect(vi.mocked(apiJson).mock.calls.every(([path]) => !path.includes('/use'))).toBe(true);
});

it('searches the gallery on the backend and picks with the keyboard', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '') =>
    new URLSearchParams(path.split('?')[1]).get('q') === 'sage'
      ? page([{ id: 'old-sage', name: 'Old Sage' }])
      : page([]),
  );
  const { onSelect } = show();
  const search = screen.getByRole('combobox', { name: i18n.t('common.search') });
  fireEvent.change(search, { target: { value: 'sage' } });
  await screen.findByRole('option', { name: 'Old Sage' });
  expect(screen.queryByRole('option', { name: 'Ava' })).toBeNull();
  vi.mocked(apiJson).mockResolvedValueOnce({ profile_id: 'p9' });
  fireEvent.keyDown(search, { key: 'ArrowDown' });
  fireEvent.keyDown(search, { key: 'Enter' });
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith('p9'));
});

it('keeps the user’s voices working when the gallery cannot load', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '') => {
    if (path.startsWith('/archetypes')) throw new Error('offline');
  });
  show();
  await waitFor(() => expect(screen.queryByText(i18n.t('common.loading'))).toBeNull());
  expect(screen.getByRole('option', { name: 'Ben' })).toBeTruthy();
  expect(screen.queryByText(i18n.t('voiceSelector.gallery'))).toBeNull();
});

it('mounts only the rows in view once the list is long', async () => {
  const many = Array.from({ length: 300 }, (_, i) => ({ id: `a${i}`, name: `Voice ${i}` }));
  vi.mocked(apiJson).mockResolvedValue(page(many.slice(0, 60), 300));
  show();
  await waitFor(() => expect(screen.getByRole('listbox').getAttribute('aria-busy')).toBeNull());
  // 60 gallery voices + the default, the user's two and two headings.
  expect(65).toBeGreaterThan(VOICE_LIST_VIRTUAL_ABOVE);
  expect(screen.queryAllByRole('option').length).toBeLessThan(60);
});

it('refreshes the user’s voices when a cancelled gallery pick may still have saved', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '', init?: RequestInit) => {
    if (path.startsWith('/archetypes?')) return page([{ id: 'old-sage', name: 'Old Sage' }]);
    if (!path.includes('/use')) return undefined;
    // Like the real client, an aborted request rejects.
    return new Promise((_, reject) =>
      init?.signal?.addEventListener('abort', () => reject(new DOMException('', 'AbortError'))),
    );
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  const view = render(
    <QueryClientProvider client={client}>
      <VoicePickList label="Voice" profiles={profiles} value={null} onSelect={vi.fn()} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('option', { name: 'Old Sage' }));
  view.unmount();
  await waitFor(() =>
    expect(invalidate).toHaveBeenCalledWith({ queryKey: expect.arrayContaining(['profiles']) }),
  );
});

it('never picks a gallery voice found for the previous search words', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '') =>
    new URLSearchParams(path.split('?')[1]).get('q') === 'sage'
      ? page([{ id: 'old-sage', name: 'Old Sage' }])
      : page([]),
  );
  const { onSelect } = show();
  const search = screen.getByRole('combobox', { name: i18n.t('common.search') });
  fireEvent.change(search, { target: { value: 'sage' } });
  await screen.findByRole('option', { name: 'Old Sage' });
  // Retyped, and Enter before the new search has run.
  fireEvent.change(search, { target: { value: 'bard' } });
  expect(screen.queryByRole('option', { name: 'Old Sage' })).toBeNull();
  fireEvent.keyDown(search, { key: 'ArrowDown' });
  fireEvent.keyDown(search, { key: 'Enter' });
  expect(onSelect).not.toHaveBeenCalled();
  expect(vi.mocked(apiJson).mock.calls.every(([path]) => !path.includes('/use'))).toBe(true);
});

it('keeps loaded gallery voices when a later page fails', async () => {
  const first = Array.from({ length: 5 }, (_, i) => ({ id: `a${i}`, name: `Voice ${i}` }));
  vi.mocked(apiJson).mockImplementation(async (path = '') => {
    if (!path.startsWith('/archetypes?')) return undefined;
    if (new URLSearchParams(path.split('?')[1]).get('offset') === '0') return page(first, 300);
    throw new Error('offline');
  });
  show();
  await screen.findByRole('option', { name: 'Voice 4' });
  fireEvent.scroll(screen.getByRole('listbox'));
  await waitFor(() =>
    expect(vi.mocked(apiJson).mock.calls.some(([path]) => path.includes('offset=5'))).toBe(true),
  );
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.getByRole('option', { name: 'Voice 4' })).toBeTruthy();
});

it('says the gallery failed and retries on request, keeping the user’s voices', async () => {
  let fail = true;
  vi.mocked(apiJson).mockImplementation(async (path = '') => {
    if (path === '/profiles') return profiles;
    if (!path.startsWith('/archetypes?')) return undefined;
    if (fail) throw new Error('offline');
    return page([{ id: 'old-sage', name: 'Old Sage' }]);
  });
  show();
  const retry = await screen.findByRole('button', { name: i18n.t('common.retry') });
  screen.getByText(i18n.t('voiceSelector.galleryFailed'));
  expect(screen.getByRole('option', { name: 'Ben' })).toBeTruthy();
  fail = false;
  fireEvent.click(retry);
  await screen.findByRole('option', { name: 'Old Sage' });
  expect(screen.queryByText(i18n.t('voiceSelector.galleryFailed'))).toBeNull();
});

it('plays the user’s voices and gallery voices without picking them', async () => {
  vi.mocked(apiJson).mockImplementation(async (path = '') =>
    path === '/profiles' ? profiles : page([{ id: 'old-sage', name: 'Old Sage' }]),
  );
  const fetched = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(''));
  const { onSelect, client } = show();
  act(() => client.setQueryData(queryKeys.profiles, profiles));
  await screen.findByRole('option', { name: 'Old Sage' });
  const buttons = await waitFor(() => {
    const found = screen.getAllByRole('button', { name: 'preview' });
    expect(found).toHaveLength(3); // Ava, Ben and Old Sage; the default has no clip.
    return found;
  });
  expect(buttons.map((button) => button.dataset.src)).toEqual([
    expect.stringMatching(/\/profiles\/p1\/audio$/),
    expect.stringMatching(/\/profiles\/p2\/audio$/),
    expect.stringMatching(/\/archetypes\/old-sage\/preview$/),
  ]);
  for (const button of buttons) fireEvent.click(button);
  await waitFor(() => expect(fetched).toHaveBeenCalledTimes(3));
  expect(onSelect).not.toHaveBeenCalled();
  expect(vi.mocked(apiJson).mock.calls.every(([path]) => !path.includes('/use'))).toBe(true);
  fetched.mockRestore();
});
