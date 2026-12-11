import { describe, expect, it, vi } from 'vitest';
import {
  armSystemAudio,
  currentSystemAudioSupport,
  installSystemAudioCapture,
  isSystemAudioArmed,
  SYSTEM_AUDIO_ARM_MS,
  SystemAudioGate,
  systemAudioSupport,
} from './system-audio';

const SCREEN = { id: 'screen:0:0', name: 'Screen' };

function install(support: Parameters<typeof installSystemAudioCapture>[2] = 'supported') {
  let handler: (request: any, callback: (streams: unknown) => void) => void = () => {};
  const session = {
    setDisplayMediaRequestHandler: vi.fn((next) => {
      handler = next;
    }),
  };
  const getSources = vi.fn(async () => [SCREEN]);
  installSystemAudioCapture(session as never, getSources as never, support);
  const request = (overrides: Record<string, unknown> = {}) =>
    new Promise((resolve) =>
      handler(
        {
          frame: { url: 'app://voicestudio/index.html#/clone', parent: null },
          securityOrigin: 'app://voicestudio',
          audioRequested: true,
          videoRequested: true,
          userGesture: true,
          ...overrides,
        },
        resolve,
      ),
    );
  return { session, getSources, request };
}

describe('system audio support (#4707)', () => {
  it('offers loopback on Windows and macOS 14.2+, explains Linux and older macOS', () => {
    expect(systemAudioSupport('win32', '10.0.26100')).toBe('supported');
    expect(systemAudioSupport('darwin', '14.2')).toBe('supported');
    expect(systemAudioSupport('darwin', '15.1.1')).toBe('supported');
    expect(systemAudioSupport('darwin', '14.1.2')).toBe('macos_version');
    expect(systemAudioSupport('darwin', '13.6')).toBe('macos_version');
    expect(systemAudioSupport('linux', '6.8.0')).toBe('linux');
    expect(systemAudioSupport('freebsd', '14')).toBe('unavailable');
  });

  it('opens the gate for one request within the window', () => {
    let now = 1_000;
    const gate = new SystemAudioGate(() => now);
    expect(gate.consume()).toBe(false);
    gate.arm();
    expect(gate.isArmed()).toBe(true);
    expect(gate.consume()).toBe(true);
    expect(gate.consume()).toBe(false);
    gate.arm();
    now += SYSTEM_AUDIO_ARM_MS + 1;
    expect(gate.consume()).toBe(false);
  });
});

describe('display media handler (#4707)', () => {
  it('registers on the session and refuses a request nobody armed', async () => {
    const { session, request, getSources } = install();
    expect(session.setDisplayMediaRequestHandler).toHaveBeenCalledOnce();
    expect(await request()).toBeNull();
    expect(getSources).not.toHaveBeenCalled();
  });

  it('answers one armed trusted request with loopback audio', async () => {
    const { request } = install();
    expect(armSystemAudio()).toBe(true);
    expect(isSystemAudioArmed()).toBe(true);
    expect(await request()).toEqual({ video: SCREEN, audio: 'loopback' });
    expect(await request()).toBeNull();
  });

  it('refuses foreign, embedded and audio-less requests even when armed', async () => {
    const { request } = install();
    armSystemAudio();
    expect(await request({ frame: { url: 'https://example.com/', parent: null } })).toBeNull();
    armSystemAudio();
    expect(
      await request({ frame: { url: 'app://voicestudio/index.html', parent: {} } }),
    ).toBeNull();
    armSystemAudio();
    expect(await request({ audioRequested: false })).toBeNull();
  });

  it('cannot be armed where loopback is unsupported', async () => {
    const { request } = install('linux');
    expect(currentSystemAudioSupport()).toBe('linux');
    expect(armSystemAudio()).toBe(false);
    expect(await request()).toBeNull();
  });
});
