import type { DesktopCapturerSource, Session, SourcesOptions, Streams } from 'electron';
import { isTrustedRenderer } from './trusted-renderer';

/**
 * Recording a voice reference from what the computer is playing (#4707).
 *
 * Electron answers `getDisplayMedia` through `setDisplayMediaRequestHandler`;
 * with `audio: 'loopback'` it hands the renderer the system output. Electron 44
 * supports loopback on Windows and, through Apple's CoreAudio Tap API, on
 * macOS 14.2 and later (the bundle needs `NSAudioCaptureUsageDescription`).
 * Linux has no loopback there: the PulseAudio/PipeWire "Monitor of …" input is
 * the way to record system sound, and it is already a microphone choice.
 */
export type SystemAudioSupport = 'supported' | 'linux' | 'macos_version' | 'unavailable';

/** CoreAudio Tap, which Electron uses for macOS loopback, arrived in macOS 14.2. */
const MAC_MIN_VERSION: readonly [number, number] = [14, 2];

export function systemAudioSupport(platform: string, systemVersion: string): SystemAudioSupport {
  if (platform === 'win32') return 'supported';
  if (platform === 'linux') return 'linux';
  if (platform !== 'darwin') return 'unavailable';
  const [major = 0, minor = 0] = systemVersion.split('.').map((part) => Number.parseInt(part, 10) || 0);
  const [needMajor, needMinor] = MAC_MIN_VERSION;
  return major > needMajor || (major === needMajor && minor >= needMinor)
    ? 'supported'
    : 'macos_version';
}

/** How long a Record click keeps the door open for its one capture request. */
export const SYSTEM_AUDIO_ARM_MS = 15_000;

/**
 * The app never captures the screen, so display capture stays closed until the
 * trusted renderer asks for one system-audio recording. Arming opens it for a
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

  /** The capture request itself: true once per arm. */
  consume(): boolean {
    if (!this.isArmed()) return false;
    this.used = true;
    return true;
  }
}

type GetSources = (options: SourcesOptions) => Promise<DesktopCapturerSource[]>;

interface Installed {
  support: SystemAudioSupport;
  gate: SystemAudioGate;
}

let installed: Installed | null = null;

/** What the renderer shows: the choice, or why it is unavailable here. */
export function currentSystemAudioSupport(): SystemAudioSupport {
  return installed?.support ?? 'unavailable';
}

/** Opens the gate for the next capture; false where loopback is unsupported. */
export function armSystemAudio(): boolean {
  if (!installed || installed.support !== 'supported') return false;
  installed.gate.arm();
  return true;
}

export function isSystemAudioArmed(): boolean {
  return installed?.gate.isArmed() ?? false;
}

/**
 * Answers the trusted renderer's armed `getDisplayMedia` with the system audio
 * output. Chromium requires a video track in that answer, so the first screen
 * goes with it; the renderer stops that track at once and records only sound.
 * Every other request — unarmed, foreign, embedded or on an unsupported OS — is
 * refused.
 */
export function installSystemAudioCapture(
  session: Session,
  getSources: GetSources,
  support: SystemAudioSupport,
  devOrigin?: string,
  gate: SystemAudioGate = new SystemAudioGate(),
): void {
  installed = { support, gate };
  session.setDisplayMediaRequestHandler((request, callback) => {
    const frame = request.frame;
    const url = frame?.url || request.securityOrigin;
    const allowed =
      support === 'supported' &&
      request.audioRequested &&
      !!frame &&
      !frame.parent &&
      isTrustedRenderer(url, devOrigin) &&
      gate.consume();
    if (!allowed) {
      callback(null);
      return;
    }
    getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } })
      .then((sources) => {
        const screen = sources[0];
        const streams: Streams | null = screen ? { video: screen, audio: 'loopback' } : null;
        callback(streams);
      })
      .catch(() => callback(null));
  });
}
