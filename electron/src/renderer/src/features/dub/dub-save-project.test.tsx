import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const state = vi.hoisted(() => ({
  dub: {
    jobId: 'job' as string | null,
    filename: 'take.wav',
    project: null as null | { id: string; name: string },
    phase: 'editing',
    recovery: null,
  },
  api: vi.fn(async () => ({ id: 'saved' })),
  attach: vi.fn(),
  longform: { active: null as string | null },
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/lib/api/client', () => ({ apiJson: state.api, describeError: String }));
vi.mock('../longform/longform-session', () => ({
  useLongformSession: () => ({ active: null }),
  longformSession: {
    get state() {
      return state.longform;
    },
  },
}));
vi.mock('../projects/project-format', () => ({
  projectPayload: (_session: unknown, name: string) => ({ name }),
}));
vi.mock('./dub-session', () => ({
  useDubSession: () => state.dub,
  dubSession: {
    get state() {
      return state.dub;
    },
  },
  attachDubProject: state.attach,
}));
import { DubSaveProject } from './dub-save-project';

afterEach(cleanup);

const mount = (onSaved?: () => void) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DubSaveProject onSaved={onSaved} />
    </QueryClientProvider>,
  );

it('saves the open dub as a project from the Dubbing page', async () => {
  mount();
  const name = screen.getByLabelText('sidebar.save_project');
  expect(name).toHaveValue('take.wav');
  fireEvent.change(name, { target: { value: 'Interview' } });
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  await waitFor(() =>
    expect(state.api).toHaveBeenCalledWith('/projects', {
      method: 'POST',
      body: JSON.stringify({ name: 'Interview' }),
    }),
  );
  expect(state.attach).toHaveBeenCalledWith(state.dub, { name: 'Interview', id: 'saved' });
  expect(await screen.findByRole('status')).toHaveTextContent('app.toast_project_saved');
});

it('stays out of the way until there is a dub to save', () => {
  state.dub.jobId = null;
  const { container } = mount();
  expect(container).toBeEmptyDOMElement();
  state.dub.jobId = 'job';
});

it('keeps the editor open if the draft changes before save-and-start finishes', async () => {
  let finish!: (value: { id: string }) => void;
  state.api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const leave = vi.fn();
  mount(leave);
  fireEvent.click(screen.getByRole('button', { name: 'projectActions.save_new' }));
  const original = state.dub;
  try {
    state.dub = { ...original, filename: 'changed.wav' };
    finish({ id: 'saved' });
    expect(await screen.findByRole('status')).toHaveTextContent('projectActions.saved_snapshot');
    expect(leave).not.toHaveBeenCalled();
  } finally {
    state.dub = original;
  }
});

it('finishes a pending save after navigation without resetting the draft', async () => {
  let finish!: (value: { id: string }) => void;
  state.api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const startNew = vi.fn();
  const { unmount } = mount(startNew);
  fireEvent.click(screen.getByRole('button', { name: 'projectActions.save_new' }));
  unmount();
  await act(async () => finish({ id: 'saved-after-navigation' }));
  expect(state.attach).toHaveBeenCalledWith(state.dub, {
    id: 'saved-after-navigation',
    name: state.dub.filename,
  });
  expect(startNew).not.toHaveBeenCalled();
  mount();
  expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled();
});

it('serializes regular saves and save-and-start across two mounted forms', async () => {
  const original = state.dub;
  state.dub = { ...original, project: { id: 'saved', name: 'Interview' } };
  state.api.mockClear();
  let finish!: (value: { id: string }) => void;
  state.api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  try {
    mount();
    mount(vi.fn());
    const saveAndStart = screen.getByRole('button', { name: 'projectActions.save_new' });
    fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
    expect(saveAndStart).toBeDisabled();
    fireEvent.submit(saveAndStart.closest('form')!);
    expect(state.api).toHaveBeenCalledTimes(1);
  } finally {
    if (finish) await act(async () => finish({ id: 'saved' }));
    state.dub = original;
  }
  expect(screen.getByRole('button', { name: 'projectActions.save_new' })).toBeEnabled();
});

it('does not start a new project if longform work began during the save', async () => {
  let finish!: (value: { id: string }) => void;
  state.api.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const startNew = vi.fn();
  mount(startNew);
  fireEvent.click(screen.getByRole('button', { name: 'projectActions.save_new' }));
  state.longform.active = 'job';
  try {
    await act(async () => finish({ id: 'saved' }));
    expect(state.attach).toHaveBeenCalled();
    expect(startNew).not.toHaveBeenCalled();
  } finally {
    state.longform.active = null;
  }
});
