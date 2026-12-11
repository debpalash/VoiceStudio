import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildSystemAudioConstraints,
  captureSystemAudio,
  describeSystemAudioError,
  effectiveSource,
  keepAudioOnly,
  loadSystemAudioSupport,
  NoSystemAudioError,
  systemAudioUnavailableKey,
} from './system-audio';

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

describe('recording source (#4707)', () => {
  it('keeps the microphone unless system audio is chosen and supported', () => {
    expect(effectiveSource('microphone', 'supported')).toBe('microphone');
    expect(effectiveSource('system', 'supported')).toBe('system');
    expect(effectiveSource('system', 'linux')).toBe('microphone');
    expect(effectiveSource('system', 'macos_version')).toBe('microphone');
    expect(effectiveSource('system', 'unavailable')).toBe('microphone');
  });

  it('explains each unavailable platform', () => {
    expect(systemAudioUnavailableKey('supported')).toBeNull();
    expect(systemAudioUnavailableKey('linux')).toBe('recording.system_audio_linux');
    expect(systemAudioUnavailableKey('macos_version')).toBe('recording.system_audio_macos_version');
    expect(systemAudioUnavailableKey('unavailable')).toBe('recording.system_audio_unavailable');
  });

  it('asks the desktop shell, or falls back to the browser picker', async () => {
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: { systemAudioSupport: async () => 'linux' },
    };
    expect(await loadSystemAudioSupport()).toBe('linux');
    (window as { voicestudio?: unknown }).voicestudio = { recording: undefined };
    expect(await loadSystemAudioSupport()).toBe('unavailable');
  });

  it('requests raw audio with the video Chromium requires', () => {
    expect(buildSystemAudioConstraints()).toEqual({
      video: true,
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
  });

  it('drops the screen video and keeps only the sound', () => {
    const video = track('video');
    const audio = track('audio');
    const result = keepAudioOnly(stream([video, audio]));
    expect(video.stop).toHaveBeenCalledOnce();
    expect(audio.stop).not.toHaveBeenCalled();
    expect(result.getTracks()).toEqual([audio]);
  });

  it('rejects a share without audio and releases it', () => {
    const video = track('video');
    expect(() => keepAudioOnly(stream([video]))).toThrow(NoSystemAudioError);
    expect(video.stop).toHaveBeenCalled();
  });

  it('arms the desktop shell before asking for display media', async () => {
    const order: string[] = [];
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: {
        armSystemAudio: async () => {
          order.push('arm');
          return true;
        },
      },
    };
    const getDisplayMedia = vi.fn(async () => {
      order.push('capture');
      return stream([track('video'), track('audio')]);
    });
    vi.stubGlobal('navigator', { mediaDevices: { getDisplayMedia } });
    const result = await captureSystemAudio();
    expect(order).toEqual(['arm', 'capture']);
    expect(result.getVideoTracks()).toHaveLength(0);
  });

  it('does not ask for display media when the shell refuses to arm', async () => {
    (window as { voicestudio?: unknown }).voicestudio = {
      recording: { armSystemAudio: async () => false },
    };
    const getDisplayMedia = vi.fn();
    vi.stubGlobal('navigator', { mediaDevices: { getDisplayMedia } });
    await expect(captureSystemAudio()).rejects.toThrow(NoSystemAudioError);
    expect(getDisplayMedia).not.toHaveBeenCalled();
  });

  it('maps capture failures to system-audio messages', () => {
    expect(describeSystemAudioError({ name: 'NotAllowedError' }).key).toBe(
      'recording.system_audio_denied',
    );
    expect(describeSystemAudioError(new NoSystemAudioError('x')).key).toBe(
      'recording.system_audio_no_track',
    );
    expect(describeSystemAudioError(new Error('boom'))).toEqual({
      key: 'recording.mic_error',
      params: { message: 'boom' },
    });
  });
});
