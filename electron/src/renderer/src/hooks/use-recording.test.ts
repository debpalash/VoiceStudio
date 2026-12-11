import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useRecording } from './use-recording';
import { startSupportedMediaRecorder } from '@/lib/audio/recorder';
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock('@/lib/audio/recorder', () => ({
  RAW_CAPTURE: {},
  buildAudioInputConstraints: () => ({ audio: true }),
  describeMicError: () => ({ key: 'error' }),
  extensionForMime: () => 'webm',
  listAudioInputs: async () => [],
  startInputLevelMonitor: () => vi.fn(),
  startSupportedMediaRecorder: vi.fn(),
}));
const getUserMedia = vi.fn();
const getDisplayMedia = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia,
      getDisplayMedia,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    },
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

function fakeRecorder() {
  vi.mocked(startSupportedMediaRecorder).mockReturnValue({
    mimeType: 'audio/webm',
    extension: 'webm',
    recorder: { state: 'recording', stop: vi.fn() } as unknown as MediaRecorder,
  });
}

it('records the microphone by default (#4707)', async () => {
  getUserMedia.mockResolvedValue({ getTracks: () => [] });
  fakeRecorder();
  const { result } = renderHook(() => useRecording(vi.fn()));
  expect(result.current.source).toBe('microphone');
  await act(async () => {
    await result.current.start();
  });
  expect(getUserMedia).toHaveBeenCalledOnce();
  expect(getDisplayMedia).not.toHaveBeenCalled();
});

it('records system audio when chosen, keeping only its audio track (#4707)', async () => {
  const video = { kind: 'video', stop: vi.fn() };
  const audio = { kind: 'audio', stop: vi.fn() };
  const tracks = [video, audio];
  getDisplayMedia.mockResolvedValue({
    getTracks: () => [...tracks],
    getAudioTracks: () => tracks.filter((t) => t.kind === 'audio'),
    getVideoTracks: () => tracks.filter((t) => t.kind === 'video'),
    removeTrack: (t: typeof video) => tracks.splice(tracks.indexOf(t), 1),
  });
  fakeRecorder();
  const { result } = renderHook(() => useRecording(vi.fn()));
  await act(async () => {}); // browser fallback reports getDisplayMedia support
  expect(result.current.systemAudio).toBe('supported');
  act(() => result.current.setSource('system'));
  await act(async () => {
    await result.current.start();
  });
  expect(getDisplayMedia).toHaveBeenCalledOnce();
  expect(getUserMedia).not.toHaveBeenCalled();
  expect(video.stop).toHaveBeenCalledOnce();
  expect(vi.mocked(startSupportedMediaRecorder).mock.calls[0][0].getTracks()).toEqual([audio]);
});
