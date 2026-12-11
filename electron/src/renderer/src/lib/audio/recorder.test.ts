import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildAudioInputConstraints,
  describeSystemAudioError,
  pickableInputs,
  startInputLevelMonitor,
} from './recorder';

function stubAudioContext(overrides: Record<string, unknown> = {}) {
  const node = () => ({ connect: vi.fn(), disconnect: vi.fn() });
  const context = {
    destination: {},
    createMediaStreamSource: vi.fn(node),
    createAnalyser: vi.fn(() => ({ ...node(), fftSize: 0, getFloatTimeDomainData: vi.fn() })),
    createGain: vi.fn(() => ({ ...node(), gain: { value: 1 } })),
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
    ...overrides,
  };
  vi.stubGlobal('AudioContext', function AudioContextStub() {
    return context;
  });
  return context;
}

afterEach(() => vi.unstubAllGlobals());

describe('startInputLevelMonitor setup failure', () => {
  it('closes the AudioContext when graph setup throws', () => {
    vi.stubGlobal(
      'requestAnimationFrame',
      vi.fn(() => 1),
    );
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    const context = stubAudioContext({
      createMediaStreamSource: vi.fn(() => {
        throw new Error('bad stream');
      }),
    });
    expect(() => startInputLevelMonitor({} as MediaStream, vi.fn())).toThrow('bad stream');
    expect(context.close).toHaveBeenCalledOnce();
  });

  it('closes the AudioContext when frame scheduling throws', () => {
    vi.stubGlobal(
      'requestAnimationFrame',
      vi.fn(() => {
        throw new Error('no frames');
      }),
    );
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    const context = stubAudioContext();
    expect(() => startInputLevelMonitor({} as MediaStream, vi.fn())).toThrow('no frames');
    expect(context.close).toHaveBeenCalledOnce();
  });
});

describe('pickableInputs', () => {
  const devices = [
    { deviceId: 'default', label: 'Default - Headset' },
    { deviceId: 'communications', label: 'Communications - Headset' },
    { deviceId: 'abc', label: 'Headset' },
    { deviceId: '', label: '' },
  ];
  it('drops the Windows role aliases that repeat a real microphone', () => {
    expect(pickableInputs(devices, '').map((d) => d.deviceId)).toEqual(['abc']);
  });
  it('keeps an alias while it is the saved choice, so the picker can show it', () => {
    expect(pickableInputs(devices, 'communications').map((d) => d.deviceId)).toEqual([
      'communications',
      'abc',
    ]);
  });
});

describe('buildAudioInputConstraints', () => {
  // Chromium enables call-style processing unless a request opts out; it muffled
  // clone references next to the same microphone in Audacity (#4728).
  it.each([
    ['', 'auto'],
    ['mic-1', 'mono'],
    ['mic-2', 'stereo'],
  ] as const)('captures %s (%s) without voice processing', (deviceId, mode) => {
    const { audio } = buildAudioInputConstraints(deviceId, mode);
    expect(audio).toMatchObject({
      echoCancellation: false,
      noiseSuppression: false,
      autoGainControl: false,
    });
  });
});

describe('describeSystemAudioError', () => {
  it('maps known errors and uses an actionable fallback for unmapped errors', () => {
    expect(describeSystemAudioError({ name: 'NotAllowedError' })).toEqual({
      key: 'recording.system_audio_denied',
    });
    expect(describeSystemAudioError({ name: 'NoAudioTrackError' })).toEqual({
      key: 'recording.system_audio_unavailable',
    });
    expect(describeSystemAudioError({ name: 'NotSupportedError' })).toEqual({
      key: 'recording.system_audio_unsupported',
    });
    expect(
      describeSystemAudioError(Object.assign(new Error('raw driver failure'), { name: 'NotReadableError' })),
    ).toEqual({
      key: 'recording.system_audio_error',
    });
  });
});
