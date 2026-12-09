import { afterEach, expect, it, vi } from 'vitest';
import { decodeToMonoLowRate } from '@shared/utils/audioTrim';
import { probeAudioDuration } from './probe';

vi.mock('@shared/utils/audioTrim', () => ({ decodeToMonoLowRate: vi.fn() }));
vi.mock('./object-url', () => ({ createObjectUrl: () => 'blob:probe', revokeObjectUrl: vi.fn() }));

function fileWithMetadata(duration: number, name = 'cut.mp3', type = 'audio/mpeg') {
  vi.stubGlobal(
    'Audio',
    class extends EventTarget {
      duration = duration;
      set src(_url: string) {
        queueMicrotask(() => this.dispatchEvent(new Event('loadedmetadata')));
      }
      removeAttribute() {}
    },
  );
  return new File(['test'], name, { type });
}

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  [75.023673, 74.9996875, true],
  [75.023673, 75.0116875, false],
  [75.024, 75, true],
  [75, 75 + 1 / 48000, false],
])(
  'checks MP3 samples at the limit (%s metadata, %s decoded)',
  async (metadata, decoded, accepted) => {
    const file = fileWithMetadata(metadata);
    vi.mocked(decodeToMonoLowRate).mockResolvedValue({ duration: decoded } as AudioBuffer);
    const result = await probeAudioDuration(file, 75);
    expect(result).toBeCloseTo(decoded, 6);
    expect(result! <= 75).toBe(accepted);
    expect(decodeToMonoLowRate).toHaveBeenCalledWith(file, 48000);
  },
);

it.each([
  [9, 'short.mp3', 'audio/mpeg'],
  [90, 'long.mp3', 'audio/mpeg'],
  [75.024, 'uncompressed.wav', 'audio/wav'],
])('avoids decoding unambiguous references', async (seconds, name, type) => {
  expect(await probeAudioDuration(fileWithMetadata(seconds, name, type), 75)).toBe(seconds);
  expect(decodeToMonoLowRate).not.toHaveBeenCalled();
});

it('does not decode an oversized file based on duration metadata alone', async () => {
  const file = fileWithMetadata(75.024);
  Object.defineProperty(file, 'size', { value: 100 * 1024 * 1024 });
  expect(await probeAudioDuration(file, 75)).toBe(75.024);
  expect(decodeToMonoLowRate).not.toHaveBeenCalled();
});

it('keeps the metadata check when the decoder cannot read a near-limit MP3', async () => {
  vi.mocked(decodeToMonoLowRate).mockRejectedValue(new Error('Unsupported'));
  const file = fileWithMetadata(75.024, 'untagged.MP3', '');
  expect(await probeAudioDuration(file, 75)).toBe(75.024);
  expect(decodeToMonoLowRate).toHaveBeenCalledOnce();
});

it('measures a MediaRecorder WebM that has no duration header (#4728)', async () => {
  vi.stubGlobal(
    'Audio',
    class extends EventTarget {
      duration = Infinity;
      set src(_url: string) {
        queueMicrotask(() => this.dispatchEvent(new Event('loadedmetadata')));
      }
      set currentTime(_seconds: number) {
        queueMicrotask(() => {
          this.duration = 30.5;
          this.dispatchEvent(new Event('durationchange'));
        });
      }
      removeAttribute() {}
    },
  );
  const recording = new File(['webm'], 'recording.webm', { type: 'audio/webm' });
  expect(await probeAudioDuration(recording, 75)).toBe(30.5);
});
