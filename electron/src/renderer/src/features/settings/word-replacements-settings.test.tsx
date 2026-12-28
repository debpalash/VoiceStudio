import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ apiJson: vi.fn() }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.apiJson }));
import { WordReplacementsSettings } from './word-replacements-settings';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <WordReplacementsSettings />
    </QueryClientProvider>,
  );

it('adds a replacement and saves the whole list', async () => {
  mock.apiJson.mockImplementation(
    async (_path: string, init?: { method?: string; body?: string }) =>
      init?.method === 'PUT' ? JSON.parse(init.body ?? '{}') : { entries: [] },
  );
  mount();
  const save = await screen.findByRole('button', { name: 'common.save' });
  expect(save).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'dictation.replacements_add' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'dictation.replacements_from' }), {
    target: { value: 'Olaf Haas' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'dictation.replacements_to' }), {
    target: { value: 'Olaf Hars' },
  });
  expect(save).toBeEnabled();
  fireEvent.click(save);
  await waitFor(() => expect(save).toBeDisabled());
  const put = mock.apiJson.mock.calls.find(([, init]) => init?.method === 'PUT');
  expect(put?.[0]).toBe('/api/settings/word-replacements');
  expect(JSON.parse(put?.[1].body)).toEqual({ entries: [{ from: 'Olaf Haas', to: 'Olaf Hars' }] });
});

it('removes a saved replacement and drops blank rows on save', async () => {
  mock.apiJson.mockImplementation(
    async (_path: string, init?: { method?: string; body?: string }) =>
      init?.method === 'PUT'
        ? JSON.parse(init.body ?? '{}')
        : { entries: [{ from: 'iphone', to: 'iPhone' }] },
  );
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'dictation.replacements_remove' }));
  fireEvent.click(screen.getByRole('button', { name: 'dictation.replacements_add' }));
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  await waitFor(() =>
    expect(mock.apiJson.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true),
  );
  const put = mock.apiJson.mock.calls.find(([, init]) => init?.method === 'PUT');
  expect(JSON.parse(put?.[1].body)).toEqual({ entries: [] });
});

it('offers Retry when the list cannot be loaded', async () => {
  mock.apiJson.mockRejectedValueOnce(new Error('offline'));
  mock.apiJson.mockResolvedValue({ entries: [] });
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'backend.retry' }));
  expect(await screen.findByRole('button', { name: 'dictation.replacements_add' })).toBeEnabled();
});

it('keeps the list and an unsaved edit when a later refresh fails', async () => {
  mock.apiJson.mockResolvedValueOnce({ entries: [{ from: 'a', to: 'b' }] });
  mock.apiJson.mockRejectedValue(new Error('offline'));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <WordReplacementsSettings />
    </QueryClientProvider>,
  );
  const field = await screen.findByRole('textbox', { name: 'dictation.replacements_to' });
  fireEvent.change(field, { target: { value: 'edited' } });
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(client.getQueryCache().getAll()[0].state.status).toBe('error'));
  expect(screen.getByRole('textbox', { name: 'dictation.replacements_to' })).toHaveValue('edited');
  // Saving would replace the whole list, including anything added elsewhere.
  expect(screen.getByRole('button', { name: 'common.save' })).toBeDisabled();
  mock.apiJson.mockResolvedValue({
    entries: [
      // The same phrase to the server, which would keep the last one: not my edit.
      { from: ' A ', to: 'b' },
      { from: 'elsewhere', to: 'kept' },
    ],
  });
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled());
  // An entry added elsewhere joins the unsaved edit, so saving does not delete it.
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  await waitFor(() =>
    expect(mock.apiJson.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true),
  );
  const put = mock.apiJson.mock.calls.find(([, init]) => init?.method === 'PUT');
  expect(JSON.parse(put?.[1].body)).toEqual({
    entries: [
      { from: 'a', to: 'edited' },
      { from: 'elsewhere', to: 'kept' },
    ],
  });
});
