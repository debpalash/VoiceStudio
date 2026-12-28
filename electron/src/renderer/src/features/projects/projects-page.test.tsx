import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import '@/i18n';

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  remove: vi.fn(),
  detach: vi.fn(),
  open: vi.fn(() => true),
  edit: vi.fn(),
  replace: vi.fn(),
  active: false,
  drafts: { stories: { projectId: 'book' }, audiobook: { projectId: null } },
}));
vi.mock('@/components/workspace-sidebar', () => ({
  SecondarySidebar: ({ children }: any) => <aside>{children}</aside>,
}));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: any) => <header>{children}</header>,
}));
vi.mock('@/components/audio-preview-button', () => ({
  AudioPreviewButton: () => null,
}));
vi.mock('@/components/pipeline-failure', () => ({
  PipelineFailure: ({ fallback }: any) => <p role="alert">{fallback}</p>,
}));
vi.mock('@/components/profile-avatar', () => ({ ProfileAvatar: () => null }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, ...props }: any) => (
    <a href={to} {...props}>
      {children}
    </a>
  ),
  useNavigate: () => vi.fn(),
  useSearch: () => '',
  useLocation: () => undefined,
}));
vi.mock('@/hooks/use-profiles', () => ({
  useProfiles: () => ({ data: [] }),
  useDeleteProfile: () => ({ mutateAsync: vi.fn() }),
}));
vi.mock('@/hooks/use-history', () => ({ useHistory: () => ({ data: [] }) }));
vi.mock('@/lib/api/client', () => ({
  apiJson: mocks.api,
  apiPath: (p: string) => p,
  describeError: (e: Error) => e.message,
}));
vi.mock('../dub/dub-session', () => ({
  useDubSession: () => ({ phase: mocks.active ? 'generating' : 'idle' }),
  dubSession: { state: {} },
  detachDubProject: mocks.detach,
  attachDubProject: vi.fn(),
  openDubProject: mocks.open,
}));
vi.mock('../longform/longform-session', () => ({
  useLongformSession: () => ({ active: mocks.active }),
  longformSession: { state: { active: false, drafts: mocks.drafts } },
  blankLongformDraft: () => ({}),
  editLongform: mocks.edit,
  replaceLongformDraft: mocks.replace,
}));
vi.mock('../longform/project-library', () => ({
  projectLibrary: {
    list: async () => [
      {
        id: 'book',
        mode: 'stories',
        name: 'Saved story',
        updatedAt: 1,
        draft: { script: 'Saved script', lines: [] },
      },
    ],
    remove: mocks.remove,
    rename: vi.fn(),
  },
}));
import { longformSession } from '../longform/longform-session';
import { projectLibrary } from '../longform/project-library';
import { ProjectsPage } from './projects-page';

let exports: { id: string; filename: string; destination_path: string }[];
let dubs: { id: string; name: string }[];
let clients: QueryClient[] = [];
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mocks.active = false;
  (longformSession.state as unknown as { active: boolean }).active = false;
  exports = [
    {
      id: 'same',
      filename: 'Exported audio',
      destination_path: '/kept/audio.wav',
    },
  ];
  dubs = [{ id: 'same', name: 'Dub project' }];
  mocks.api.mockImplementation(async (path: string, options?: { method?: string }) => {
    if (options?.method === 'DELETE') {
      if (path === '/export/history/same') exports = [];
      if (path === '/projects/same') dubs = [];
      return {};
    }
    if (path === '/projects') return dubs;
    if (path === '/export/history') return exports;
    if (path === '/longform/jobs') return { jobs: [] };
    return {};
  });
});
afterEach(() => {
  cleanup();
  clients.forEach((c) => c.clear());
  clients = [];
});
async function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <ProjectsPage />
    </QueryClientProvider>,
  );
  await screen.findByRole('checkbox', { name: 'Select Dub project' });
}
const showFilter = (name: RegExp) => fireEvent.click(screen.getByRole('button', { name }));
function deletions() {
  return mocks.api.mock.calls.filter(([, options]) => options?.method === 'DELETE');
}

it('lists projects under All projects and keeps exports in their own list', async () => {
  await mount();
  expect(screen.getByRole('checkbox', { name: 'Select Saved story' })).toBeTruthy();
  expect(screen.queryByRole('checkbox', { name: 'Select Exported audio' })).toBeNull();
  expect(screen.getByRole('button', { name: /^All projects\s*2$/ })).toBeTruthy();
  expect(screen.getByText('Library')).toBeTruthy();
  expect(screen.getAllByText('Dubbing Projects')).toHaveLength(2);
  // The type label already names the kind; no "Stories Stories".
  expect(
    within(
      screen.getByRole('checkbox', { name: 'Select Saved story' }).closest('article')!,
    ).getAllByText('Stories'),
  ).toHaveLength(1);
  showFilter(/^Exports/);
  expect(await screen.findByRole('checkbox', { name: 'Select Exported audio' })).toBeTruthy();
  expect(screen.queryByRole('checkbox', { name: 'Select Dub project' })).toBeNull();
});

it('confirms single export deletion, supports cancellation, and refreshes the list', async () => {
  await mount();
  showFilter(/^Exports/);
  fireEvent.click(screen.getByRole('button', { name: 'Delete Exported audio' }));
  let dialog = screen.getByRole('dialog');
  expect(within(dialog).getByText(/Exported files.*kept/)).toBeTruthy();
  expect(deletions()).toHaveLength(0);
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  expect(deletions()).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Delete Exported audio' }));
  dialog = screen.getByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() =>
    expect(screen.queryByRole('checkbox', { name: 'Select Exported audio' })).toBeNull(),
  );
  expect(deletions().map(([path]) => path)).toEqual(['/export/history/same']);
  showFilter(/^All projects/);
  expect(screen.getByRole('checkbox', { name: 'Select Dub project' })).toBeTruthy();
});

it('leaves the current draft alone when a project load completes after leaving the library', async () => {
  await mount();
  const original = mocks.api.getMockImplementation()!;
  let complete!: (project: unknown) => void;
  let signal: AbortSignal | undefined;
  mocks.api.mockImplementation(async (path, options) => {
    if (path !== '/projects/same') return original(path, options);
    signal = options?.signal;
    return new Promise((resolve) => {
      complete = resolve;
    });
  });
  fireEvent.click(screen.getByRole('button', { name: 'Dub project' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await waitFor(() => expect(signal).toBeDefined());
  cleanup();
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    complete({ id: 'same', name: 'Dub project' });
  });
  expect(mocks.open).not.toHaveBeenCalled();
});

it('bulk deletion retains failures for retry and does not repeat successful deletes', async () => {
  await mount();
  const original = mocks.api.getMockImplementation()!;
  let fail = true;
  mocks.api.mockImplementation(async (...args) => {
    if (args[0] === '/projects/same' && args[1]?.method === 'DELETE' && fail)
      throw new Error('Disk unavailable');
    return original(...args);
  });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Dub project' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Saved story' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected (2)' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await screen.findByRole('alert');
  expect(screen.getByRole('alert').textContent).toContain('Disk unavailable');
  expect(within(screen.getByRole('dialog')).queryByText('Saved story')).toBeNull();
  fail = false;
  await waitFor(() =>
    expect(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Retry' }),
    ).not.toBeDisabled(),
  );
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(mocks.remove).toHaveBeenCalledTimes(1);
  expect(deletions().filter(([path]) => path === '/projects/same')).toHaveLength(2);
  expect(mocks.detach).toHaveBeenCalledTimes(1);
  expect(mocks.detach).toHaveBeenCalledWith('same');
});

it('clears hidden selections when searching and selects only visible rows', async () => {
  await mount();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Dub project' }));
  fireEvent.change(screen.getByRole('searchbox'), {
    target: { value: 'Saved' },
  });
  expect(screen.queryByRole('button', { name: /Delete selected/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Select visible' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected (1)' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(mocks.remove).toHaveBeenCalledWith('book');
  expect(deletions()).toHaveLength(0);
});

it('detaches deleted longform drafts and blocks deletion during generation', async () => {
  await mount();
  fireEvent.click(screen.getByRole('button', { name: 'Delete Saved story' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(mocks.edit).toHaveBeenCalledWith('stories', { projectId: null }));
  expect(mocks.remove).toHaveBeenCalledWith('book');
  cleanup();
  mocks.active = true;
  await mount();
  expect(screen.getByRole('button', { name: 'Delete Dub project' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Select visible' })).toBeDisabled();
});

it('shows a localized error when longform work starts before a rename applies', async () => {
  await mount();
  fireEvent.click(screen.getByRole('button', { name: 'Rename Saved story' }));
  (longformSession.state as unknown as { active: boolean }).active = true;
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Longform work is active. Try again when it finishes.',
  );
});

it('renaming a dub never issues a deletion', async () => {
  await mount();
  fireEvent.click(screen.getByRole('button', { name: /Rename Dub project/i }));
  fireEvent.change(screen.getByRole('textbox'), {
    target: { value: 'Renamed' },
  });
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
  await waitFor(() =>
    expect(mocks.api).toHaveBeenCalledWith('/projects/same', {
      method: 'PATCH',
      body: JSON.stringify({ name: 'Renamed' }),
    }),
  );
  expect(deletions()).toHaveLength(0);
});

it('the Enter that commits an IME composition does not submit a rename', async () => {
  await mount();
  fireEvent.click(screen.getByRole('button', { name: /Rename Dub project/i }));
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: 'Renamed' } });
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
  fireEvent.keyDown(input, { key: 'Enter', keyCode: 229 });
  expect(mocks.api.mock.calls.filter(([, options]) => options?.method === 'PATCH')).toHaveLength(0);
  expect(screen.getByRole('textbox')).toBe(input);
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() =>
    expect(mocks.api).toHaveBeenCalledWith('/projects/same', {
      method: 'PATCH',
      body: JSON.stringify({ name: 'Renamed' }),
    }),
  );
});

it('prevents duplicate submissions and cancellation while deletion is pending', async () => {
  await mount();
  const original = mocks.api.getMockImplementation()!;
  let finish!: () => void;
  const gate = new Promise<void>((resolve) => {
    finish = resolve;
  });
  mocks.api.mockImplementation(async (...args) => {
    if (args[1]?.method === 'DELETE') await gate;
    return original(...args);
  });
  fireEvent.click(screen.getByRole('button', { name: 'Delete Dub project' }));
  const dialog = screen.getByRole('dialog');
  const remove = within(dialog).getByRole('button', { name: 'Delete' });
  fireEvent.click(remove);
  fireEvent.click(remove);
  expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled();
  expect(deletions()).toHaveLength(1);
  finish();
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('opens a saved story through the explicit replacement boundary', async () => {
  await mount();
  fireEvent.click(screen.getByRole('button', { name: 'Saved story' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await waitFor(() =>
    expect(mocks.replace).toHaveBeenCalledWith(
      'stories',
      expect.objectContaining({ script: 'Saved script', projectId: 'book' }),
    ),
  );
  expect(mocks.edit).not.toHaveBeenCalled();
});

it('reports active longform work, not a missing project, when a render starts while opening', async () => {
  const list = vi.spyOn(projectLibrary, 'list').mockImplementation(async () => {
    (longformSession.state as unknown as { active: boolean }).active = true;
    return [
      { id: 'book', mode: 'stories', name: 'Saved story', updatedAt: 1, draft: { lines: [] } },
    ] as never;
  });
  await mount();
  fireEvent.click(screen.getByRole('button', { name: 'Saved story' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  expect((await screen.findByRole('alert')).textContent).toBe(
    'Longform work is active. Try again when it finishes.',
  );
  expect(mocks.replace).not.toHaveBeenCalled();
  list.mockRestore();
});

it('restores matching projects when clearing an empty search from the results pane', async () => {
  await mount();
  const search = screen.getByRole('searchbox');
  fireEvent.change(search, { target: { value: 'missing project' } });
  fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
  expect(search).toHaveValue('');
  expect(screen.getByRole('checkbox', { name: 'Select Saved story' })).toBeVisible();
});

it('links an empty transcripts library to its workspace', async () => {
  await mount();
  showFilter(/^Transcripts/);
  expect(screen.getByRole('link', { name: 'Transcribe' })).toHaveAttribute(
    'href',
    '/transcriptions',
  );
});

it('offers the three project workspaces only on the unfiltered overview', async () => {
  await mount();
  expect(screen.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
    '/dub',
    '/stories',
    '/audiobook',
  ]);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Dub project' } });
  expect(screen.queryByText('Start creating')).toBeNull();
  expect(screen.getByRole('button', { name: 'Dub project' })).toBeTruthy();
});

it('shows no project count for a list that has not arrived', async () => {
  const answered = mocks.api.getMockImplementation()!;
  mocks.api.mockImplementation((path: string, options?: { method?: string }) =>
    path === '/export/history' ? new Promise(() => {}) : answered(path, options),
  );
  await mount();
  // Exports are not projects, so they do not hold that total back.
  expect(screen.getByRole('button', { name: /^All projects\s*2$/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: /^Exports$/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: /^Dubbing Projects\s*1$/ })).toBeTruthy();
  // Nor does the heading call an unanswered list empty.
  fireEvent.click(screen.getByRole('button', { name: /^Exports$/ }));
  expect(screen.getByRole('heading', { level: 2, name: /^Exports$/ })).toBeTruthy();
});
