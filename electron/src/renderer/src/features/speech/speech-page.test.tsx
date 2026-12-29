import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  apiJson: vi.fn(),
  apiFetch: vi.fn(),
  history: [] as any[],
  profiles: [] as any[],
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
vi.mock('@/hooks/use-history', () => ({ useHistory: () => ({ data: mocks.history }) }));
vi.mock('@/hooks/use-profiles', () => ({ useProfiles: () => ({ data: mocks.profiles }) }));
vi.mock('@/components/save-audio-button', () => ({ SaveAudioButton: () => null }));
vi.mock('@/components/audio-preview-button', () => ({
  AudioPreviewButton: ({ onInteract }: any) => (
    <button type="button" onClick={onInteract}>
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
    designBlocker: null,
    designBlockerFor: mocks.designBlockerFor,
    generateDesign: mocks.generateDesign,
  }),
}));
vi.mock('@/components/app-shell/workspace-header', () => ({
  WorkspaceHeader: ({ children }: any) => <header>{children}</header>,
}));
vi.mock('@/components/pipeline-failure', () => ({
  PipelineFailure: ({ fallback }: any) => <p role="alert">{fallback}</p>,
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
  mocks.profiles = [];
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
