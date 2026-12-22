import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import enLocale from '../../i18n/locales/en.json';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', () => ({ apiJson: mock.api }));
// Render the real English strings so the test pins what a user reads.
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params: Record<string, string | number> = {}) => {
      const value = key
        .split('.')
        .reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], enLocale);
      return typeof value === 'string'
        ? value.replace(/\{\{(\w+)\}\}/g, (_, name) => String(params[name] ?? ''))
        : key;
    },
  }),
}));
import { GpuAcceleration } from './gpu-acceleration';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const amdWindows = {
  platform: 'win32',
  gpus: [{ vendor: 'amd', name: 'AMD Radeon RX 9070 XT', vram_gb: 16 }],
  torch: { kind: 'cuda', version: '2.8.0+cu128' },
  state: 'amd_cuda_build',
  params: {
    gpu: 'AMD Radeon RX 9070 XT',
    gguf_engine: 'OmniVoice (GGUF)',
    gguf_device: 'AMD Radeon RX 9070 XT',
  },
  options: ['vulkan_omnivoice', 'vulkan_engines', 'rocm_windows_manual'],
  engines: [
    {
      id: 'omnivoice',
      name: 'OmniVoice',
      kind: 'tts',
      available: true,
      code: 'host_gpu_unusable_rocm',
      params: {},
      reason: null,
    },
    {
      id: 'audiocpp',
      name: 'audio.cpp',
      kind: 'tts',
      available: true,
      code: 'gpu',
      params: { device: 'vulkan' },
      reason: null,
    },
    {
      id: 'x',
      name: 'Future engine',
      kind: 'asr',
      available: true,
      code: 'some_new_backend_code',
      params: {},
      reason: null,
    },
  ],
};

const sm52 = {
  platform: 'linux',
  gpus: [{ vendor: 'nvidia', name: 'NVIDIA Quadro M5000M', vram_gb: 8 }],
  torch: { kind: 'cuda', version: '2.8.0+cu128' },
  state: 'kernels_missing',
  params: { gpu: 'NVIDIA Quadro M5000M', torch: '2.8.0+cu128' },
  options: ['install_matching_torch'],
  engines: [
    {
      id: 'omnivoice',
      name: 'OmniVoice',
      kind: 'tts',
      available: true,
      code: 'host_gpu_unusable',
      params: {},
      reason: null,
    },
  ],
};

const sm61 = {
  ...sm52,
  gpus: [{ vendor: 'nvidia', name: 'NVIDIA GeForce GTX 1080 Ti', vram_gb: 11 }],
  state: 'kernels_missing_legacy',
  params: {
    gpu: 'NVIDIA GeForce GTX 1080 Ti',
    torch: '2.10.0+cu128',
    vulkan_engines: 'CosyVoice GGUF, audio.cpp',
  },
  options: ['vulkan_engines_any'],
};

function renderIt() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <GpuAcceleration />
    </QueryClientProvider>,
  );
}
it('tells a Radeon owner why the GPU is idle and which engines can still use it', async () => {
  mock.api.mockResolvedValue(amdWindows);
  renderIt();
  expect(await screen.findByText(/cannot drive AMD GPUs/)).toHaveTextContent(
    'AMD Radeon RX 9070 XT was found, but this install uses the NVIDIA CUDA build of PyTorch (2.8.0+cu128)',
  );
  expect(screen.getByText(/Settings → Models → TTS/)).toHaveTextContent(
    'Models → TTS → OmniVoice (GGUF) → Technical details → Download → Self-test',
  );
  expect(screen.getByText(/audio\.cpp runs on AMD Radeon GPUs through Vulkan/)).toBeInTheDocument();
  expect(screen.getByText(/opt into VoiceStudio's ROCm setup/)).toBeInTheDocument();
  expect(screen.getByText('1 of 2 engines can use the GPU')).toBeInTheDocument();
  expect(screen.getByText('Can use the GPU (vulkan)')).toBeInTheDocument();
  expect(screen.queryByText(/Vulkan – AMD Radeon|Vulkan detected/)).toBeNull();
  expect(
    screen.getByText('CPU: would use your AMD GPU with a ROCm build of PyTorch'),
  ).toBeInTheDocument();
  expect(screen.queryByText(/settings\.gpu_report/)).not.toBeInTheDocument();
  expect(mock.api).toHaveBeenCalledWith('/api/settings/gpu-report', expect.anything());
});

it('names a card the installed PyTorch wheel has no kernels for, and never sends the user to update the driver', async () => {
  mock.api.mockResolvedValue(sm52);
  renderIt();
  expect(await screen.findByText(/has no kernels for its compute architecture/)).toHaveTextContent(
    'NVIDIA Quadro M5000M was found, but this PyTorch build (2.8.0+cu128) has no kernels for its compute architecture, so engines run on the CPU.',
  );
  expect(
    screen.getByText(/Install a PyTorch build that includes kernels for this GPU architecture/),
  ).toBeInTheDocument();
  // The driver works on this host; only the wheel's kernel list is short.
  expect(screen.queryByText(/Update the NVIDIA driver/)).not.toBeInTheDocument();
  expect(screen.getByText('CPU: PyTorch cannot use your GPU')).toBeInTheDocument();
  expect(screen.queryByText(/settings\.gpu_report/)).not.toBeInTheDocument();
});

it('tells a Pascal owner the build dropped their GPU generation and names the Vulkan engines', async () => {
  mock.api.mockResolvedValue(sm61);
  renderIt();
  expect(await screen.findByText(/older NVIDIA GPU/)).toHaveTextContent(
    'NVIDIA GeForce GTX 1080 Ti is an older NVIDIA GPU (GTX 900 / 1000 series or older). This PyTorch build (2.8.0+cu128) no longer supports that generation',
  );
  expect(screen.getByText(/CosyVoice GGUF, audio\.cpp/)).toBeInTheDocument();
  expect(screen.queryByText(/AMD Radeon/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Install a PyTorch build/)).not.toBeInTheDocument();
  expect(screen.queryByText(/settings\.gpu_report/)).not.toBeInTheDocument();
});

it('renders nothing for an empty payload', async () => {
  mock.api.mockResolvedValueOnce({});
  renderIt();
  await waitFor(() => expect(mock.api).toHaveBeenCalled());
  expect(document.body).not.toHaveTextContent('GPU acceleration');
});

it('shows a quiet note when the report cannot be read', async () => {
  mock.api.mockRejectedValueOnce(new Error('boom'));
  renderIt();
  expect(
    await screen.findByText('Could not read GPU details from the backend.'),
  ).toBeInTheDocument();
});

it('shows an unknown engine without claiming its GPU use', async () => {
  mock.api.mockResolvedValue({
    ...amdWindows,
    engines: [
      {
        id: 'sidecar',
        name: 'Sidecar',
        kind: 'tts',
        available: true,
        code: 'unknown',
        params: {},
        reason: null,
      },
    ],
  });
  renderIt();
  expect(await screen.findByText('Sidecar')).toBeTruthy();
  expect(screen.getByText('unknown')).toBeTruthy();
  expect(screen.queryByText(/0 of 1 engines can use the GPU/i)).toBeNull();
});

it('shows why setup kept the CPU build after trying CUDA 12.6 on an older card', async () => {
  mock.api.mockResolvedValue({ ...sm61, torch_fallback: 'no kernels for sm_61 in sm_70' });
  renderIt();
  expect(await screen.findByText(/CUDA 12\.6 PyTorch build for this GPU/)).toHaveTextContent(
    'Reason: no kernels for sm_61 in sm_70',
  );
});
