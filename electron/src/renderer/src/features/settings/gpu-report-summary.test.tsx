import { cleanup, render, screen } from '@testing-library/react';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { afterEach, expect, it } from 'vitest';
import en from '@/i18n/locales/en.json';
import id from '@/i18n/locales/id.json';
import type { GpuReport } from './gpu-acceleration';
import { GpuReportSummary } from './gpu-report-summary';

afterEach(cleanup);

const card = 'AMD Radeon RX 6600 XT';
const gguf: GpuReport['engines'][number] = {
  id: 'omnivoice-gguf',
  name: 'OmniVoice (GGUF)',
  kind: 'tts',
  available: true,
  code: 'gpu',
  params: { device: 'vulkan' },
  reason: null,
  vulkan: { source: 'ggml', name: card },
};

async function show(overrides: Partial<GpuReport> = {}, lng = 'en') {
  const i18n = createInstance();
  await i18n.init({ lng, resources: { en: { translation: en }, id: { translation: id } } });
  const report: GpuReport = {
    platform: 'win32',
    gpus: [
      { vendor: 'amd', name: 'AMD Radeon(TM) Graphics', vram_gb: 2 },
      { vendor: 'amd', name: 'AMD Radeon RX 6600M', vram_gb: 8 },
      { vendor: 'amd', name: card, vram_gb: 8 },
    ],
    torch: { kind: 'cpu', version: '2.8.0+cpu' },
    state: 'amd_cpu_build',
    params: { gpu: 'AMD Radeon(TM) Graphics', gguf_device: card },
    options: ['vulkan_omnivoice'],
    engines: [gguf],
    ...overrides,
  };
  render(
    <I18nextProvider i18n={i18n}>
      <GpuReportSummary report={report} />
    </I18nextProvider>,
  );
}

it('distinguishes Windows inventory, PyTorch CPU and the one GGML adapter in Indonesian', async () => {
  await show({}, 'id');
  expect(screen.getByText('GPU yang terdaftar di Windows')).toBeInTheDocument();
  expect(screen.getByText(/Graphics \(2 GB\)/)).toHaveTextContent(
    'AMD Radeon RX 6600M (8 GB), AMD Radeon RX 6600 XT (8 GB)',
  );
  expect(screen.getByText('PyTorch 2.8.0+cpu')).toBeInTheDocument();
  expect(screen.getByText(/Mesin PyTorch berjalan di CPU/)).toBeInTheDocument();
  expect(screen.getByText('OmniVoice (GGUF) · ggml-vulkan')).toBeInTheDocument();
  expect(screen.getByText(/Vulkan mendeteksi AMD Radeon RX 6600 XT/)).toHaveTextContent(
    'Uji mandiri',
  );
});

it('keeps Vulkan detection visible alongside working ROCm on Linux', async () => {
  await show({
    platform: 'linux',
    torch: { kind: 'rocm', version: '2.13.0+rocm10.0.0' },
    state: 'accelerated',
    params: { device: 'AMD Radeon RX 6600M', family: 'rocm' },
    options: [],
    engines: [{ ...gguf, vulkan: { source: 'vulkaninfo', name: card } }],
  });
  expect(screen.getByText('GPUs listed by Linux')).toBeInTheDocument();
  expect(screen.getByText(/A GPU \(AMD Radeon RX 6600M\) is available/)).toBeInTheDocument();
  expect(screen.getByText('OmniVoice (GGUF) · vulkaninfo')).toBeInTheDocument();
  expect(screen.getByText(/Vulkan detected AMD Radeon RX 6600 XT/)).toHaveTextContent(
    'Run Self-test',
  );
});

it('does not turn a suggested adapter or a legacy engine verdict into native detection', async () => {
  await show({ engines: [{ ...gguf, vulkan: undefined }] });
  expect(screen.queryByText(/Vulkan detected/)).toBeNull();
  expect(screen.getByText('GPU status could not be determined.')).toBeInTheDocument();
});

it('distinguishes an unsuccessful Vulkan probe from a deliberate CPU override', async () => {
  await show({ options: [], engines: [{ ...gguf, code: 'unknown', vulkan: undefined }] });
  expect(screen.getByText('OmniVoice (GGUF) · Vulkan')).toBeInTheDocument();
  expect(screen.getByText('GPU status could not be determined.')).toBeInTheDocument();
  cleanup();
  await show({
    state: 'pinned_cpu',
    options: [],
    engines: [{ ...gguf, code: 'pinned_cpu', vulkan: undefined }],
  });
  expect(screen.queryByText(/Vulkan/)).toBeNull();
});

it('does not report missing hardware on a platform without an OS inventory', async () => {
  await show({ platform: 'darwin', gpus: [], state: 'probe_failed', options: [], engines: [] });
  expect(screen.queryByText(/No GPU detected|Vulkan/)).toBeNull();
  expect(screen.getByText(/Could not load PyTorch/)).toBeInTheDocument();
});
