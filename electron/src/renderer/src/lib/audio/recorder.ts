/**
 * Microphone capture helpers behind `useRecording`: device enumeration, the
 * getUserMedia constraint builder, a MediaRecorder container fallback list,
 * an RMS input-level monitor, and the getUserMedia error → i18n key mapping,
 * plus system-audio (loopback) capture for voice-clone references (#4707).
 */
import { getBridge } from '@/components/bridge';

export type ChannelMode = 'auto' | 'mono' | 'stereo';
export type CaptureSource = 'microphone' | 'system';

/**
 * `supported`, or why system audio is not (#4707): `linux` (no loopback;
 * route the default input to a monitor source), `macos_version` (needs macOS
 * 14.2+), or `unavailable` (no display-audio capture here).
 */
export type SystemAudioSupport = 'supported' | 'linux' | 'macos_version' | 'unavailable';

/** Asks the desktop shell; a plain browser tab can still share audio through its own picker. */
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
      return 'recording.system_audio_unsupported';
  }
}

/**
 * Acquire a pure-audio MediaStream of currently playing system/media audio via
 * `getDisplayMedia`. The desktop shell keeps display capture closed until this
 * arms it for one request. Chromium and Electron require requesting video
 * alongside display audio, so any returned video tracks are stopped and
 * removed immediately before returning. `isCurrent` lets a caller that went
 * away while arming skip the capture request entirely.
 */
export async function acquireSystemAudioStream(
  isCurrent: () => boolean = () => true,
): Promise<MediaStream> {
  const mediaDevices = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices;
  if (!mediaDevices || typeof mediaDevices.getDisplayMedia !== 'function') {
    const err = new Error('System audio capture is not supported.');
    err.name = 'NotSupportedError';
    throw err;
  }
  const recording = getBridge()?.recording;
  if (recording && !(await recording.armSystemAudio())) {
    const err = new Error('System audio capture is not supported.');
    err.name = 'NotSupportedError';
    throw err;
  }
  if (!isCurrent()) {
    const err = new Error('The recording was cancelled.');
    err.name = 'AbortError';
    throw err;
  }
  const stream = await mediaDevices.getDisplayMedia({
    video: true,
    // Raw like the microphone (#4728): call-style processing muffles a reference.
    audio: { ...RAW_CAPTURE },
  });
  for (const track of stream.getVideoTracks()) {
    track.stop();
    stream.removeTrack(track);
  }
  if (stream.getAudioTracks().length === 0) {
    for (const track of stream.getTracks()) track.stop();
    const err = new Error('No system audio track was returned.');
    err.name = 'NoAudioTrackError';
    throw err;
  }
  return stream;
}

const CHANNEL_COUNTS: Record<ChannelMode, number | undefined> = {
  auto: undefined,
  mono: 1,
  stereo: 2,
};

/**
 * Chromium turns on call-style voice processing unless a request opts out.
 * Noise suppression and echo cancellation strip the high end and breaths a
 * voice reference needs, so a recording sounded muffled next to the same
 * microphone in Audacity (#4728). Recordings capture the microphone as it is.
 */
export const RAW_CAPTURE: Readonly<MediaTrackConstraints> = {
  echoCancellation: false,
  noiseSuppression: false,
  autoGainControl: false,
};

export function buildAudioInputConstraints(
  deviceId: string,
  channelMode: ChannelMode,
): MediaStreamConstraints {
  const audio: MediaTrackConstraints = { ...RAW_CAPTURE };
  if (deviceId) audio.deviceId = { exact: deviceId };
  const channels = CHANNEL_COUNTS[channelMode];
  if (channels) audio.channelCount = { ideal: channels };
  return { audio };
}

export async function listAudioInputs(): Promise<MediaDeviceInfo[]> {
  const mediaDevices = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices;
  if (!mediaDevices || typeof mediaDevices.enumerateDevices !== 'function') return [];
  const devices = await mediaDevices.enumerateDevices();
  return devices.filter((device) => device.kind === 'audioinput');
}

/**
 * Chromium on Windows also lists each OS role as its own input: "Default - X"
 * (id `default`) and "Communications - X" (id `communications`) are the same
 * microphone as X. The picker already offers the system default, so those
 * aliases only repeat a device. One stays listed while it is the saved choice.
 */
export const INPUT_ALIASES: ReadonlySet<string> = new Set(['default', 'communications']);
export function pickableInputs<T extends Pick<MediaDeviceInfo, 'deviceId'>>(
  inputs: readonly T[],
  selected: string,
): T[] {
  return inputs.filter(
    (device) =>
      device.deviceId && (!INPUT_ALIASES.has(device.deviceId) || device.deviceId === selected),
  );
}

// Chromium encodes WebM/Opus; the rest are kept so an unusual build (or a
// future engine swap) still finds a container it can produce.
const AUDIO_TYPES: ReadonlyArray<readonly [mimeType: string, extension: string]> = [
  ['audio/webm;codecs=opus', 'webm'],
  ['audio/webm', 'webm'],
  ['audio/ogg;codecs=opus', 'ogg'],
  ['audio/ogg', 'ogg'],
  ['audio/mp4', 'm4a'],
];

export function extensionForMime(mimeType: string): string {
  const mime = mimeType.toLowerCase();
  if (mime.includes('ogg')) return 'ogg';
  if (mime.includes('mp4') || mime.includes('aac')) return 'm4a';
  return 'webm';
}

export interface StartedRecorder {
  recorder: MediaRecorder;
  mimeType: string;
  extension: string;
}

export interface RecorderCallbacks {
  onData: (chunk: Blob) => void;
  onStop: () => void;
  timesliceMs?: number;
}

/**
 * Construct and start the first MediaRecorder container the engine accepts.
 * Some engines reject a mime type only from `start()`, after construction
 * succeeded, so each candidate is started before it is trusted. Returns null
 * when none work.
 */
export function startSupportedMediaRecorder(
  stream: MediaStream,
  { onData, onStop, timesliceMs = 250 }: RecorderCallbacks,
): StartedRecorder | null {
  if (typeof MediaRecorder !== 'function') return null;
  const canProbe = typeof MediaRecorder.isTypeSupported === 'function';
  const candidates: Array<{ mimeType: string | null; extension: string }> = AUDIO_TYPES.filter(
    ([mimeType]) => !canProbe || MediaRecorder.isTypeSupported(mimeType),
  ).map(([mimeType, extension]) => ({ mimeType, extension }));
  candidates.push({ mimeType: null, extension: 'webm' });

  for (const candidate of candidates) {
    let recorder: MediaRecorder | undefined;
    try {
      recorder = candidate.mimeType
        ? new MediaRecorder(stream, { mimeType: candidate.mimeType })
        : new MediaRecorder(stream);
      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data.size > 0) onData(event.data);
      };
      recorder.onstop = () => onStop();
      recorder.start(timesliceMs);
      const mimeType = recorder.mimeType || candidate.mimeType || '';
      return {
        recorder,
        mimeType,
        extension: candidate.mimeType ? candidate.extension : extensionForMime(mimeType),
      };
    } catch {
      // Detach the callbacks before cleanup so a rejected candidate can never
      // deliver an empty recording to the caller.
      if (recorder) {
        recorder.ondataavailable = null;
        recorder.onstop = null;
        try {
          if (recorder.state === 'recording') recorder.stop();
        } catch {
          // Move on to the next container.
        }
      }
    }
  }
  return null;
}

/**
 * Feed a 0..1 RMS level from `stream` to `onLevel` on every animation frame.
 * Returns a stop function that tears the graph down and reports 0.
 */
export function startInputLevelMonitor(
  stream: MediaStream,
  onLevel: (level: number) => void,
): () => void {
  if (
    typeof AudioContext === 'undefined' ||
    typeof requestAnimationFrame !== 'function' ||
    typeof cancelAnimationFrame !== 'function'
  ) {
    return () => {};
  }
  const context = new AudioContext();
  let source: MediaStreamAudioSourceNode | undefined;
  let analyser: AnalyserNode | undefined;
  let silentGain: GainNode | undefined;
  let frameId = 0;
  let stopped = false;
  const closeContext = (): void => {
    try {
      void context.close().catch(() => {});
    } catch {
      // Already closed; nothing left to release.
    }
  };
  const disconnectGraph = (): void => {
    for (const node of [source, analyser, silentGain]) {
      try {
        node?.disconnect();
      } catch {
        // Node never connected or already torn down.
      }
    }
  };
  try {
    source = context.createMediaStreamSource(stream);
    const levelAnalyser = context.createAnalyser();
    analyser = levelAnalyser;
    // Route through a muted gain so the graph stays "connected to a destination"
    // (some engines never pull data from a dangling analyser) without echoing
    // the microphone to the speakers.
    silentGain = context.createGain();
    levelAnalyser.fftSize = 1024;
    levelAnalyser.smoothingTimeConstant = 0.72;
    silentGain.gain.value = 0;
    source.connect(levelAnalyser);
    levelAnalyser.connect(silentGain);
    silentGain.connect(context.destination);
    void context.resume().catch(() => {});

    const samples = new Float32Array(levelAnalyser.fftSize / 2);
    const sample = (): void => {
      if (stopped) return;
      levelAnalyser.getFloatTimeDomainData(samples);
      let energy = 0;
      for (const value of samples) energy += value * value;
      onLevel(Math.min(1, Math.sqrt(energy / samples.length) * 4));
      frameId = requestAnimationFrame(sample);
    };
    frameId = requestAnimationFrame(sample);
  } catch (error) {
    // Setup failed after the context exists: an unclosed AudioContext keeps
    // the audio device open, and nobody holds a stop handle to release it.
    stopped = true;
    if (frameId) cancelAnimationFrame(frameId);
    disconnectGraph();
    closeContext();
    throw error;
  }

  return () => {
    if (stopped) return;
    stopped = true;
    try {
      cancelAnimationFrame(frameId);
    } finally {
      disconnectGraph();
      closeContext();
      onLevel(0);
    }
  };
}

export interface MicErrorDescription {
  key: string;
  params?: Record<string, string>;
}

/** Map a getDisplayMedia / system-audio rejection to the `recording.*` i18n key. */
export function describeSystemAudioError(err: unknown): MicErrorDescription {
  const name = typeof err === 'object' && err !== null ? (err as { name?: unknown }).name : '';
  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
    case 'SecurityError':
      return { key: 'recording.system_audio_denied' };
    case 'NoAudioTrackError':
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return { key: 'recording.system_audio_unavailable' };
    case 'NotSupportedError':
      return { key: 'recording.system_audio_unsupported' };
    default:
      return { key: 'recording.system_audio_error' };
  }
}

/** Map a getUserMedia rejection to the `recording.*` i18n key that tells the user what to do. */
export function describeMicError(err: unknown): MicErrorDescription {
  const name = typeof err === 'object' && err !== null ? (err as { name?: unknown }).name : '';
  switch (name) {
    // Denied by the OS privacy setting, the engine, or a non-secure context.
    case 'NotAllowedError':
    case 'PermissionDeniedError':
    case 'SecurityError':
      return { key: 'recording.mic_denied' };
    // No usable input device.
    case 'NotFoundError':
    case 'DevicesNotFoundError':
    case 'OverconstrainedError':
      return { key: 'recording.mic_not_found' };
    // Device exists but cannot be started (held by another app, driver issue).
    case 'NotReadableError':
    case 'TrackStartError':
    case 'AbortError':
      return { key: 'recording.mic_busy' };
    default: {
      const message = err instanceof Error ? err.message : err == null ? 'unknown' : String(err);
      return { key: 'recording.mic_error', params: { message } };
    }
  }
}
