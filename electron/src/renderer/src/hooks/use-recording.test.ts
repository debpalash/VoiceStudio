import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useRecording } from './use-recording';
import { startSupportedMediaRecorder } from '@/lib/audio/recorder';
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock('@/lib/audio/recorder', () => ({
  buildAudioInputConstraints: () => ({ audio: true }),
  describeMicError: () => ({ key: 'error' }),
  extensionForMime: () => 'webm',
  listAudioInputs: async () => [],
  startInputLevelMonitor: () => vi.fn(),
  startSupportedMediaRecorder: vi.fn(),
}));
const getUserMedia = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia, addEventListener: vi.fn(), removeEventListener: vi.fn() },
  });
});
it('releases a microphone granted after navigation without starting a recorder', async () => {
  let grant!: (stream: MediaStream) => void;
  getUserMedia.mockReturnValue(
    new Promise<MediaStream>((resolve) => {
      grant = resolve;
    }),
  );
  const stop = vi.fn();
  const { result, unmount } = renderHook(() => useRecording(vi.fn()));
  let pending!: Promise<void>;
  act(() => {
    pending = result.current.start();
  });
  unmount();
  await act(async () => {
    grant({ getTracks: () => [{ stop }] } as unknown as MediaStream);
    await pending;
  });
  expect(stop).toHaveBeenCalledOnce();
  expect(startSupportedMediaRecorder).not.toHaveBeenCalled();
});
it('delivers the recording as captured, without a backend clean-up pass (#4728)', async () => {
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] });
  const fetchSpy = vi.spyOn(globalThis, 'fetch');
  vi.mocked(startSupportedMediaRecorder).mockImplementation((_stream, callbacks) => ({
    mimeType: 'audio/webm',
    extension: 'webm',
    recorder: {
      state: 'recording',
      stop: () => {
        callbacks.onData(new Blob(['x'.repeat(2000)], { type: 'audio/webm' }));
        callbacks.onStop();
      },
    } as unknown as MediaRecorder,
  }));
  const onRecorded = vi.fn();
  const { result } = renderHook(() => useRecording(onRecorded));
  await act(async () => {
    await result.current.start();
  });
  act(() => result.current.stop());
  expect(onRecorded).toHaveBeenCalledOnce();
  const file = onRecorded.mock.calls[0][0] as File;
  expect(file.name).toBe('recording.webm');
  expect(file.size).toBe(2000);
  expect(fetchSpy).not.toHaveBeenCalled();
  fetchSpy.mockRestore();
});

it('stops a reference recording before the length cap and keeps the take (#4732)', async () => {
  vi.useFakeTimers();
  try {
    getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] });
    const recorder = {
      state: 'recording',
      stop: vi.fn(),
    };
    vi.mocked(startSupportedMediaRecorder).mockImplementation((_stream, callbacks) => {
      recorder.stop.mockImplementation(() => {
        recorder.state = 'inactive';
        callbacks.onData(new Blob(['x'.repeat(2000)], { type: 'audio/webm' }));
        callbacks.onStop();
      });
      return {
        mimeType: 'audio/webm',
        extension: 'webm',
        recorder: recorder as unknown as MediaRecorder,
      };
    });
    const onRecorded = vi.fn();
    const { result } = renderHook(() => useRecording(onRecorded, true, 75));
    await act(async () => {
      await result.current.start();
    });
    act(() => vi.advanceTimersByTime(73_000));
    expect(recorder.stop).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1_100));
    expect(recorder.stop).toHaveBeenCalledOnce();
    expect(onRecorded).toHaveBeenCalledOnce();
    act(() => vi.advanceTimersByTime(5_000));
    expect(recorder.stop).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});
