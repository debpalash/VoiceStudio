import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { toast } from 'sonner';
import { beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  apiJson: vi.fn(),
  apiFetch: vi.fn(),
  history: [] as any[],
  historyQuery: {} as Record<string, unknown>,
  profiles: [] as any[],
  blocker: null as string | null,
  toast: vi.fn(),
  generateDesign: vi.fn(),
  designBlockerFor: vi.fn(),
}));
const voice = vi.hoisted(() => ({
  id: 'story/teller',
  name: 'Storyteller',
  facets: {},
  attrs: {},
  instruct: 'female',
  language: 'English',
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    i18n: { language: 'en' },
    t: (key: string, options?: any) => (options?.term ? `${key}: ${options.term}` : key),
  }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, ...props }: any) => (
    <a href={to} {...props}>
      {children}
    </a>
  ),
}));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: mocks.toast }) }));
vi.mock('@/hooks/use-history', () => ({ useHistory: () => ({ data: mocks.history, ...mocks.historyQuery }) }));
vi.mock('@/hooks/use-profiles', () => ({ useProfiles: () => ({ data: mocks.profiles }) }));
vi.mock('@/components/save-audio-button', () => ({ SaveAudioButton: () => null }));
vi.mock('@/components/audio-preview-button', () => ({
  AudioPreviewButton: ({ onInteract, onFallback }: any) => (
    <button type="button" onClick={() => onInteract(false)} onDoubleClick={onFallback}>
      preview
    </button>
  ),
}));
vi.mock('@/lib/api/client', () => ({
  apiFetch: mocks.apiFetch,
  ApiError: class extends Error {
    constructor(
      public status: number,
      message: string,
      public payload: unknown,
    ) {
      super(message);
    }
  },
  apiJson: mocks.apiJson,
  apiPath: (path: string) => path,
  audioUrl: (path: string) => path,
  audioMp3Url: () => undefined,
  describeError: (error: Error) => error.message,
}));
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({ activeTts: null }) }));
vi.mock('@/hooks/use-generate', () => ({
  useGenerateClone: () => ({
    isGenerating: false,
    designBlocker: mocks.blocker,
    designBlockerFor: mocks.designBlockerFor,
    generateDesign: mocks.generateDesign,
  }),
}));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: any) => <header>{children}</header>,
}));
vi.mock('@/components/pipeline-failure', () => ({
  PipelineFailure: ({ fallback, action }: any) => (
    <div role="alert">
      {fallback}
      {action}
    </div>
  ),
}));
vi.mock('@/features/clone/output-panel', () => ({ OutputPanel: () => null }));
vi.mock('@/features/design/design-composer', () => ({
  DesignComposer: ({ ready, onSynthesize }: any) => (
    <button type="button" disabled={!ready} onClick={onSynthesize}>
      synthesize
    </button>
  ),
}));
import { SpeechPage } from './speech-page';
import { speechDraft } from './speech-draft';
import { ApiError } from '@/lib/api/client';

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SpeechPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  mocks.history = [];
  mocks.historyQuery = {};
  mocks.profiles = [];
  mocks.blocker = null;
  mocks.designBlockerFor.mockReturnValue(null);
  speechDraft.setState(() => ({ text: '', voice: null }));
  mocks.apiJson.mockImplementation(async (path: string) => {
    if (path === '/archetypes/categories') return [];
    if (path === '/archetypes/story%2Fteller') return voice;
    if (path.endsWith('/use')) return { profile_id: 'p1' };
    if (path === '/profiles') return [{ id: 'p1', name: 'Storyteller', kind: 'design' }];
    return { total: 1, limit: 60, offset: 0, items: [voice] };
  });
});

it('speaks the script with the chosen gallery voice, saving it only on generate', async () => {
  open();
  const generate = screen.getByRole('button', { name: 'synthesize' });
  fireEvent.click(await screen.findByRole('button', { name: 'Storyteller' }));
  expect(generate).toBeDisabled();
  fireEvent.change(screen.getByLabelText('clone.text_label'), { target: { value: 'Hello' } });
  expect(mocks.apiJson.mock.calls.some(([path]) => path.endsWith('/use'))).toBe(false);
  fireEvent.click(generate);
  fireEvent.click(generate);
  await waitFor(() =>
    expect(mocks.generateDesign).toHaveBeenCalledWith({
      text: 'Hello',
      instruct: '',
      profileId: 'p1',
    }),
  );
  expect(mocks.generateDesign).toHaveBeenCalledTimes(1);
  expect(mocks.apiJson).toHaveBeenCalledWith(
    '/archetypes/story%2Fteller/use',
    expect.objectContaining({ method: 'POST' }),
  );
});

it('generates with Ctrl+Enter and keeps the draft between visits', async () => {
  speechDraft.setState(() => ({ text: 'Kept', voice: voice as any }));
  const { unmount } = open();
  fireEvent.keyDown(screen.getByLabelText('clone.text_label'), { key: 'Enter', ctrlKey: true });
  await waitFor(() => expect(mocks.generateDesign).toHaveBeenCalledTimes(1));
  unmount();
  open();
  expect(screen.getByLabelText('clone.text_label')).toHaveValue('Kept');
});

it('explains a voice the engine cannot speak instead of doing nothing', async () => {
  mocks.designBlockerFor.mockReturnValue('cloning');
  speechDraft.setState(() => ({ text: 'Hi', voice: voice as any }));
  open();
  fireEvent.click(screen.getByRole('button', { name: 'synthesize' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'designWorkspace.engine_cannot_reuse_sample',
  );
  expect(mocks.generateDesign).not.toHaveBeenCalled();
});

it('filters voices by their characteristics and clears one at a time', async () => {
  open();
  await screen.findByRole('button', { name: 'Storyteller' });
  const last = () => new URLSearchParams(mocks.apiJson.mock.calls.at(-1)![0].split('?')[1]);
  fireEvent.click(screen.getByRole('button', { name: 'gallery.filters' }));
  fireEvent.click(await screen.findByRole('button', { name: 'clone.opt_female' }));
  fireEvent.click(screen.getByRole('button', { name: 'clone.opt_low_pitch' }));
  fireEvent.click(screen.getByRole('button', { name: 'clone.opt_british_accent' }));
  await waitFor(() =>
    expect(Object.fromEntries(last())).toMatchObject({
      gender: 'female',
      pitch: 'low pitch',
      accent: 'british accent',
    }),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'common.remove: clone.opt_low_pitch', hidden: true }),
  );
  await waitFor(() => expect(last().has('pitch')).toBe(false));
  expect(last().get('gender')).toBe('female');
});

it('asks for the clip through the API client so a missing licence opens its dialog', async () => {
  const payload = {
    detail: { code: 'model_licence_required', models: [{ repo_id: 'm', fingerprint: 'f' }] },
  };
  mocks.apiFetch.mockRejectedValueOnce(new ApiError(403, 'licence', payload as any));
  open();
  const preview = await screen.findByRole('button', { name: 'preview' });
  fireEvent.click(preview);
  await waitFor(() =>
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/archetypes/story%2Fteller/preview',
      expect.anything(),
    ),
  );
  await waitFor(() => expect(mocks.toast).not.toHaveBeenCalled());
  mocks.apiFetch.mockRejectedValueOnce(new ApiError(503, 'Engine is busy', null));
  await new Promise((done) => setTimeout(done));
  fireEvent.click(screen.getByRole('button', { name: 'preview' }));
  await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith('Engine is busy'));
});

it('says what Synthesize is waiting for, then names the voice', async () => {
  open();
  const hint = (name: string) =>
    screen.getAllByRole('status').some((node) => node.textContent === name);
  expect(hint('cloneFlow.choose_voice')).toBe(true);
  fireEvent.click(await screen.findByRole('button', { name: 'Storyteller' }));
  expect(hint('tts_errors.enter_text')).toBe(true);
  fireEvent.change(screen.getByLabelText('clone.text_label'), { target: { value: 'Hi' } });
  expect(hint('Storyteller')).toBe(true);
});

it('stars a voice in the shared Gallery favorites and lists it', async () => {
  open();
  fireEvent.click(await screen.findByRole('button', { name: 'gallery.favorites' }));
  expect(screen.getByText('gallery.empty_favorites')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'nav.gallery' }));
  fireEvent.click(await screen.findByRole('button', { name: 'gallery.favorite: Storyteller' }));
  expect(localStorage.getItem('voicestudio.gallery.favorites.v1')).toBe('["story/teller"]');
  fireEvent.click(screen.getByRole('button', { name: 'gallery.favorites' }));
  expect(await screen.findByRole('button', { name: 'Storyteller' })).toBeInTheDocument();
});

it('lists only gallery takes, reuses a script and offers their voices as recent', async () => {
  const take = { mode: 'design', audio_path: 'a.wav', duration_seconds: 2, created_at: 1 };
  mocks.profiles = [
    { id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' },
    { id: 'p2', name: 'My design', personality: null },
  ];
  mocks.history = [
    { ...take, id: '1', text: 'From the gallery', profile_id: 'p1' },
    { ...take, id: '2', text: 'From my design', profile_id: 'p2' },
  ];
  open();
  expect(screen.getByText('From the gallery')).toBeInTheDocument();
  expect(screen.queryByText('From my design')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'clone.history_reuse' }));
  await waitFor(() =>
    expect(screen.getByLabelText('clone.text_label')).toHaveValue('From the gallery'),
  );
  fireEvent.click(screen.getByRole('button', { name: 'languagePicker.recent' }));
  await waitFor(() =>
    expect(mocks.apiJson).toHaveBeenCalledWith('/archetypes/story%2Fteller', expect.anything()),
  );
  expect(await screen.findByRole('button', { name: 'Storyteller' })).toBeInTheDocument();
});

it('offers undo away from Synthesize when a reused script replaces a draft', async () => {
  mocks.profiles = [{ id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' }];
  mocks.history = [
    {
      id: '1',
      mode: 'design',
      audio_path: 'a.wav',
      duration_seconds: 2,
      created_at: 1,
      text: 'From the gallery',
      profile_id: 'p1',
    },
  ];
  open();
  const script = screen.getByLabelText('clone.text_label');
  fireEvent.change(script, { target: { value: 'My draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'clone.history_reuse' }));
  await waitFor(() => expect(script).toHaveValue('From the gallery'));
  expect(toast).toHaveBeenCalledWith(
    'scriptEdit.replaced',
    expect.objectContaining({ position: 'top-right' }),
  );
  const { action } = vi.mocked(toast).mock.lastCall![1] as any;
  act(() => action.onClick());
  expect(script).toHaveValue('My draft');
});

it('speaks a previously saved gallery sample with a ready clone-only engine', async () => {
  mocks.blocker = 'design';
  mocks.profiles = [
    {
      id: 'p1',
      name: 'Storyteller',
      personality: 'archetype:story/teller',
      ref_audio_path: 'sample.wav',
    },
  ];
  speechDraft.setState(() => ({ text: 'Hello', voice: voice as any }));
  open();
  fireEvent.click(screen.getByRole('button', { name: 'synthesize' }));
  await waitFor(() => expect(mocks.generateDesign).toHaveBeenCalledTimes(1));
});
it('respects latest request when earlier history fetch finishes late', async () => {
  const take = {
    profile_id: 'p1',
    mode: 'design',
    audio_path: 'a.wav',
    duration_seconds: 2,
    created_at: 1,
  };
  mocks.profiles = [{ id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' }];
  mocks.history = [
    { ...take, id: '1', text: 'Old', text_truncated: true },
    { ...take, id: '2', text: 'New' },
  ];
  let resolveTake!: (result: { text: string }) => void;
  const other = mocks.apiJson.getMockImplementation();
  mocks.apiJson.mockImplementation((path: string) =>
    path === '/history/1'
      ? new Promise((resolve) => {
          resolveTake = resolve;
        })
      : other!(path),
  );
  open();
  const buttons = screen.getAllByRole('button', { name: 'clone.history_reuse' });
  fireEvent.click(buttons[0]);
  fireEvent.click(buttons[1]);
  await waitFor(() => expect(screen.getByLabelText('clone.text_label')).toHaveValue('New'));
  await act(async () => resolveTake({ text: 'Old and long' }));
  expect(screen.getByLabelText('clone.text_label')).toHaveValue('New');
});

it('explains a take whose full script cannot be loaded', async () => {
  mocks.profiles = [{ id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' }];
  mocks.history = [
    {
      id: '4',
      mode: 'design',
      profile_id: 'p1',
      text: 'Old',
      text_truncated: true,
      audio_path: 'a.wav',
      created_at: 1,
    },
  ];
  const other = mocks.apiJson.getMockImplementation()!;
  mocks.apiJson.mockImplementation(async (path: string) => {
    if (path === '/history/4') throw new Error('That take no longer exists.');
    return other(path);
  });
  open();
  fireEvent.click(screen.getByRole('button', { name: 'clone.history_reuse' }));
  await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith('clone.history_full_text_failed'));
});

it('offers Retry when the history behind Recent cannot be loaded', async () => {
  const refetch = vi.fn();
  mocks.historyQuery = { data: undefined, isError: true, error: new Error('offline'), refetch };
  open();
  fireEvent.click(screen.getByRole('button', { name: 'languagePicker.recent' }));
  fireEvent.click(await screen.findByRole('button', { name: 'common.retry' }));
  expect(refetch).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('common.empty')).toBeNull();
});

it('keeps typed edits when an earlier history request resolves', async () => {
  mocks.profiles = [{ id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' }];
  mocks.history = [
    {
      id: '3',
      mode: 'design',
      profile_id: 'p1',
      text: 'Old',
      text_truncated: true,
      audio_path: 'a.wav',
      created_at: 1,
    },
  ];
  const other = mocks.apiJson.getMockImplementation()!;
  let finish!: (result: { text: string }) => void;
  mocks.apiJson.mockImplementation((path: string) =>
    path === '/history/3'
      ? new Promise((resolve) => {
          finish = resolve;
        })
      : other(path),
  );
  open();
  fireEvent.click(screen.getByRole('button', { name: 'clone.history_reuse' }));
  const script = screen.getByLabelText('clone.text_label');
  fireEvent.change(script, { target: { value: 'My edit' } });
  await act(async () => finish({ text: 'Earlier script' }));
  expect(script).toHaveValue('My edit');
});

it('checks the local fallback for a licence when the gallery preview fails', async () => {
  const payload = {
    detail: { code: 'model_licence_required', models: [{ repo_id: 'm', fingerprint: 'f' }] },
  };
  mocks.apiFetch.mockRejectedValueOnce(new ApiError(403, 'licence', payload));
  open();
  fireEvent.doubleClick(await screen.findByRole('button', { name: 'preview' }));
  await waitFor(() =>
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/archetypes/story%2Fteller/preview?local=true',
      expect.anything(),
    ),
  );
  expect(mocks.toast).not.toHaveBeenCalled();
});

it('retries a failed recent voice lookup without discarding history', async () => {
  mocks.profiles = [{ id: 'p1', name: 'Storyteller', personality: 'archetype:story/teller' }];
  mocks.history = [
    {
      id: 't1',
      mode: 'design',
      profile_id: 'p1',
      text: 'My take',
      audio_path: 'a.wav',
      created_at: 1,
    },
  ];
  const original = mocks.apiJson.getMockImplementation()!;
  let fail = true;
  mocks.apiJson.mockImplementation(async (path: string) => {
    if (path === '/archetypes/story%2Fteller' && fail) throw new Error('Try again');
    return original(path);
  });
  open();
  fireEvent.click(screen.getByRole('button', { name: 'languagePicker.recent' }));
  const retry = await screen.findByRole('button', { name: 'common.retry' });
  expect(screen.getByText('My take')).toBeInTheDocument();
  fail = false;
  fireEvent.click(retry);
  expect(await screen.findByRole('button', { name: 'Storyteller' })).toBeInTheDocument();
});
