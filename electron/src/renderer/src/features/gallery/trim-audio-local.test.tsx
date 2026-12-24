import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ decode: vi.fn(), fetch: vi.fn(), wave: vi.fn() }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/lib/api/client', () => ({
  apiFetch: mock.fetch,
  describeError: (error: Error) => error.message,
}));
vi.mock('@/components/pipeline-failure', () => ({
  PipelineFailure: ({ fallback }: { fallback: string }) => <p role="alert">{fallback}</p>,
}));
vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));
vi.mock('@shared/utils/audioTrim', async (original) => ({
  ...(await original<typeof import('@shared/utils/audioTrim')>()),
  decodeToMonoLowRate: mock.decode,
}));
vi.mock('wavesurfer.js/dist/plugins/regions.esm.js', () => ({
  default: { create: () => ({ addRegion: () => ({ setOptions: vi.fn() }), on: vi.fn() }) },
}));
vi.mock('wavesurfer.js', () => ({
  default: {
    create: (options: { peaks: Float32Array[] }) => {
      mock.wave(options);
      return {
        on: vi.fn(),
        once: (_event: string, ready: () => void) => ready(),
        destroy: vi.fn(),
      };
    },
  },
}));
import { TrimAudio } from './trim-audio';

const RATE = 100;
const decoded = (seconds: number) => ({
  sampleRate: RATE,
  duration: seconds,
  numberOfChannels: 1,
  getChannelData: () => new Float32Array(seconds * RATE),
});
const source = new File(['audio'], 'talk.mp3', { type: 'audio/mpeg' });

beforeAll(() => {
  URL.createObjectURL ??= () => 'blob:preview';
  URL.revokeObjectURL ??= () => {};
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function open(props: Partial<Parameters<typeof TrimAudio>[0]> = {}) {
  const onSave = vi.fn();
  render(
    <TrimAudio
      src={source}
      name="talk"
      busy={false}
      maxSeconds={75}
      sampleRate={48000}
      onSave={onSave}
      onCancel={vi.fn()}
      {...props}
    />,
  );
  return onSave;
}
const use = async () => {
  const button = await screen.findByRole('button', { name: 'trimmer.use_trimmed' });
  await vi.waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
};

it('cuts a local file to the cap without uploading it', async () => {
  mock.decode.mockResolvedValue(decoded(81));
  const onSave = open();
  await use();
  expect(mock.decode).toHaveBeenCalledWith(source, 48000);
  expect(mock.fetch).not.toHaveBeenCalled();
  const file = onSave.mock.calls[0][0] as File;
  expect(file.name).toBe('talk.wav');
  expect(file.size).toBe(44 + 75 * RATE * 2);
});

it('draws speech that is only on the second channel', async () => {
  mock.decode.mockResolvedValue({
    ...decoded(20),
    numberOfChannels: 2,
    getChannelData: (channel: number) => new Float32Array(20 * RATE).fill(channel),
  });
  open();
  await vi.waitFor(() => expect(mock.wave).toHaveBeenCalledOnce());
  expect(mock.wave.mock.calls[0][0].peaks[0][0]).toBe(0.5);
});

it('returns the original file when all of it is kept, and a cut otherwise', async () => {
  mock.decode.mockResolvedValue(decoded(40));
  const onSave = open({ keepWhole: true });
  await use();
  expect(onSave).toHaveBeenLastCalledWith(source);
  fireEvent.change(screen.getByLabelText('dubWorkspace.end'), { target: { value: '10' } });
  await use();
  expect((onSave.mock.lastCall![0] as File).size).toBe(44 + 10 * RATE * 2);
});

it('reports an unreadable file, or defers to the caller that can continue', async () => {
  mock.decode.mockRejectedValue(new Error('bad data'));
  open();
  expect((await screen.findByRole('alert')).textContent).toContain('bad data');
  cleanup();
  const onUnreadable = vi.fn();
  open({ onUnreadable });
  await vi.waitFor(() => expect(onUnreadable).toHaveBeenCalledOnce());
  expect(screen.queryByRole('alert')).toBeNull();
});
