import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import {
  armSystemAudio,
  configureSystemAudio,
  currentSystemAudioSupport,
  readSystemAudioEnabled,
  saveSystemAudioEnabled,
  setSystemAudioEnabled,
  SYSTEM_AUDIO_ARM_MS,
  SystemAudioGate,
  systemAudioSupport,
} from './system-audio';

afterEach(() => {
  configureSystemAudio('unavailable');
  setSystemAudioEnabled(false);
});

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
    expect(gate.isArmed()).toBe(false);
    expect(gate.consume()).toBe(false);
    gate.arm();
    expect(gate.isArmed()).toBe(true);
    expect(gate.consume()).toBe(true);
    expect(gate.consume()).toBe(false);
    gate.arm();
    now += SYSTEM_AUDIO_ARM_MS + 1;
    expect(gate.consume()).toBe(false);
  });

  it('cannot be armed where loopback is unsupported', () => {
    const gate = new SystemAudioGate();
    setSystemAudioEnabled(true, gate);
    configureSystemAudio('linux');
    expect(currentSystemAudioSupport()).toBe('linux');
    expect(armSystemAudio(gate)).toBe(false);
    expect(gate.isArmed()).toBe(false);
    configureSystemAudio('supported');
    expect(armSystemAudio(gate)).toBe(true);
    expect(gate.isArmed()).toBe(true);
  });

  it('is off by default and main refuses the capture until it is switched on', () => {
    const gate = new SystemAudioGate();
    configureSystemAudio('supported');
    expect(armSystemAudio(gate)).toBe(false);
    expect(gate.consume()).toBe(false);
    setSystemAudioEnabled(true, gate);
    expect(armSystemAudio(gate)).toBe(true);
    // Switching it off also withdraws an arm already given.
    setSystemAudioEnabled(false, gate);
    expect(gate.isArmed()).toBe(false);
    expect(armSystemAudio(gate)).toBe(false);
  });

  it('persists the choice and treats anything unreadable as off', () => {
    const dir = mkdtempSync(join(tmpdir(), 'system-audio-'));
    try {
      expect(readSystemAudioEnabled(dir)).toBe(false);
      saveSystemAudioEnabled(dir, true);
      expect(readSystemAudioEnabled(dir)).toBe(true);
      writeFileSync(join(dir, 'recording-prefs.json'), '{broken');
      expect(readSystemAudioEnabled(dir)).toBe(false);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
