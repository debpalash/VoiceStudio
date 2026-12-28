/**
 * Data that is loading, or that failed to load, must not read as an answer:
 * no "none yet" or "unavailable" before the reply, and a Retry after a failure.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ api: vi.fn() }));
vi.mock('@/lib/api/client', async (load) => ({
  ...(await load<typeof import('@/lib/api/client')>()),
  apiJson: mock.api,
}));
vi.mock('react-i18next', async (load) => {
  // One object, as the real hook gives: a new `t` each render loops effects that depend on it.
  const translation = {
    t: (key: string) => key,
    i18n: { language: 'en', dir: () => 'ltr' },
  };
  return {
    ...(await load<typeof import('react-i18next')>()),
    useTranslation: () => translation,
  };
});
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
  useNavigate: () => vi.fn(),
}));
vi.mock('@/hooks/use-backend-status', async (load) => ({
  ...(await load<typeof import('@/hooks/use-backend-status')>()),
  useBackendStatus: () => ({ stage: 'ready' }),
}));
vi.mock('@/lib/app-activity', async (load) => ({
  ...(await load<typeof import('@/lib/app-activity')>()),
  useAppActivities: () => ({}),
}));
vi.mock('@/features/clone/reference-panel', () => ({ ReferencePanel: () => null }));
vi.mock('@/features/clone/clone-demo', () => ({ CloneDemoAction: () => null }));
// The real recorder enumerates devices, which jsdom does not have.
vi.mock('@/hooks/use-recording', () => ({
  useRecording: () => ({ isRecording: false, isStarting: false }),
}));
vi.mock('@/components/recording-inputs', () => ({ RecordingInputs: () => null }));
vi.mock('./settings/system-preflight', () => ({ SystemPreflight: () => null }));

import { PerformanceProfile } from '@/components/performance-profile';
import { VoiceSetup } from './clone/voice-setup';
import { DubProjects } from './dub/dub-projects';
import { MissingVoiceLabels } from './longform/missing-voice-label';
import { VoicePickerButton } from './longform/setting-row';
import { StorySoundtrack } from './longform/story-soundtrack';
import { StoriesPage } from './longform/longform-page';
import { PerformanceSettings } from './settings/performance-settings';
import { CompareVoices } from './tools/compare-voices';
import { ConvertVoice } from './tools/convert-voice';
import { DictationSetup } from './transcriptions/dictation-setup';
import { TranscriptionsPage } from './transcriptions/transcriptions-page';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}
const hang = () => mock.api.mockImplementation(() => new Promise(() => {}));
const fail = () => mock.api.mockImplementation(() => Promise.reject(new Error('down')));
const retries = () => screen.findAllByRole('button', { name: /retry/, hidden: true });
const spinners = () => screen.queryAllByRole('status', { name: 'common.loading', hidden: true });
const reads = (path: string) => mock.api.mock.calls.filter(([called]) => called === path).length;

/** Retry must ask again for the thing that failed. */
async function retryReads(path: string) {
  const before = reads(path);
  for (const button of await retries()) fireEvent.click(button);
  await waitFor(() => expect(reads(path)).toBeGreaterThan(before));
}

describe.each([
  ['voice setup', <VoiceSetup onChosen={() => {}} onBack={() => {}} />, 'cloneFlow.choose_hint'],
  ['voice conversion', <ConvertVoice />, 'clone.no_profiles'],
  ['voice comparison', <CompareVoices />, null],
] as const)('%s', (_name, node, empty) => {
  it('says nothing about saved voices while they load', () => {
    hang();
    mount(node);
    if (empty) expect(screen.queryByText(empty)).not.toBeInTheDocument();
    expect(screen.queryByText('convert.cloning_required')).not.toBeInTheDocument();
  });

  it('reports a failed voice list and asks again', async () => {
    fail();
    mount(node);
    expect(await screen.findByText('pronunciation.voices_error')).toBeVisible();
    if (empty) expect(screen.queryByText(empty)).not.toBeInTheDocument();
    await retryReads('/profiles');
  });
});

it('offers Retry when dub projects cannot be listed', async () => {
  fail();
  mount(<DubProjects active />);
  await retryReads('/projects');
  expect(screen.queryByText('projects.empty')).not.toBeInTheDocument();
});

it('does not report a missing model when the dictation list failed to load', async () => {
  fail();
  mount(<DictationSetup onReady={() => {}} />);
  await retryReads('/dictation/models');
  expect(screen.queryByText('asr_missing.message')).not.toBeInTheDocument();
});

it.each(['fast', 'accurate'])(
  'does not report a missing model when the %s readiness check failed',
  async (mode) => {
    localStorage.setItem('voicestudio.transcription.mode', mode);
    fail();
    mount(<TranscriptionsPage />);
    const path =
      mode === 'fast' ? '/dictation/readiness' : '/dictation/readiness?purpose=transcribe';
    await waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0));
    expect(screen.queryByText('transcriptions.missing_model')).not.toBeInTheDocument();
    await retryReads(path);
    localStorage.clear();
  },
);

describe('performance', () => {
  const families = <PerformanceProfile family="diarisation" variant="settings" />;

  it('calls no model family unavailable or without a target while loading', () => {
    hang();
    mount(families);
    expect(screen.queryByText('modelSettings.unavailable')).not.toBeInTheDocument();
    expect(screen.queryByText('performanceProfile.noTarget')).not.toBeInTheDocument();
    expect(spinners()).toHaveLength(1);
  });

  it('calls no compact control unavailable or Auto while loading', () => {
    hang();
    mount(<PerformanceProfile family="diarisation" />);
    expect(screen.queryByText('modelSettings.unavailable')).not.toBeInTheDocument();
    cleanup();
    mount(<PerformanceProfile />);
    expect(spinners()).toHaveLength(1);
  });

  it('stops saying Loading once the hardware and PyTorch reads fail', async () => {
    fail();
    mount(<PerformanceSettings />);
    await waitFor(() => expect(screen.queryByText('common.loading')).not.toBeInTheDocument());
    await waitFor(() => expect(spinners()).toEqual([]));
    expect(screen.queryByText('modelSettings.unavailable')).not.toBeInTheDocument();
  });
});

describe('saved voices in Stories', () => {
  const picker = (
    <MissingVoiceLabels>
      <VoicePickerButton label="Voice" profiles={[]} value="saved" onSelect={() => {}} />
    </MissingVoiceLabels>
  );

  it('does not call a saved voice unavailable before the list arrives', async () => {
    hang();
    mount(picker);
    expect(screen.getByRole('button', { name: 'Voice: common.loading' })).toBeVisible();
    cleanup();
    fail();
    mount(picker);
    expect(await screen.findByRole('button', { name: 'Voice: —' })).toBeVisible();
  });

  it('reports a failed voice list beside Generate and asks again', async () => {
    fail();
    mount(<StoriesPage />);
    expect((await screen.findAllByText('pronunciation.voices_error')).length).toBeGreaterThan(0);
    await retryReads('/profiles');
  });
});

it('gives no reason sound effects are off until their status is known', async () => {
  const soundtrack = (
    <StorySoundtrack
      draft={{ outputChapters: [], lines: [] } as never}
      timeline={{ measured: false } as never}
      mode="stories"
      disabled={false}
      onBusy={() => {}}
    />
  );
  const addEffect = async () => {
    const details = document.querySelector('details')!;
    details.open = true;
    fireEvent(details, new Event('toggle'));
    fireEvent.click(await screen.findByRole('button', { name: 'stories.addEffect' }));
  };
  hang();
  mount(soundtrack);
  await addEffect();
  expect(screen.queryByText('sfx.reason_unknown')).not.toBeInTheDocument();
  expect(spinners()).toHaveLength(1);
  cleanup();
  fail();
  mount(soundtrack);
  await addEffect();
  await retryReads('/api/sfx/status');
  expect(screen.queryByText('sfx.reason_unknown')).not.toBeInTheDocument();
});
