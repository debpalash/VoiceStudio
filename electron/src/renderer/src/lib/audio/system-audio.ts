/**
 * Recording a voice reference from what the computer plays (#4707). The
 * microphone stays the default source; system audio is an explicit choice that
 * is offered where the desktop shell supports loopback capture, and shown
 * disabled with the reason elsewhere.
 */
import { getBridge } from '@/components/bridge';
import { RAW_CAPTURE } from './recorder';

export type RecordingSource = 'microphone' | 'system';

/**
 * `supported` or why it is not: `linux` (no loopback; the "Monitor of …" input
 * records system sound instead), `macos_version` (needs macOS 14.2+), or
 * `unavailable` (a browser without display-audio capture).
 */
export type SystemAudioSupport = 'supported' | 'linux' | 'macos_version' | 'unavailable';

/** Asks the desktop shell; a browser tab can still share tab audio through its own picker. */
export async function loadSystemAudioSupport(): Promise<SystemAudioSupport> {
  const bridge = getBridge();
  if (bridge) {
    try {
      return (await bridge.recording?.systemAudioSupport()) ?? 'unavailable';
    } catch {
      return 'unavailable';
    }
  }
  const mediaDevices = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices;
  return typeof mediaDevices?.getDisplayMedia === 'function' ? 'supported' : 'unavailable';
}

/** The i18n key that explains an unavailable system-audio choice. */
export function systemAudioUnavailableKey(support: SystemAudioSupport): string | null {
  switch (support) {
    case 'supported':
      return null;
    case 'linux':
      return 'recording.system_audio_linux';
    case 'macos_version':
      return 'recording.system_audio_macos_version';
    default:
      return 'recording.system_audio_unavailable';
  }
}

/** A choice that is no longer available falls back to the microphone. */
export function effectiveSource(
  source: RecordingSource,
  support: SystemAudioSupport,
): RecordingSource {
  return source === 'system' && support === 'supported' ? 'system' : 'microphone';
}

/**
 * Chromium only answers `getDisplayMedia` with a video request; the desktop
 * shell pairs the screen with loopback audio and the video is dropped at once.
 * The audio is taken raw, like the microphone (#4728).
 */
export function buildSystemAudioConstraints(): DisplayMediaStreamOptions {
  return { video: true, audio: { ...RAW_CAPTURE } };
}

export class NoSystemAudioError extends Error {
  override name = 'NoSystemAudioError';
}

/** Keeps only the sound: every video track is stopped before recording starts. */
export function keepAudioOnly(stream: MediaStream): MediaStream {
  for (const track of stream.getVideoTracks()) {
    track.stop();
    stream.removeTrack(track);
  }
  if (stream.getAudioTracks().length === 0) {
    stream.getTracks().forEach((track) => track.stop());
    throw new NoSystemAudioError('No system audio track');
  }
  return stream;
}

/** Opens the desktop shell's one-shot gate, then asks for the system audio. */
export async function captureSystemAudio(): Promise<MediaStream> {
  const recording = getBridge()?.recording;
  if (recording && !(await recording.armSystemAudio())) {
    throw new NoSystemAudioError('System audio is unavailable');
  }
  const stream = await navigator.mediaDevices.getDisplayMedia(buildSystemAudioConstraints());
  return keepAudioOnly(stream);
}

/** Map a system-audio capture failure to the `recording.*` key that says what to do. */
export function describeSystemAudioError(err: unknown): { key: string; params?: Record<string, string> } {
  const name = typeof err === 'object' && err !== null ? (err as { name?: unknown }).name : '';
  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
    case 'SecurityError':
      return { key: 'recording.system_audio_denied' };
    case 'NoSystemAudioError':
    case 'NotFoundError':
      return { key: 'recording.system_audio_no_track' };
    default: {
      const message = err instanceof Error ? err.message : err == null ? 'unknown' : String(err);
      return { key: 'recording.mic_error', params: { message } };
    }
  }
}
