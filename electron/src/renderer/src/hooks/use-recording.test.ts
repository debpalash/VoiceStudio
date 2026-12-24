import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useRecording } from './use-recording';
import { toast } from 'sonner';
import { recordingBusyStore } from '@/lib/store/reference';
import {
  acquireSystemAudioStream,
  describeSystemAudioError,
  loadSystemAudioSupport,
  startSupportedMediaRecorder,
} from '@/lib/audio/recorder';
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock('@/lib/audio/recorder', () => ({
  acquireSystemAudioStream: vi.fn(),
  buildAudioInputConstraints: () => ({ audio: true }),
  describeMicError: () => ({ key: 'error' }),
  describeSystemAudioError: vi.fn(() => ({ key: 'recording.system_audio_denied' })),
  extensionForMime: () => 'webm',
  listAudioInputs: async () => [],
  startInputLevelMonitor: () => vi.fn(),
  startSupportedMediaRecorder: vi.fn(),
  loadSystemAudioSupport: vi.fn(async () => 'supported'),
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
it('records system audio via acquireSystemAudioStream when captureSource is system', async () => {
  const audioTrack = { stop: vi.fn(), onended: null as (() => void) | null };
  vi.mocked(acquireSystemAudioStream).mockResolvedValue({
    getTracks: () => [audioTrack],
    getAudioTracks: () => [audioTrack],
  } as unknown as MediaStream);
  vi.mocked(startSupportedMediaRecorder).mockImplementation((_stream, callbacks) => ({
    mimeType: 'audio/webm',
    extension: 'webm',
    recorder: {
      state: 'recording',
      stop: () => {
        callbacks.onData(new Blob(['x'.repeat(2000)]));
        callbacks.onStop();
      },
    } as unknown as MediaRecorder,
  }));
  const onRecorded = vi.fn();
  const { result } = renderHook(() => useRecording(onRecorded));
  await vi.waitFor(() => expect(result.current.systemAudio).toBe('supported'));
  act(() => result.current.setCaptureSource('system'));
  expect(result.current.captureSource).toBe('system');
  await act(async () => {
    await result.current.start();
  });
  expect(acquireSystemAudioStream).toHaveBeenCalledOnce();
  expect(getUserMedia).not.toHaveBeenCalled();
  await act(async () => {
    result.current.stop();
  });
  expect(onRecorded).toHaveBeenCalledOnce();
  expect((onRecorded.mock.calls[0][0] as File).name).toBe('recording.webm');
});
it('maps system audio capture failures with describeSystemAudioError', async () => {
  const err = Object.assign(new Error('denied'), { name: 'NotAllowedError' });
  vi.mocked(acquireSystemAudioStream).mockRejectedValue(err);
  const { result } = renderHook(() => useRecording(vi.fn()));
  await vi.waitFor(() => expect(result.current.systemAudio).toBe('supported'));
  act(() => result.current.setCaptureSource('system'));
  await act(async () => {
    await result.current.start();
  });
  expect(describeSystemAudioError).toHaveBeenCalledWith(err);
  expect(toast.error).toHaveBeenCalled();
});
it('keeps the microphone where system audio is unavailable (#4707)', async () => {
  vi.mocked(loadSystemAudioSupport).mockResolvedValueOnce('linux');
  vi.mocked(acquireSystemAudioStream).mockClear();
  getUserMedia.mockRejectedValueOnce(Object.assign(new Error('x'), { name: 'NotAllowedError' }));
  const { result } = renderHook(() => useRecording(vi.fn()));
  await vi.waitFor(() => expect(result.current.systemAudio).toBe('linux'));
  act(() => result.current.setCaptureSource('system'));
  expect(result.current.captureSource).toBe('microphone');
  await act(async () => {
    await result.current.start();
  });
  expect(acquireSystemAudioStream).not.toHaveBeenCalled();
  expect(getUserMedia).toHaveBeenCalled();
});

it.each([
  ['nothing', undefined, 1],
  ['accepted', Promise.resolve(true), 1],
  ['not loaded', Promise.resolve(false), 0],
])('announces a take only once it is loaded (%s)', async (_name, outcome, toasts) => {
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] });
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
  const { result } = renderHook(() => useRecording(() => outcome));
  await act(async () => {
    await result.current.start();
  });
  await act(async () => result.current.stop());
  expect(toast.success).toHaveBeenCalledTimes(toasts);
});

it('stays busy from stop until the take is delivered', async () => {
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] });
  let deliver!: () => void;
  // As in browsers: inactive at once, `stop` event later.
  const recorder = { state: 'recording', stop: vi.fn() };
  vi.mocked(startSupportedMediaRecorder).mockImplementation((_stream, callbacks) => {
    recorder.stop.mockImplementation(() => {
      recorder.state = 'inactive';
      deliver = () => {
        callbacks.onData(new Blob(['x'.repeat(2000)], { type: 'audio/webm' }));
        callbacks.onStop();
      };
    });
    return {
      mimeType: 'audio/webm',
      extension: 'webm',
      recorder: recorder as unknown as MediaRecorder,
    };
  });
  const onRecorded = vi.fn();
  const { result } = renderHook(() => useRecording(onRecorded));
  await act(async () => {
    await result.current.start();
  });
  act(() => result.current.stop());
  act(() => result.current.stop());
  expect(recorder.stop).toHaveBeenCalledOnce();
  expect(recordingBusyStore.state).toBe(true);
  act(() => deliver());
  expect(onRecorded).toHaveBeenCalledOnce();
  expect(recordingBusyStore.state).toBe(false);
});
