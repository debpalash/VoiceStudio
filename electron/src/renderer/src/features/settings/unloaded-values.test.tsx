/**
 * A setting that has not loaded must not look like a value: no switch or select
 * until the answer arrives, and none when it never does.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', async (load) => ({
  ...(await load<typeof import('@/lib/api/client')>()),
  apiJson: mock.api,
}));
vi.mock('react-i18next', async (load) => ({
  ...(await load<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}));
vi.mock('@/lib/app-activity', () => ({ useAppActivities: () => ({}) }));
vi.mock('./system-preflight', () => ({ SystemPreflight: () => null }));
vi.mock('@/components/performance-profile', () => ({ PerformanceProfile: () => null }));
vi.mock('@shared/components/SearchableSelect', () => ({
  default: ({ ariaLabel }: { ariaLabel: string }) => <button role="combobox">{ariaLabel}</button>,
}));

import { DictationList } from './model-list/dictation-list';
import { PauseFillSettings } from './pause-fill-settings';
import { PerformanceSettings } from './performance-settings';
import { SharingPreferences } from './sharing-preference';
import { VideoExportSettings } from './video-export-settings';
import { VoicePreviewsSettings } from './voice-previews-settings';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderWith(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

const cases: [string, ReactNode, string[]][] = [
  [
    'performance',
    <PerformanceSettings />,
    [
      'settings.offload_after_generation',
      'settings.perf_torch_compile',
      'settings.device_family_cuda',
    ],
  ],
  ['pause fill', <PauseFillSettings />, ['pauseFill.room_tone']],
  ['video export', <VideoExportSettings />, ['videoExport.encoder', 'videoExport.max_resolution']],
  ['voice previews', <VoicePreviewsSettings />, ['models.voice_previews']],
  [
    'sharing',
    <SharingPreferences kind="lan" />,
    ['sharing.auto_enable_lan', 'sharing.offer_mcp_lan'],
  ],
  ['dictation', <DictationList />, ['modelSettings.dictation_enabled']],
];

const controls = () => [
  ...screen.queryAllByRole('switch', { hidden: true }),
  ...screen.queryAllByRole('combobox', { hidden: true }),
];
const spinners = () => screen.queryAllByRole('status', { name: 'common.loading', hidden: true });

describe.each(cases)('%s', (_name, node, settings) => {
  it('shows a spinner and no value while loading', () => {
    mock.api.mockImplementation(() => new Promise(() => {}));
    renderWith(node);
    expect(controls()).toEqual([]);
    // The CUDA row only exists on a multi-GPU computer, so it waits silently.
    const rows = settings.filter((key) => key !== 'settings.device_family_cuda');
    expect(spinners().length).toBeGreaterThanOrEqual(rows.length);
    expect(screen.queryByText(/models\.voice_previews_off/)).not.toBeInTheDocument();
  });

  it('shows an error and no value when loading fails', async () => {
    mock.api.mockImplementation(() => Promise.reject(new Error('down')));
    renderWith(node);
    await waitFor(() => expect(spinners()).toEqual([]));
    await waitFor(() =>
      expect(screen.queryAllByRole('alert', { hidden: true }).length).toBeGreaterThan(0),
    );
    expect(controls()).toEqual([]);
  });
});
