import { clearConversion } from './conversion-state';
import { cleanup, fireEvent, render, screen, act, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  queryError: false,
  retry: vi.fn(),
  convert: vi.fn(),
  singing: vi.fn(),
  singingStatus: vi.fn(async () => ({ available: false })),
  ready: true,
  cloning: true as boolean | null,
  backends: [] as { available: boolean; supports_voice_conversion?: boolean }[],
  saveAudio: vi.fn(async () => ({ canceled: true })),
  profiles: null as null | { id: string; name: string; kind: string; ref_audio_path: null }[],
}));
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ files: { saveAudio: mock.saveAudio, revealPath: vi.fn() } }),
}));
vi.mock('@/hooks/use-engines', () => ({
  useEngines: () => ({
    isError: mock.queryError,
    error: new Error('Engine query failed'),
    retry: mock.retry,
    data: mock.queryError ? undefined : { tts: { backends: mock.backends } },
    activeTtsReady: mock.ready,
    activeTts: { supports_cloning: mock.cloning },
  }),
}));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('@/lib/api/convert', () => ({
  convertSpeech: mock.convert,
  convertSinging: mock.singing,
  fetchSingingStatus: mock.singingStatus,
}));
vi.mock('@/hooks/use-recording', () => ({
  useRecording: () => ({ isRecording: false, isStarting: false }),
}));
vi.mock('@/hooks/use-profiles', () => ({
  useProfiles: () => ({
    data: mock.profiles ?? [
      { id: 'a', name: 'Alpha', kind: 'clone', ref_audio_path: 'a.wav' },
      { id: 'design', name: 'Captain Crusty', kind: 'design', ref_audio_path: 'design.wav' },
      { id: 'legacy-design', name: 'Legacy Design', kind: 'design', ref_audio_path: null },
      {
        id: 'locked',
        name: 'Locked Clone',
        kind: 'clone',
        ref_audio_path: null,
        is_locked: true,
        locked_audio_path: 'locked.wav',
      },
      { id: 'empty', name: 'Empty Clone', kind: 'clone', ref_audio_path: null },
    ],
  }),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/features/clone/language-picker', () => ({
  LanguagePicker: ({
    value,
    onValueChange,
    supportedOptions,
    disabled,
  }: {
    value: string;
    onValueChange: (value: string) => void;
    supportedOptions: readonly string[];
    disabled?: boolean;
  }) => (
    <select
      aria-label="convert.source_language"
      value={value}
      disabled={disabled}
      onChange={(event) => onValueChange(event.target.value)}
    >
      <option value="Auto">Auto</option>
      {supportedOptions.map((name) => (
        <option key={name} value={name}>
          {name}
        </option>
      ))}
    </select>
  ),
}));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: ({ src, source }: { src: string; source: string }) => (
    <div data-testid={source}>{src}</div>
  ),
}));
import * as speech from '@/lib/speech-to-text';
import { ApiError } from '@/lib/api/client';
import { ConvertVoice, convertSession } from './convert-voice';
afterEach(() => {
  cleanup();
  convertSession.reset();
  clearConversion();
  mock.queryError = false;
  mock.ready = true;
  mock.cloning = true;
  mock.backends = [];
  mock.singingStatus.mockResolvedValue({ available: false });
  vi.clearAllMocks();
});
function mount() {
  const view = render(
    <QueryClientProvider client={new QueryClient()}>
      <ConvertVoice />
    </QueryClientProvider>,
  );
  const upload = (name = 'source.wav') =>
    fireEvent.change(screen.getByLabelText('convert.source_kicker', { selector: 'input' }), {
      target: { files: [new File(['source audio'], name, { type: 'audio/wav' })] },
    });
  return { ...view, upload };
}
it('requires source and target, posts independent inputs and plays returned audio', async () => {
  mock.convert.mockResolvedValue({ id: 'x', audio_url: '/audio/x.wav', text: 'Recognized source' });
  const { upload } = mount();
  const button = screen.getByRole('button', { name: 'convert.convert' });
  expect(button).toBeDisabled();
  upload();
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(button);
  expect(await screen.findByTestId('convert-result')).toHaveTextContent('/api/audio/x.wav');
  expect(mock.convert).toHaveBeenCalledWith(
    expect.any(File),
    'a',
    true,
    expect.any(AbortSignal),
    'Auto',
    false,
  );
  expect(screen.getByText('Recognized source')).toBeInTheDocument();
});
it('sends the picked source language and offers only languages the backend pins', async () => {
  mock.convert.mockResolvedValue({ id: 'x', audio_url: '/audio/x.wav', text: 'Barev' });
  const { upload } = mount();
  const picker = screen.getByLabelText('convert.source_language');
  expect(picker).toContainHTML('Armenian');
  expect(picker).not.toContainHTML('Klingon');
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.change(picker, { target: { value: 'Armenian' } });
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  await screen.findByTestId('convert-result');
  expect(mock.convert).toHaveBeenCalledWith(
    expect.any(File),
    'a',
    true,
    expect.any(AbortSignal),
    'Armenian',
    false,
  );
});
it('cancels obsolete conversion and ignores a late response after source changes', async () => {
  let finish!: (value: unknown) => void;
  mock.convert.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const { upload } = mount();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  const signal = mock.convert.mock.calls[0][3];
  upload('replacement.wav');
  expect(signal.aborted).toBe(true);
  await act(async () => finish({ audio_url: '/audio/stale.wav', text: 'obsolete' }));
  expect(screen.queryByTestId('convert-result')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeEnabled();
});

it('retains source and target when returning from model settings', () => {
  const first = mount();
  first.upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  first.unmount();
  mount();
  expect(screen.getByRole('button', { name: 'Alpha' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('status')).toHaveTextContent('source.wav');
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeEnabled();
});

it.each([false, null])(
  'blocks conversion for unsupported or unknown cloning capability (%s)',
  (capability) => {
    mock.cloning = capability;
    const { upload } = mount();
    upload();
    fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
    const button = screen.getByRole('button', { name: 'convert.convert' });
    expect(button).toBeDisabled();
    expect(screen.getByText('convert.cloning_required')).toBeInTheDocument();
    fireEvent.click(button);
    expect(mock.convert).not.toHaveBeenCalled();
  },
);
it('rechecks engine capability when returning from settings without losing inputs', () => {
  const first = mount();
  first.upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  first.unmount();
  mock.cloning = false;
  const second = mount();
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeDisabled();
  second.unmount();
  mock.cloning = true;
  mock.ready = false;
  const third = mount();
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeDisabled();
  third.unmount();
  mock.ready = true;
  mount();
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeEnabled();
  expect(screen.getByRole('status')).toHaveTextContent('source.wav');
});

it('offers retry instead of model guidance when engine lookup fails', () => {
  mock.queryError = true;
  mock.ready = false;
  const { upload } = mount();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeDisabled();
  expect(screen.queryByText('convert.cloning_required')).not.toBeInTheDocument();
  expect(screen.getByText('Engine query failed')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  expect(mock.retry).toHaveBeenCalledOnce();
});

it.each([
  ['Captain Crusty', 'design'],
  ['Legacy Design', 'legacy-design'],
  ['Locked Clone', 'locked'],
])('searches and converts the saved profile %s', async (name, id) => {
  mock.convert.mockResolvedValue({ id: 'x', audio_url: '/audio/x.wav', text: 'Dialogue' });
  const { upload } = mount();
  upload();
  expect(screen.queryByRole('button', { name: 'Empty Clone' })).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox', { name: 'convert.pick_voice' }), {
    target: { value: name.toLowerCase() },
  });
  expect(screen.queryByRole('button', { name: 'Alpha' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  expect(await screen.findByTestId('convert-result')).toBeInTheDocument();
  expect(mock.convert).toHaveBeenCalledWith(
    expect.any(File),
    id,
    true,
    expect.any(AbortSignal),
    'Auto',
    false,
  );
});

it('exports the converted take through the shared native save action', async () => {
  mock.convert.mockResolvedValue({ id: 'take-7', audio_url: '/audio/take-7.wav', text: 'Done' });
  const { upload } = mount();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  fireEvent.click(await screen.findByRole('button', { name: 'clone.download' }));
  await waitFor(() =>
    expect(mock.saveAudio).toHaveBeenCalledWith({
      url: '/api/audio/take-7.wav',
      suggestedName: 'voicestudio-take-7.wav',
    }),
  );
});
it('keep my delivery converts on an installed conversion engine without transcribing', async () => {
  // The active engine cannot clone; Keep my delivery does not need it to.
  mock.cloning = false;
  mock.backends = [{ available: true, supports_voice_conversion: true }];
  mock.convert.mockResolvedValue({ id: 'k', audio_url: '/audio/k.wav', text: '' });
  const { upload } = mount();
  fireEvent.click(screen.getByRole('switch', { name: 'convert.keep_delivery' }));
  // Transcript-only controls do not apply to a direct conversion.
  expect(screen.queryByLabelText('convert.source_language')).toBeNull();
  expect(screen.queryByText('convert.match_duration')).toBeNull();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  await screen.findByTestId('convert-result');
  expect(mock.convert).toHaveBeenCalledWith(
    expect.any(File),
    'a',
    true,
    expect.any(AbortSignal),
    'Auto',
    true,
  );
  expect(screen.queryByText('convert.transcript', { exact: false })).toBeNull();
});
it('keep my delivery explains the missing conversion engine', () => {
  mock.backends = [{ available: false, supports_voice_conversion: true }];
  const { upload } = mount();
  fireEvent.click(screen.getByRole('switch', { name: 'convert.keep_delivery' }));
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  expect(screen.getByText('convert.keep_delivery_engine_required')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeDisabled();
});
it('keep my delivery offers only voices with a recording to convert into', () => {
  mock.backends = [{ available: true, supports_voice_conversion: true }];
  mount();
  expect(screen.getByRole('button', { name: 'Legacy Design' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('switch', { name: 'convert.keep_delivery' }));
  expect(screen.queryByRole('button', { name: 'Legacy Design' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Captain Crusty' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Locked Clone' })).toBeInTheDocument();
});
it('keep my delivery explains why no voice is offered when none has a recording', () => {
  mock.backends = [{ available: true, supports_voice_conversion: true }];
  mock.profiles = [{ id: 'd', name: 'Design Only', kind: 'design', ref_audio_path: null }];
  try {
    mount();
    expect(screen.getByRole('button', { name: 'Design Only' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: 'convert.keep_delivery' }));
    expect(screen.getByText('convert.keep_delivery_no_voices')).toBeInTheDocument();
    expect(screen.queryByText('clone.no_profiles')).toBeNull();
  } finally {
    mock.profiles = null;
  }
});
function uploadVideo(name = 'clip.mp4') {
  fireEvent.change(screen.getByLabelText('convert.source_kicker', { selector: 'input' }), {
    target: { files: [new File(['video'], name, { type: 'video/mp4' })] },
  });
}
it('a video always swaps the voice in place and plays the returned video', async () => {
  mock.cloning = false;
  mock.backends = [{ available: true, supports_voice_conversion: true }];
  mock.convert.mockResolvedValue({
    id: 'v',
    audio_url: '/audio/v.wav',
    video_url: '/audio/v.mp4',
    text: '',
    notes: ['no_separation'],
  });
  mount();
  uploadVideo();
  expect(screen.getByText('convert.video_hint')).toBeInTheDocument();
  expect(screen.getByRole('switch', { name: 'convert.keep_delivery' })).toHaveAttribute(
    'data-disabled',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  await screen.findByText('convert.video_no_separation');
  expect(mock.convert).toHaveBeenCalledWith(
    expect.any(File),
    'a',
    true,
    expect.any(AbortSignal),
    'Auto',
    true,
  );
  expect(document.querySelector('video[src="/api/audio/v.mp4"]')).not.toBeNull();
});
it('a video that could not be remuxed shows the converted audio with a note', async () => {
  mock.backends = [{ available: true, supports_voice_conversion: true }];
  mock.convert.mockResolvedValue({
    id: 'a',
    audio_url: '/audio/a.wav',
    video_url: null,
    text: '',
    notes: ['audio_only'],
  });
  mount();
  uploadVideo('clip.mkv');
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  expect(await screen.findByTestId('convert-result')).toHaveTextContent('/api/audio/a.wav');
  expect(screen.getByText('convert.video_audio_only')).toBeInTheDocument();
});

it('finishes conversion across tab changes', async () => {
  let finish!: (value: unknown) => void;
  mock.convert.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const first = mount();
  first.upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  first.unmount();
  expect(mock.convert.mock.calls[0][3].aborted).toBe(false);
  mount();
  expect(screen.getByText('common.cancel')).toBeTruthy();
  await act(async () => finish({ id: 'x', audio_url: '/audio/x.wav', text: 'Voice' }));
  expect(await screen.findByTestId('convert-result')).toBeTruthy();
});

it('limits the video picker to containers that support replacement', () => {
  mount();
  const input = screen.getByLabelText('convert.source_kicker', { selector: 'input' });
  expect(input.getAttribute('accept')).toContain('.mkv');
  expect(input.getAttribute('accept')).not.toMatch(/video\/\*|\.avi|\.mpeg/);
});

it('converts isolated singing without requiring a speech model or saved profile', async () => {
  mock.singingStatus.mockResolvedValue({ available: true });
  mock.ready = false;
  mock.singing.mockResolvedValue({
    id: 'singing',
    audio_url: '/audio/singing.wav',
    text: '',
    engine: 'rvc',
  });
  const { upload } = mount();
  fireEvent.click(await screen.findByRole('switch', { name: 'convert.singing' }));
  expect(screen.queryByRole('button', { name: 'Alpha' })).not.toBeInTheDocument();
  upload('vocals.wav');
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  expect(await screen.findByTestId('convert-result')).toBeInTheDocument();
  expect(mock.singing).toHaveBeenCalledWith(
    expect.objectContaining({ name: 'vocals.wav' }),
    expect.any(AbortSignal),
  );
  expect(mock.convert).not.toHaveBeenCalled();
});

it('hides singing when the runtime is unavailable', async () => {
  const { upload } = mount();
  await waitFor(() => expect(mock.singingStatus).toHaveBeenCalledOnce());
  expect(screen.queryByRole('switch', { name: 'convert.singing' })).not.toBeInTheDocument();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  expect(screen.getByRole('button', { name: 'convert.convert' })).toBeEnabled();
});

it('retries after speech to text is turned on, but not with a source replaced meanwhile', async () => {
  const off = new ApiError(409, 'off', { detail: { error: 'asr_disabled' } });
  let enabled!: () => void;
  const enable = vi.spyOn(speech, 'setSpeechToText').mockImplementation(
    () =>
      new Promise((resolve) => {
        enabled = () => resolve();
      }),
  );
  mock.convert.mockRejectedValueOnce(off);
  const { upload } = mount();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  fireEvent.click(await screen.findByRole('button', { name: 'modelSettings.asr_enabled' }));
  upload('replacement.wav');
  await act(async () => enabled());
  expect(mock.convert).toHaveBeenCalledTimes(1);

  mock.convert.mockRejectedValueOnce(off).mockResolvedValueOnce({ audio_url: '/audio/new.wav' });
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  fireEvent.click(await screen.findByRole('button', { name: 'modelSettings.asr_enabled' }));
  await act(async () => enabled());
  await waitFor(() => expect(mock.convert).toHaveBeenCalledTimes(3));
  expect(mock.convert.mock.calls[2][0].name).toBe('replacement.wav');
  enable.mockRestore();
});

it('does not convert when speech to text comes on after the page was left', async () => {
  let enabled!: () => void;
  const enable = vi.spyOn(speech, 'setSpeechToText').mockImplementation(
    () =>
      new Promise((resolve) => {
        enabled = () => resolve();
      }),
  );
  mock.convert.mockRejectedValueOnce(
    new ApiError(409, 'off', { detail: { error: 'asr_disabled' } }),
  );
  const { upload, unmount } = mount();
  upload();
  fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
  fireEvent.click(screen.getByRole('button', { name: 'convert.convert' }));
  fireEvent.click(await screen.findByRole('button', { name: 'modelSettings.asr_enabled' }));
  unmount();
  // Reopened with another source before the switch answered.
  mount().upload('replacement.wav');
  await act(async () => enabled());
  expect(mock.convert).toHaveBeenCalledTimes(1);
  expect(screen.queryByTestId('convert-result')).not.toBeInTheDocument();
  enable.mockRestore();
});
