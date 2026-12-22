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
