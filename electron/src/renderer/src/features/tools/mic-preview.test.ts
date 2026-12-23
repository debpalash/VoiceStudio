import { expect, it, vi } from 'vitest';
import { monitorVoice, previewFrames } from './mic-preview';

it('skips silence, cuts at pauses and bounds continuous speech', () => {
  const send = vi.fn();
  const frame = previewFrames(send);
  const input = (n: number, value: number) => {
    for (let i = 0; i < n; i++) frame(new Float32Array(320).fill(value));
  };
  input(200, 0);
  expect(send).not.toHaveBeenCalled();
  input(50, 0.25);
  input(15, 0);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send.mock.calls[0]![0].length).toBeLessThan(16000 * 2);
  input(150, 0.25);
  expect(send).toHaveBeenCalledTimes(2);
  expect(send.mock.calls[1]![0]).toHaveLength(16000 * 3);
});

it('releases the mic when permission arrives after stop', async () => {
  const stop = vi.fn();
  let resolve!: (value: MediaStream) => void;
  const pending = new Promise<MediaStream>((done) => {
    resolve = done;
  });
  const getUserMedia = vi.fn(() => pending);
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
  vi.stubGlobal(
    'AudioContext',
    class {
      async resume() {}
      async close() {}
    },
  );
  try {
    const controller = new AbortController();
    const session = monitorVoice('profile', controller.signal);
    await vi.waitFor(() => expect(getUserMedia).toHaveBeenCalledOnce());
    controller.abort();
    resolve({ getTracks: () => [{ stop }] } as unknown as MediaStream);
    await expect(session).rejects.toMatchObject({ name: 'AbortError' });
    expect(stop).toHaveBeenCalledOnce();
  } finally {
    vi.unstubAllGlobals();
  }
});

it('routes converted playback to the selected sink and balances capture cleanup', async () => {
  const track = Object.assign(new EventTarget(), { stop: vi.fn() });
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  const capture = vi.fn();
  const output = new EventTarget();
  const mediaDevices = Object.assign(new EventTarget(), {
    getUserMedia: vi.fn(async () => stream),
    enumerateDevices: vi.fn(async () => [{ kind: 'audiooutput', deviceId: 'virtual-cable' }]),
  });
  const setSinkId = vi.fn(async () => {});
  const close = vi.fn(async () => {});
  const start = vi.fn();
  const connect = vi.fn();
  const sources: { onended: (() => void) | null }[] = [];
  const api = await import('@/lib/api/client');
  const fetch = vi
    .spyOn(api, 'apiFetch')
    .mockImplementation(async () => new Response(new Uint8Array([1])));
  const mic = await import('@shared/utils/aec/micCapture');
  const startCapture = vi
    .spyOn(mic, 'startMicCapture')
    .mockImplementation(async (_stream, onFrame) => {
      capture.mockImplementation(onFrame);
      return Object.assign(async () => {}, { sampleRate: 16000, channels: 1 });
    });
  vi.stubGlobal('navigator', { mediaDevices });
  vi.stubGlobal(
    'AudioContext',
    class {
      currentTime = 0;
      destination = output;
      setSinkId = setSinkId;
      close = close;
      async resume() {}
      async decodeAudioData() {
        return { duration: 1 };
      }
      createBufferSource() {
        const source = { onended: null, connect, start, disconnect: vi.fn() };
        sources.push(source);
        return source;
      }
    },
  );
  const controller = new AbortController();
  try {
    const task = monitorVoice('profile', controller.signal, {
      inputId: 'mic',
      outputId: 'virtual-cable',
    });
    await vi.waitFor(() => expect(startCapture).toHaveBeenCalledOnce());
    expect(setSinkId).toHaveBeenCalledWith('virtual-cable');
    expect(mediaDevices.getUserMedia).toHaveBeenCalledWith({
      audio: { deviceId: { exact: 'mic' }, echoCancellation: true },
    });
    const phrase = () => {
      for (let i = 0; i < 60; i++) capture(new Float32Array(320).fill(0.2));
    };
    phrase();
    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    phrase();
    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    expect(start.mock.calls).toEqual([[0], [1]]);
    expect(connect).toHaveBeenCalledWith(output);
    phrase();
    phrase();
    expect(fetch).toHaveBeenCalledTimes(2);
    sources[0]!.onended?.();
    await vi.waitFor(() => expect(start).toHaveBeenCalledTimes(3));
    controller.abort();
    await task;
    expect(track.stop).toHaveBeenCalledOnce();
    expect(close).toHaveBeenCalledOnce();
  } finally {
    controller.abort();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  }
});
