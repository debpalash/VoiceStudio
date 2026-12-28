import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
const mock = vi.hoisted(() => ({
  api: vi.fn(),
  toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api }));
vi.mock('sonner', () => ({ toast: mock.toast }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, className }: { to: string; children: ReactNode; className?: string }) => (
    <a href={to} className={className}>
      {children}
    </a>
  ),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
import { ModelLibrary, PerformanceModelPacks, SystemRecommendations } from './model-library';
import { MODEL_LICENCE_ASK_EVENT, type ModelLicenceAsk } from './model-license-contract';
import { modelFamilies } from './model-family';
import { EngineFamilyList } from './model-list/engine-family-list';
import { DiarisationSettings } from './model-list/diarisation-list';
import { performancePackRepos } from './performance-model-packs';
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
it('prioritizes required and curated models across families, with optional downloads folded and explicit', async () => {
  const base = { size_gb: 1, installed: false, supported: true };
  mock.api.mockImplementation((path: string) =>
    Promise.resolve(
      path === '/models'
        ? {
            models: [
              { ...base, repo_id: 'optional', label: 'Optional', role: 'ASR' },
              {
                ...base,
                repo_id: 'recommended',
                label: 'Recommended',
                role: 'ASR',
                curated: true,
              },
              {
                ...base,
                repo_id: 'required',
                label: 'Required',
                role: 'TTS',
                required: true,
              },
              {
                ...base,
                repo_id: 'unsupported',
                label: 'Unsupported',
                role: 'TTS',
                required: true,
                supported: false,
              },
            ],
          }
        : { jobs: [] },
    ),
  );
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  render(
    <QueryClientProvider client={client}>
      <ModelLibrary />
    </QueryClientProvider>,
  );
  const required = await screen.findByText('Required');
  const recommended = screen.getByText('Recommended');
  expect(
    required.compareDocumentPosition(recommended) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.getByText('Optional')).not.toBeVisible();
  expect(screen.queryByText('Unsupported')).not.toBeInTheDocument();
  expect(mock.api.mock.calls.every(([path]) => path !== '/models/install')).toBe(true);
  fireEvent.click(
    within(screen.getByRole('group', { name: 'Required' })).getByRole('button', {
      name: 'modelMaintenance.download',
    }),
  );
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith(
      '/models/install',
      expect.objectContaining({
        body: JSON.stringify({ repo_id: 'required' }),
      }),
    ),
  );
  await waitFor(() =>
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ['performance-profile'],
    }),
  );
});

const makeBalancedCatalogue = (present: boolean) => [
  {
    repo_id: performancePackRepos.balanced[0],
    label: 'Studio synthesizer',
    role: 'TTS',
    size_gb: 2.1,
    installed: present,
    supported: true,
  },
  {
    repo_id: performancePackRepos.balanced[1],
    label: 'Rapid recognizer',
    role: 'ASR',
    size_gb: 1.4,
    installed: present,
    supported: true,
  },
  {
    repo_id: performancePackRepos.balanced[2],
    label: 'Pocket listener',
    role: 'ASR',
    dictation_id: 'pocket',
    size_gb: 0.3,
    installed: present,
    supported: true,
  },
  {
    repo_id: performancePackRepos.balanced[3],
    label: 'Desk listener',
    role: 'ASR',
    dictation_id: 'desk',
    size_gb: 0.8,
    installed: present,
    supported: true,
  },
];

const balancedProfile = {
  global: 'balanced',
  overrides: {},
  effective: {},
  families: [],
  implemented_families: [],
  targets: { tts: {} },
  selections: { tts: { engine: 'fixture-engine', model: null } },
};

function serveBalancedPack({ installed, freeGb }: { installed: boolean; freeGb: number }) {
  mock.api.mockImplementation((path: string) => {
    if (path === '/dictation/models') return Promise.resolve({ can_import: true });
    if (path === '/models')
      return Promise.resolve({
        models: makeBalancedCatalogue(installed),
        disk_free_gb: freeGb,
        disk_headroom_gb: 10,
      });
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/setup/recommendations')
      return Promise.resolve({ device: { label: 'Fixture workstation' } });
    if (path === '/api/settings/performance-profile') return Promise.resolve(balancedProfile);
    return Promise.resolve({});
  });
}

it('keeps distinct model names visible in the compact pack summary', async () => {
  serveBalancedPack({ installed: false, freeGb: 40 });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PerformanceModelPacks compact />
    </QueryClientProvider>,
  );
  const labels = makeBalancedCatalogue(false).map(({ label }) => label);
  expect(await screen.findByText(labels[0])).toBeVisible();
  expect(labels.slice(1).every((label) => screen.getByText(label))).toBe(true);
  expect(screen.getAllByText(/engineSidebar\.dictation/)).toHaveLength(2);
});

it('names the model when only one of the pack is left to install', async () => {
  serveBalancedPack({ installed: false, freeGb: 40 });
  const serve = mock.api.getMockImplementation()!;
  const [first, second] = makeBalancedCatalogue(false);
  let left = [first];
  mock.api.mockImplementation((path: string) =>
    path === '/models/install/status'
      ? Promise.resolve({
          jobs: left.map(({ repo_id }) => ({ repo_id, state: 'downloading', bytes_done: 1 })),
        })
      : serve(path),
  );
  const show = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <PerformanceModelPacks compact />
      </QueryClientProvider>,
    );
  const view = show();
  // Once in the list and once above the progress bar.
  await waitFor(() => expect(screen.getAllByText(first.label)).toHaveLength(2));
  expect(screen.queryByText(/models\.pack_installing/)).toBeNull();
  view.unmount();
  left = [first, second];
  show();
  expect(await screen.findByText(/models\.pack_installing/)).toBeInTheDocument();
});

it('lets an already installed pack be chosen even when the disk is nearly full', async () => {
  serveBalancedPack({ installed: true, freeGb: 0.2 });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PerformanceModelPacks />
    </QueryClientProvider>,
  );
  const choose = await screen.findByRole('button', { name: /models\.pack_use/ });
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(choose).toBeEnabled();
  fireEvent.click(choose);
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/api/settings/performance-profile', {
      method: 'PUT',
      body: JSON.stringify({ tier: 'balanced', family: null }),
    }),
  );
  expect(choose).toBeEnabled();
  expect(mock.api.mock.calls.some(([path]) => path === '/models/install')).toBe(false);
});

it('disables a pack that still needs downloads when reserve space is missing', async () => {
  serveBalancedPack({ installed: false, freeGb: 0.5 });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PerformanceModelPacks />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('models.pack_low_disk');
  const blockedAction = await screen.findByRole('button', { name: /models\.pack_install/ });
  fireEvent.click(blockedAction);
  expect(blockedAction).toBeDisabled();
  expect(mock.api).not.toHaveBeenCalledWith('/models/install', expect.anything());
});

describe('a pack with a model whose licence is not accepted', () => {
  const licence = {
    repo_id: performancePackRepos.balanced[0],
    license: 'CC-BY-NC-4.0',
    category: 'noncommercial',
    fingerprint: 'v1:a',
    required: true,
    accepted: false,
  };
  const downloads = () => mock.api.mock.calls.filter(([path]) => path === '/models/install');

  async function press(answer: 'yes' | 'no' | 'nobody', accepted = false) {
    serveBalancedPack({ installed: false, freeGb: 40 });
    const serve = mock.api.getMockImplementation()!;
    mock.api.mockImplementation((path: string) =>
      path === '/models'
        ? Promise.resolve({
            models: makeBalancedCatalogue(false).map((model, index) =>
              index ? model : { ...model, license_acceptance: { ...licence, accepted } },
            ),
            disk_free_gb: 40,
            disk_headroom_gb: 10,
          })
        : serve(path),
    );
    const asked: string[][] = [];
    const dialog = (event: Event) => {
      const ask = (event as CustomEvent<ModelLicenceAsk>).detail;
      event.preventDefault();
      // Nothing may be fetched while the question is open.
      expect(downloads()).toHaveLength(0);
      asked.push(ask.models.map((model) => model.repo_id));
      ask.answer(answer === 'yes');
    };
    if (answer !== 'nobody') window.addEventListener(MODEL_LICENCE_ASK_EVENT, dialog);
    try {
      render(
        <QueryClientProvider client={new QueryClient()}>
          <PerformanceModelPacks />
        </QueryClientProvider>,
      );
      const button = await screen.findByRole('button', { name: /models\.pack_install/ });
      fireEvent.click(button);
      await waitFor(() => expect(button).toBeEnabled());
    } finally {
      window.removeEventListener(MODEL_LICENCE_ASK_EVENT, dialog);
    }
    return asked;
  }

  it('asks first and downloads after a yes', async () => {
    expect(await press('yes')).toEqual([[licence.repo_id]]);
    expect(downloads()).toHaveLength(4);
  });

  it('downloads and changes nothing after a no', async () => {
    expect(await press('no')).toHaveLength(1);
    expect(downloads()).toHaveLength(0);
    expect(mock.api).not.toHaveBeenCalledWith(
      '/api/settings/performance-profile',
      expect.objectContaining({ method: 'PUT' }),
    );
  });

  it('does not ask again once accepted, and downloads when no dialog can ask', async () => {
    expect(await press('yes', true)).toEqual([]);
    expect(downloads()).toHaveLength(4);
    cleanup();
    vi.clearAllMocks();
    await press('nobody');
    expect(downloads()).toHaveLength(4);
  });
});

it('unloads a resident model before deleting its slash-separated repository', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'owner/model name',
            label: 'Installed model',
            role: 'TTS',
            size_gb: 2,
            installed: true,
            supported: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') {
      return Promise.resolve({
        models: [
          {
            id: 'sidecar:voice',
            checkpoint: 'owner/model name',
            unloadable: true,
          },
        ],
        count: 1,
      });
    }
    if (path === '/model/unload/sidecar%3Avoice') return Promise.resolve({ success: true });
    if (path === '/models/owner/model%20name') {
      return Promise.resolve({
        deleted: true,
        repo_id: 'owner/model name',
        freed_bytes: 10,
      });
    }
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="tts" />
    </QueryClientProvider>,
  );

  await screen.findByText('modelMaintenance.inMemory');
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.delete' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('modelMaintenance.deleteConfirm');
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.delete' }));

  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/models/owner/model%20name', {
      method: 'DELETE',
    }),
  );
  const unloadCall = mock.api.mock.calls.findIndex(
    ([path]) => path === '/model/unload/sidecar%3Avoice',
  );
  const deleteCall = mock.api.mock.calls.findIndex(
    ([path]) => path === '/models/owner/model%20name',
  );
  expect(unloadCall).toBeGreaterThan(-1);
  expect(deleteCall).toBeGreaterThan(unloadCall);
});

it('confirms reinstall, removes the old copy, then starts a fresh install', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'owner/model',
            label: 'Installed model',
            role: 'ASR',
            size_gb: 2,
            installed: true,
            supported: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="asr" />
    </QueryClientProvider>,
  );

  await screen.findByText('Installed model');
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.reinstall' }));
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.reinstall' }));

  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith(
      '/models/install',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ repo_id: 'owner/model' }),
      }),
    ),
  );
  const deleteCall = mock.api.mock.calls.findIndex(([path]) => path === '/models/owner/model');
  const installCall = mock.api.mock.calls.findIndex(([path]) => path === '/models/install');
  expect(deleteCall).toBeGreaterThan(-1);
  expect(installCall).toBeGreaterThan(deleteCall);
});

it('surfaces the backend routing verdict when selecting an ASR model from the catalogue', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'Systran/faster-whisper-large-v3',
            label: 'Whisper large-v3',
            role: 'ASR',
            size_gb: 2.9,
            installed: true,
            supported: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    if (path === '/engines') {
      return Promise.resolve({
        asr: {
          active: 'faster-whisper',
          active_model: 'another/model',
          backends: [{ id: 'faster-whisper', available: true }],
        },
      });
    }
    if (path === '/engines/select') {
      return Promise.resolve({
        active: 'faster-whisper',
        routing_status: 'cpu_fallback',
        routing_reason: 'CUDA runtime is unavailable',
      });
    }
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="asr" />
    </QueryClientProvider>,
  );

  await screen.findByText('Whisper large-v3');
  fireEvent.click(screen.getByRole('button', { name: 'modelSettings.select' }));

  await waitFor(() => expect(mock.toast.warning).toHaveBeenCalledWith('engines.selectCpuFallback'));
  expect(mock.toast.success).not.toHaveBeenCalled();
});

it('surfaces an interrupted cache as repairable and removable', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'owner/partial',
            label: 'Interrupted model',
            role: 'TTS',
            size_gb: 2,
            size_on_disk_bytes: 512 * 1024 * 1024,
            incomplete: true,
            installed: false,
            supported: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="tts" />
    </QueryClientProvider>,
  );

  await screen.findByText('modelMaintenance.incomplete');
  expect(screen.getByText('512.0 MB')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'modelMaintenance.repair' }));
  await waitFor(() => expect(mock.api).toHaveBeenCalledWith('/models/install', expect.anything()));
  expect(screen.getByRole('button', { name: 'modelMaintenance.delete' })).toBeInTheDocument();
});

it('keeps speaker diarisation models discoverable after setup', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'pyannote/speaker-diarization-3.1',
            label: 'Speaker diarisation',
            role: 'Diarisation',
            size_gb: 3.1,
            installed: false,
            supported: true,
          },
          {
            repo_id: 'owner/tts',
            label: 'Unrelated TTS',
            role: 'TTS',
            size_gb: 1,
            installed: false,
            supported: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  expect(modelFamilies).toContain('diarisation');
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DiarisationSettings />
    </QueryClientProvider>,
  );

  await screen.findByText('Speaker diarisation');
  expect(screen.queryByText('Unrelated TTS')).not.toBeInTheDocument();
});

it('reveals matching incompatible models while searching and folds them again on clear', async () => {
  const base = { role: 'TTS', size_gb: 1, installed: false };
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            ...base,
            repo_id: 'owner/compatible',
            label: 'Compatible model',
            note: 'Expressive narration',
            supported: true,
          },
          { ...base, repo_id: 'owner/second', label: 'Second model', supported: true },
          { ...base, repo_id: 'owner/third', label: 'Third model', supported: true },
          {
            ...base,
            repo_id: 'owner/apple-only',
            label: 'Apple-only model',
            note: 'MLX voices',
            supported: false,
          },
        ],
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="tts" />
    </QueryClientProvider>,
  );

  await screen.findByText('Compatible model');
  expect(screen.getByText('Apple-only model')).not.toBeVisible();
  fireEvent.change(screen.getByRole('searchbox', { name: 'modelSettings.searchModels' }), {
    target: { value: 'MLX' },
  });
  expect(screen.queryByText('Compatible model')).not.toBeInTheDocument();
  expect(screen.getByText('Apple-only model')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'common.clear' }));
  expect(screen.getByText('Apple-only model')).not.toBeVisible();
});

it('shows device recommendations and live aggregate download telemetry', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'owner/recommended',
            label: 'Fast local model',
            role: 'TTS',
            size_gb: 1,
            installed: false,
            supported: true,
            curated: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') {
      return Promise.resolve({
        jobs: [
          {
            repo_id: 'owner/recommended',
            state: 'downloading',
            bytes_done: 512 * 1024 * 1024,
            total_bytes: 1024 * 1024 * 1024,
            rate: 8 * 1024 * 1024,
            eta_seconds: 64,
            files_done: 2,
            files_total: 4,
          },
        ],
      });
    }
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="tts" />
    </QueryClientProvider>,
  );

  await screen.findByText('Fast local model');
  expect(screen.getByText('firstrun.chip_recommended')).toBeInTheDocument();
  expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
  // Bytes, speed and ETA come from the shared install progress (formatted
  // values are covered in model-install-progress.test.tsx).
  expect(screen.getByRole('status')).toHaveTextContent('modelInstall.downloadingPct');
  expect(
    screen.getByText('modelInstall.bytes · modelInstall.speed · modelInstall.eta'),
  ).toBeInTheDocument();
});

it('shows the device bundle, warns before exceeding disk space, and starts selected installs', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({ models: [], disk_free_gb: 2.5 });
    }
    if (path === '/setup/recommendations') {
      return Promise.resolve({
        device: { label: 'Windows x64 + CUDA' },
        models: [
          {
            repo_id: 'owner/required',
            label: 'Required voice',
            role: 'TTS',
            size_gb: 2.4,
            required: true,
            installed: false,
          },
          {
            repo_id: 'owner/optional',
            label: 'Fast transcription',
            role: 'ASR',
            size_gb: 1.6,
            required: false,
            installed: false,
          },
        ],
        download_gb_remaining: 4,
        total_gb: 4,
        all_installed: false,
      });
    }
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <SystemRecommendations />
    </QueryClientProvider>,
  );

  await screen.findByText('Required voice');
  expect(screen.getByText('models.reco_disk_free')).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent('models.reco_low_disk');
  fireEvent.click(screen.getAllByRole('button', { name: 'models.reco_install_one' })[0]);
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith(
      '/models/install',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ repo_id: 'owner/required' }),
      }),
    ),
  );
  expect(
    mock.api.mock.calls.some(
      ([path, options]) =>
        path === '/models/install' && String(options?.body).includes('owner/optional'),
    ),
  ).toBe(false);
});

it('labels installed recommendations and distinguishes the active model', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') return Promise.resolve({ models: [], disk_free_gb: 20 });
    if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
    if (path === '/engines') {
      return Promise.resolve({
        tts: {
          active: 'voice',
          active_model: 'owner/active',
          backends: [{ id: 'voice', available: true }],
        },
        asr: { active: 'asr', active_model: null, backends: [] },
      });
    }
    if (path === '/setup/recommendations') {
      return Promise.resolve({
        device: { label: 'Test device' },
        models: [
          {
            repo_id: 'owner/active',
            label: 'Active voice',
            role: 'TTS',
            size_gb: 1,
            required: true,
            installed: true,
          },
          {
            repo_id: 'owner/installed',
            label: 'Installed voice',
            role: 'TTS',
            size_gb: 1,
            required: false,
            installed: true,
          },
          {
            repo_id: 'owner/missing',
            label: 'Optional voice',
            role: 'TTS',
            size_gb: 1,
            required: false,
            installed: false,
          },
        ],
        download_gb_remaining: 1,
        total_gb: 3,
        all_installed: false,
      });
    }
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <SystemRecommendations />
    </QueryClientProvider>,
  );

  await screen.findByText('Active voice');
  expect(screen.getByText('modelSettings.selected')).toBeInTheDocument();
  expect(screen.getByText('modelMaintenance.installed')).toBeInTheDocument();
  expect(screen.getByText('Optional voice')).toBeInTheDocument();
});

it.each([
  // Fits the raw download but not the headroom the backend keeps (#2597).
  { free: 8, headroom: undefined, warns: true },
  { free: 8, headroom: 2, warns: false },
  { free: 20, headroom: 10, warns: false },
])(
  'warns about the full bundle with the backend disk rule (free $free GB, headroom $headroom)',
  async ({ free, headroom, warns }) => {
    mock.api.mockImplementation((path: string) => {
      if (path === '/models') {
        return Promise.resolve({ models: [], disk_free_gb: free, disk_headroom_gb: headroom });
      }
      if (path === '/setup/recommendations') {
        return Promise.resolve({
          device: { label: 'Test device' },
          models: [
            {
              repo_id: 'owner/required',
              label: 'Required voice',
              role: 'TTS',
              size_gb: 4,
              required: true,
              installed: false,
            },
          ],
          download_gb_remaining: 4,
          total_gb: 4,
          all_installed: false,
        });
      }
      if (path === '/models/install/status') return Promise.resolve({ jobs: [] });
      return Promise.resolve({});
    });

    render(
      <QueryClientProvider client={new QueryClient()}>
        <SystemRecommendations />
      </QueryClientProvider>,
    );

    await screen.findByText('models.reco_disk_free');
    expect(screen.queryByRole('alert') !== null).toBe(warns);
  },
);

it('sends a gated install that failed on a chosen mirror to the mirror settings', async () => {
  mock.api.mockImplementation((path: string) => {
    if (path === '/models') {
      return Promise.resolve({
        models: [
          {
            repo_id: 'owner/gated',
            label: 'Gated model',
            role: 'TTS',
            size_gb: 1,
            installed: false,
            supported: true,
            gated: true,
          },
        ],
      });
    }
    if (path === '/models/install/status') {
      return Promise.resolve({
        jobs: [
          {
            repo_id: 'owner/gated',
            state: 'failed',
            docs_topic: 'HF_MIRROR_GATED',
            error: '401 Client Error',
          },
        ],
      });
    }
    if (path === '/model/loaded') return Promise.resolve({ models: [], count: 0 });
    return Promise.resolve({});
  });

  render(
    <QueryClientProvider client={new QueryClient()}>
      <EngineFamilyList family="tts" />
    </QueryClientProvider>,
  );

  expect(await screen.findByText('modelMaintenance.mirrorGatedAccess')).toBeInTheDocument();
  expect(screen.queryByText('401 Client Error')).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'models.mirror_title' })).toHaveAttribute(
    'href',
    '/settings/models',
  );
});
it('keeps the loaded models, with Retry, when a later refresh fails', async () => {
  let fail = false;
  mock.api.mockImplementation(async (path: string) => {
    if (path !== '/models') return {};
    if (fail) throw new Error('offline');
    return {
      models: [
        { repo_id: 'one', label: 'One', role: 'ASR', size_gb: 1, supported: true, curated: true },
      ],
    };
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ModelLibrary />
    </QueryClientProvider>,
  );
  await screen.findByText('One');
  fail = true;
  await act(() => client.invalidateQueries());
  expect(await screen.findByRole('button', { name: 'common.retry' })).toBeEnabled();
  expect(screen.getByText('One')).toBeTruthy();
});
