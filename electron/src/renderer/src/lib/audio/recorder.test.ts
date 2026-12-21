import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  acquireSystemAudioStream,
  buildAudioInputConstraints,
  describeSystemAudioError,
  loadSystemAudioSupport,
  systemAudioUnavailableKey,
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
      describeSystemAudioError(
        Object.assign(new Error('raw driver failure'), { name: 'NotReadableError' }),
      ),
    ).toEqual({
      key: 'recording.system_audio_error',
    });
  });
});

describe('system audio capture (#4707)', () => {
  function track(kind: 'audio' | 'video') {
    return { kind, stop: vi.fn() };
  }
  function stream(tracks: ReturnType<typeof track>[]) {
    const list = [...tracks];
    return {
      getTracks: () => [...list],
      getAudioTracks: () => list.filter((t) => t.kind === 'audio'),
      getVideoTracks: () => list.filter((t) => t.kind === 'video'),
      removeTrack: (t: ReturnType<typeof track>) => list.splice(list.indexOf(t), 1),
    } as unknown as MediaStream;
  }
  afterEach(() => {
    delete (window as { voicestudio?: unknown }).voicestudio;
    vi.unstubAllGlobals();
  });

  it('explains each unavailable platform', () => {
    expect(systemAudioUnavailableKey('supported')).toBeNull();
    expect(systemAudioUnavailableKey('linux')).toBe('recording.system_audio_linux');
    expect(systemAudioUnavailableKey('macos_version')).toBe('recording.system_audio_macos_version');
    expect(systemAudioUnavailableKey('unavailable')).toBe('recording.system_audio_unsupported');
  });

  it('stays off unless the desktop setting is on', async () => {
    const recording = (enabled: boolean) => ({
      recording: {
        getSystemAudioEnabled: async () => enabled,
        systemAudioSupport: async () => 'linux',
      },
    });
    (window as { voicestudio?: unknown }).voicestudio = recording(false);
    expect(await loadSystemAudioSupport()).toBe('off');
    (window as { voicestudio?: unknown }).voicestudio = recording(true);
    expect(await loadSystemAudioSupport()).toBe('linux');
    (window as { voicestudio?: unknown }).voicestudio = { recording: undefined };
    expect(await loadSystemAudioSupport()).toBe('off');
    delete (window as { voicestudio?: unknown }).voicestudio;
    vi.stubGlobal('navigator', { mediaDevices: { getDisplayMedia: vi.fn() } });
    expect(await loadSystemAudioSupport()).toBe('off');
  });

  it('arms the desktop shell, then keeps only raw sound', async () => {
    const order: string[] = [];
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: {
        armSystemAudio: async () => {
          order.push('arm');
          return true;
        },
      },
    };
    const video = track('video');
    const audio = track('audio');
    const getDisplayMedia = vi.fn(async () => {
      order.push('capture');
      return stream([video, audio]);
    });
    vi.stubGlobal('navigator', { mediaDevices: { getDisplayMedia } });
    const result = await acquireSystemAudioStream();
    expect(order).toEqual(['arm', 'capture']);
    expect(getDisplayMedia).toHaveBeenCalledWith({
      video: true,
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    expect(video.stop).toHaveBeenCalledOnce();
    expect(result.getTracks()).toEqual([audio]);
  });

  it('does not ask for display media when the shell refuses or the recorder left', async () => {
    const getDisplayMedia = vi.fn();
    vi.stubGlobal('navigator', { mediaDevices: { getDisplayMedia } });
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: { armSystemAudio: async () => false },
    };
    await expect(acquireSystemAudioStream()).rejects.toMatchObject({ name: 'NotSupportedError' });
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: { armSystemAudio: async () => true },
    };
    await expect(acquireSystemAudioStream(() => false)).rejects.toMatchObject({
      name: 'AbortError',
    });
    expect(getDisplayMedia).not.toHaveBeenCalled();
  });

  it('rejects a share without audio and releases it', async () => {
    const video = track('video');
    vi.stubGlobal('navigator', {
      mediaDevices: { getDisplayMedia: vi.fn(async () => stream([video])) },
    });
    await expect(acquireSystemAudioStream()).rejects.toMatchObject({ name: 'NoAudioTrackError' });
    expect(video.stop).toHaveBeenCalled();
  });
});
