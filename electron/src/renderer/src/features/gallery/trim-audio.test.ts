import { expect, it } from 'vitest';
import { mixedPeaks, trimmedAudio } from './trim-audio';
const buffer = {
  sampleRate: 100,
  duration: 2,
  numberOfChannels: 2,
  getChannelData: (channel: number) => new Float32Array(200).fill(channel ? -0.25 : 0.75),
} as AudioBuffer;
it('exports the exact selected interval as mono PCM WAV', async () => {
  const blob = trimmedAudio(buffer, 0.5, 1.5);
  const bytes = await blob.arrayBuffer();
  const view = new DataView(bytes);
  expect(bytes.byteLength).toBe(44 + 100 * 2);
  expect(view.getUint16(22, true)).toBe(1);
  expect(view.getUint32(24, true)).toBe(100);
  expect(view.getInt16(44, true)).toBe(8191);
});
it.each([
  [0.28, 0.3],
  [0.56, 0.58],
])('exports a 20 ms selection from %s to %s', (start, end) => {
  expect(trimmedAudio(buffer, start, end).size).toBe(44 + 2 * 2);
});
it('rejects invalid, empty and out-of-bounds selections', () => {
  for (const [start, end] of [
    [NaN, 1],
    [-1, 1],
    [1, 1],
    [0.28, 0.299],
    [2, 1],
    [0, 3],
  ])
    expect(() => trimmedAudio(buffer, start, end)).toThrow('Invalid trim');
});
it('never exports past the cap, even inside the drag tolerance', () => {
  const long = { ...buffer, duration: 3, getChannelData: () => new Float32Array(300) };
  const blob = trimmedAudio(long as unknown as AudioBuffer, 0, 2.0009, 2);
  expect(blob.size).toBe(44 + 200 * 2);
  expect(() => trimmedAudio(long as unknown as AudioBuffer, 0, 2.5, 2)).toThrow('Invalid trim');
});
it('draws bounded peaks of the mono mix', () => {
  const left = new Float32Array(48000 * 2);
  const right = new Float32Array(48000 * 2);
  right[50000] = -0.8;
  const peaks = mixedPeaks({
    duration: 2,
    numberOfChannels: 2,
    getChannelData: (channel: number) => (channel ? right : left),
  } as unknown as AudioBuffer);
  expect(peaks.length).toBe(1000);
  expect(peaks[Math.floor(50000 / 96)]).toBeCloseTo(0.4);
});
