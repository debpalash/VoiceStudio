/**
 * Recording a voice reference from what the computer is playing (#4707).
 *
 * Electron answers `getDisplayMedia` with `audio: 'loopback'` on Windows and,
 * through Apple's CoreAudio Tap, on macOS 14.2 and later (the bundle needs
 * `NSAudioCaptureUsageDescription`). Linux has no loopback there; routing the
 * system's default input to a PulseAudio/PipeWire monitor source records it.
 *
 * Off until the user turns it on in Settings: it cannot work on every platform,
 * so it is opt-in, and main refuses the capture while it is off.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { replaceFileSync } from './replace-file-sync';

const PREFS_FILE = 'recording-prefs.json';

export type SystemAudioSupport = 'supported' | 'linux' | 'macos_version' | 'unavailable';

/** CoreAudio Tap, which Electron uses for macOS loopback, arrived in macOS 14.2. */
const MAC_MIN_VERSION: readonly [number, number] = [14, 2];

export function systemAudioSupport(platform: string, systemVersion: string): SystemAudioSupport {
  if (platform === 'win32') return 'supported';
  if (platform === 'linux') return 'linux';
  if (platform !== 'darwin') return 'unavailable';
  const [major = 0, minor = 0] = systemVersion
    .split('.')
    .map((part) => Number.parseInt(part, 10) || 0);
  const [needMajor, needMinor] = MAC_MIN_VERSION;
  return major > needMajor || (major === needMajor && minor >= needMinor)
    ? 'supported'
    : 'macos_version';
}

/** How long a Record click keeps display capture open for its one request. */
export const SYSTEM_AUDIO_ARM_MS = 15_000;

/**
 * The app never captures the screen, so display capture stays closed until the
 * trusted renderer starts one system-audio recording. Arming opens it for a
 * single request within a short window.
 */
export class SystemAudioGate {
  private armedUntil = 0;
  private used = true;

  constructor(private readonly now: () => number = Date.now) {}

  arm(): void {
    this.armedUntil = this.now() + SYSTEM_AUDIO_ARM_MS;
    this.used = false;
  }

  /** The permission step that precedes the capture request. */
  isArmed(): boolean {
    return !this.used && this.now() <= this.armedUntil;
  }

  disarm(): void {
    this.used = true;
  }

  /** The capture request itself: true once per arm. */
  consume(): boolean {
    if (!this.isArmed()) return false;
    this.used = true;
    return true;
  }
}

/** The app-wide gate the permission and display-media handlers consult. */
export const systemAudioGate = new SystemAudioGate();

let support: SystemAudioSupport = 'unavailable';

export function configureSystemAudio(next: SystemAudioSupport): void {
  support = next;
}

/** What the renderer shows: the choice, or why it is unavailable here. */
export function currentSystemAudioSupport(): SystemAudioSupport {
  return support;
}

/** Off unless the user turned it on. */
export function readSystemAudioEnabled(userData: string): boolean {
  try {
    const saved: unknown = JSON.parse(readFileSync(join(userData, PREFS_FILE), 'utf8'));
    return (
      !!saved &&
      typeof saved === 'object' &&
      (saved as Record<string, unknown>).systemAudio === true
    );
  } catch {
    return false;
  }
}

/** Throws when the choice cannot be written, so the caller never confirms an unsaved value. */
export function saveSystemAudioEnabled(userData: string, value: boolean): void {
  replaceFileSync(join(userData, PREFS_FILE), JSON.stringify({ systemAudio: value }));
}

let enabled = false;

export function setSystemAudioEnabled(
  next: boolean,
  gate: SystemAudioGate = systemAudioGate,
): void {
  enabled = next;
  if (!next) gate.disarm();
}

export function isSystemAudioEnabled(): boolean {
  return enabled;
}

/** Opens the gate for the next capture; false while off or where loopback is unsupported. */
export function armSystemAudio(gate: SystemAudioGate = systemAudioGate): boolean {
  if (!enabled || support !== 'supported') return false;
  gate.arm();
  return true;
}
