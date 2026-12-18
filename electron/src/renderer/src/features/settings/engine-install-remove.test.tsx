import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api, describeError: String }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: { name?: string; size?: string }) =>
      options?.size ? key + ' ' + options.size : options?.name ? `${key}:${options.name}` : key,
  }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children?: React.ReactNode }) => <a>{children}</a>,
}));
import { EngineInstall } from './engine-install';

function renderInstall(props: Partial<Parameters<typeof EngineInstall>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <EngineInstall id="moss-soundeffect" name="Sound effects" repairOnly {...props} />
    </QueryClientProvider>,
  );
}

beforeEach(() => mock.api.mockReset());

it('deletes an app-installed engine after confirmation (#4490)', async () => {
  let installed = true;
  mock.api.mockImplementation(async (_path: string, init?: { method?: string }) => {
    if (init?.method === 'DELETE') {
      installed = false;
      return { status: 'uninstalled' };
    }
    return { installed, managed: installed, repair_available: false, job: null };
  });
  const onRemoved = vi.fn();
  renderInstall({ onRemoved });

  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.delete' }));
  // Nothing in repair-only mode offers an Install button for a healthy engine.
  expect(screen.queryByRole('button', { name: 'modelMaintenance.install' })).toBeNull();
  const dialog = await screen.findByRole('dialog');
  expect(
    within(dialog).getByText('modelMaintenance.engineDeleteConfirm:Sound effects'),
  ).toBeTruthy();
  fireEvent.click(within(dialog).getByRole('button', { name: 'modelMaintenance.delete' }));

  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/engines/sidecar/moss-soundeffect/install', {
      method: 'DELETE',
    }),
  );
  await waitFor(() => expect(onRemoved).toHaveBeenCalled());
});

it("never offers to delete a user's own clone", async () => {
  mock.api.mockResolvedValue({
    installed: true,
    managed: false,
    repair_available: false,
    job: null,
  });
  const { container } = renderInstall();
  await waitFor(() => expect(mock.api).toHaveBeenCalled());
  expect(screen.queryByRole('button', { name: 'modelMaintenance.delete' })).toBeNull();
  expect(container.textContent).toBe('');
});

it('shows why a delete failed', async () => {
  mock.api.mockImplementation(async (_path: string, init?: { method?: string }) => {
    if (init?.method === 'DELETE') throw new Error('files are in use');
    return { installed: true, managed: true, repair_available: false, job: null };
  });
  renderInstall();

  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.delete' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'modelMaintenance.delete' }));

  expect(await screen.findByText('modelMaintenance.engineDeleteFailed')).toBeTruthy();
  expect(screen.getByText(/files are in use/)).toBeTruthy();
});

it('keeps Delete for leftovers of an incomplete delete', async () => {
  mock.api.mockResolvedValue({
    installed: false,
    managed: true,
    repair_available: false,
    job: null,
  });
  renderInstall({ repairOnly: false });
  expect(await screen.findByRole('button', { name: 'modelMaintenance.delete' })).toBeTruthy();
});

it('sends one delete however often confirm is clicked', async () => {
  let finish: (value: unknown) => void = () => {};
  mock.api.mockImplementation((_path: string, init?: { method?: string }) =>
    init?.method === 'DELETE'
      ? new Promise((resolve) => (finish = resolve))
      : Promise.resolve({ installed: true, managed: true, repair_available: false, job: null }),
  );
  renderInstall();

  fireEvent.click(await screen.findByRole('button', { name: 'modelMaintenance.delete' }));
  const dialog = await screen.findByRole('dialog');
  const confirm = within(dialog).getByRole('button', { name: 'modelMaintenance.delete' });
  fireEvent.click(confirm);
  fireEvent.click(confirm);
  await waitFor(() => expect(confirm.hasAttribute('disabled')).toBe(true));
  finish({ status: 'uninstalled' });
  const deletes = mock.api.mock.calls.filter(([, init]) => init?.method === 'DELETE');
  expect(deletes).toHaveLength(1);
});

it('disables Repair while a delete is pending', async () => {
  let finish: (value: unknown) => void = () => {};
  mock.api.mockImplementation((_path: string, init?: { method?: string }) =>
    init?.method === 'DELETE'
      ? new Promise((resolve) => (finish = resolve))
      : Promise.resolve({ installed: true, managed: true, repair_available: true, job: null }),
  );
  renderInstall();

  const repair = await screen.findByRole('button', { name: 'modelMaintenance.repair' });
  expect(repair.hasAttribute('disabled')).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.delete' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'modelMaintenance.delete' }));
  await waitFor(() => expect(repair.hasAttribute('disabled')).toBe(true));
  fireEvent.click(repair);
  expect(mock.api.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
  finish({ status: 'uninstalled' });
});

it('shows the disk shortfall and storage action without exposing paths', async () => {
  mock.api.mockResolvedValue({
    installed: false,
    job: {
      state: 'failed',
      steps: [],
      error: 'Not enough disk space at /private/path',
      disk_space: { required: 18 * 2 ** 30, free: Math.ceil(12.9 * 2 ** 30) },
    },
  });
  renderInstall({ repairOnly: false });
  const alert = await screen.findByRole('alert');
  expect(alert.textContent).toContain('5.1 GiB');
  expect(alert.textContent).toContain('failureAction.storage');
  expect(alert.textContent).not.toContain('/private/path');
  expect(screen.getByRole('button', { name: 'common.retry' })).toBeTruthy();
});
