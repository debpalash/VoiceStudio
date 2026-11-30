import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({
  navigate: vi.fn(),
  dubs: [] as unknown[],
  longform: {
    active: null as string | null,
    drafts: { stories: { projectId: null }, audiobook: { projectId: 'b2' } },
  },
  dub: { project: null as { id: string } | null, phase: 'idle', recovery: null, instruct: '' },
  openDub: vi.fn(() => true),
  detach: vi.fn(),
  readProject:
    vi.fn<
      (path: string, options?: { signal?: AbortSignal; method?: string }) => Promise<unknown>
    >(),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => state.navigate,
  Link: ({ children, to }: { children: unknown; to: string }) => (
    <a href={to}>{children as never}</a>
  ),
}));
vi.mock('@/lib/api/client', () => ({
  apiJson: async (path: string, options?: { signal?: AbortSignal; method?: string }) =>
    path === '/projects' ? state.dubs : state.readProject(path, options),
  describeError: (error: unknown) => String(error),
}));
vi.mock('../longform/longform-session', () => ({
  useLongformSession: () => state.longform,
  longformSession: {
    get state() {
      return state.longform;
    },
  },
}));
vi.mock('./dub-session', () => ({
  useDubSession: () => state.dub,
  dubSession: {
    get state() {
      return state.dub;
    },
  },
  openDubProject: state.openDub,
  detachDubProject: state.detach,
}));
import { DubProjects } from './dub-projects';
import { dubInputSelection, setDubInputSelection } from './dub-input-selection';

const renderList = (onOpened?: () => void) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const content = (active: boolean) => (
    <QueryClientProvider client={client}>
      <DubProjects active={active} onOpened={onOpened} />
    </QueryClientProvider>
  );
  const view = render(content(true));
  return { ...view, setActive: (active: boolean) => view.rerender(content(active)) };
};

async function confirmProject(name: RegExp) {
  fireEvent.click(await screen.findByRole('button', { name: new RegExp('^' + name.source) }));
  fireEvent.click(screen.getByRole('button', { name: 'common.confirm' }));
}

beforeEach(() => {
  state.navigate.mockReset();
  state.detach.mockReset();
  state.openDub.mockReset().mockReturnValue(true);
  state.readProject
    .mockReset()
    .mockImplementation(async (path) =>
      state.dubs.find((p) => path.endsWith((p as { id: string }).id)),
    );
  state.longform.active = null;
  state.dub = { project: { id: 'd2' }, phase: 'idle', recovery: null, instruct: '' };
  state.dubs = [
    { id: 'd1', name: 'Launch video', updated_at: 1_700_000_000 },
    { id: 'd2', name: 'Podcast intro', updated_at: 1_700_000_100 },
  ];
});
afterEach(cleanup);

it('lists dub projects newest first and marks the one that is open', async () => {
  renderList();
  const open = await screen.findByRole('button', { name: /^Podcast intro/ });
  expect(open).toHaveAttribute('aria-current', 'true');
  const names = screen.getAllByRole('button').map((b) => b.textContent ?? '');
  expect(names[0]).toContain('Podcast intro');
  expect(screen.getByRole('link')).toHaveAttribute('href', '/projects');
});

it('opens a dub project into the Dub workspace', async () => {
  renderList();
  await confirmProject(/Launch video/);
  await waitFor(() => expect(state.navigate).toHaveBeenCalledWith({ to: '/dub' }));
  expect(state.openDub).toHaveBeenCalled();
});

it('waits while dubbing work is running', async () => {
  state.dub = { project: null, phase: 'dubbing', recovery: null, instruct: '' };
  renderList();
  expect(await screen.findByRole('button', { name: /^Launch video/ })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'common.delete Launch video' })).toBeDisabled();
  expect(state.readProject).not.toHaveBeenCalled();
});

it('shows the empty state when there are no dub projects yet', async () => {
  state.dubs = [];
  renderList();
  expect(await screen.findByText('projects.empty')).toBeVisible();
});

it('asks before replacing a draft and leaves it unchanged when cancelled', async () => {
  renderList();
  fireEvent.click(await screen.findByRole('button', { name: /^Launch video/ }));
  expect(await screen.findByText('projectActions.open')).toBeVisible();
  expect(state.readProject).not.toHaveBeenCalled();
  expect(state.openDub).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
  expect(screen.queryByText('projectActions.open')).toBeNull();
  expect(state.openDub).not.toHaveBeenCalled();
  expect(state.navigate).not.toHaveBeenCalled();
});

it('updates the discard warning if a subtitle file is staged with confirmation open', async () => {
  const prior = dubInputSelection.state;
  try {
    renderList();
    fireEvent.click(await screen.findByRole('button', { name: /^Launch video/ }));
    expect(screen.getByText('projectActions.open')).toBeVisible();
    act(() => setDubInputSelection({ captions: new File(['1'], 'incoming.srt') }));
    expect(await screen.findByText('projectActions.open_discard_inputs')).toBeVisible();
  } finally {
    act(() => dubInputSelection.setState(() => prior));
  }
});

function pauseProjectRead() {
  let resolve!: (value: unknown) => void;
  state.readProject.mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  return resolve;
}

it('waits for one project to open before accepting another selection', async () => {
  const resolve = pauseProjectRead();
  renderList();
  await confirmProject(/Launch video/);
  const other = screen.getByRole('button', { name: /^Podcast intro/ });
  expect(other).toBeDisabled();
  fireEvent.click(other);
  await act(async () => resolve(state.dubs[0]));
  await waitFor(() => expect(state.navigate).toHaveBeenCalledTimes(1));
  expect(state.readProject).toHaveBeenCalledTimes(1);
  expect(state.openDub).toHaveBeenCalledWith(state.dubs[0]);
});

it('does not open or navigate after leaving the projects pane during a load', async () => {
  const resolve = pauseProjectRead();
  const view = renderList();
  await confirmProject(/Launch video/);
  view.unmount();
  await act(async () => resolve(state.dubs[0]));
  expect(state.openDub).not.toHaveBeenCalled();
  expect(state.navigate).not.toHaveBeenCalled();
});

it('cancels a load when its tab hides, even if the user returns before it finishes', async () => {
  const resolve = pauseProjectRead();
  const view = renderList();
  await confirmProject(/Launch video/);
  view.setActive(false);
  view.setActive(true);
  await act(async () => resolve(state.dubs[0]));
  expect(state.openDub).not.toHaveBeenCalled();
  expect(state.navigate).not.toHaveBeenCalled();
});

it('reports a committed open even when the new project closes the pane', async () => {
  let finishNavigation!: () => void;
  state.navigate.mockReturnValueOnce(new Promise<void>((resolve) => { finishNavigation = resolve; }));
  const onOpened = vi.fn();
  const view = renderList(onOpened);
  await confirmProject(/Launch video/);
  await waitFor(() => expect(state.navigate).toHaveBeenCalled());
  expect(onOpened).toHaveBeenCalledTimes(1);
  view.setActive(false);
  view.setActive(true);
  await act(async () => finishNavigation());
  expect(onOpened).toHaveBeenCalledTimes(1);
});

it('rechecks active work after a pending project read', async () => {
  const resolve = pauseProjectRead();
  renderList();
  await confirmProject(/Launch video/);
  state.longform = { ...state.longform, active: 'render' };
  await act(async () => resolve(state.dubs[0]));
  expect(await screen.findByRole('alert')).toHaveTextContent('sidebarTools.wait');
  expect(state.openDub).not.toHaveBeenCalled();
  expect(state.navigate).not.toHaveBeenCalled();
});

it('requires a fresh confirmation if the working draft changes during a load', async () => {
  const resolve = pauseProjectRead();
  renderList();
  await confirmProject(/Launch video/);
  state.dub = { ...state.dub, instruct: 'Keep these new directions' };
  await act(async () => resolve(state.dubs[0]));
  expect(state.openDub).not.toHaveBeenCalled();
  expect(state.navigate).not.toHaveBeenCalled();
  expect(await screen.findByRole('alert')).toHaveTextContent('projects.draft_changed');
  expect(screen.getByRole('button', { name: 'common.confirm' })).toBeEnabled();
  state.readProject.mockResolvedValueOnce(state.dubs[0]);
  fireEvent.click(screen.getByRole('button', { name: 'common.confirm' }));
  await waitFor(() => expect(state.navigate).toHaveBeenCalledWith({ to: '/dub' }));
});

it('keeps new input files when they were staged during a project load', async () => {
  const prior = dubInputSelection.state;
  try {
    const resolve = pauseProjectRead();
    const captions = new File(['captions'], 'new.srt');
    renderList();
    await confirmProject(/Launch video/);
    setDubInputSelection({ captions });
    await act(async () => resolve(state.dubs[0]));
    expect(await screen.findByRole('alert')).toHaveTextContent('projects.draft_changed');
    expect(state.openDub).not.toHaveBeenCalled();
    expect(dubInputSelection.state.captions).toBe(captions);
  } finally {
    dubInputSelection.setState(() => prior);
  }
});

it('localizes the error when dubbing work starts during a project load', async () => {
  state.openDub.mockReturnValue(false);
  renderList();
  await confirmProject(/Launch video/);
  expect(await screen.findByRole('alert')).toHaveTextContent('sidebarTools.wait');
  expect(state.navigate).not.toHaveBeenCalled();
});

it('requires confirmation to delete and keeps the working draft detached from the deleted saved record', async () => {
  renderList();
  fireEvent.click(await screen.findByRole('button', { name: 'common.delete Podcast intro' }));
  expect(state.readProject).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
  expect(state.detach).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'common.delete Podcast intro' }));
  state.readProject.mockImplementation(async (path, options) => {
    expect(path).toBe('/projects/d2');
    expect(options).toMatchObject({ method: 'DELETE' });
    state.dubs = state.dubs.filter((p) => (p as { id: string }).id !== 'd2');
    return { deleted: 'd2' };
  });
  fireEvent.click(screen.getByRole('button', { name: 'common.delete' }));
  await waitFor(() => expect(state.detach).toHaveBeenCalledWith('d2'));
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Podcast intro/ })).toBeNull());
});

it('closes the delete dialog when a request fails after the pane went inactive', async () => {
  const view = renderList();
  fireEvent.click(await screen.findByRole('button', { name: 'common.delete Podcast intro' }));
  let fail: (reason: Error) => void = () => {};
  state.readProject.mockImplementation(
    () => new Promise((_resolve, reject) => (fail = reject)),
  );
  fireEvent.click(screen.getByRole('button', { name: 'common.delete' }));
  view.setActive(false);
  await act(async () => fail(new Error('offline')));
  view.setActive(true);
  expect(screen.queryByRole('button', { name: 'common.cancel' })).toBeNull();
  expect(state.detach).not.toHaveBeenCalled();
});
