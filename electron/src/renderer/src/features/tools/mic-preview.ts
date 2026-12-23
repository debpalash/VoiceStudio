import { startMicCapture } from '@shared/utils/aec/micCapture';
import { floatToInt16 } from '@shared/utils/aec/pcm';
import { frameRms } from '@/features/transcriptions/level-meter';
import { apiFetch } from '@/lib/api/client';
import { beginAppActivity } from '@/lib/app-activity';
import { tr } from '@/lib/i18n-text';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { describeMicError } from '@/lib/audio/recorder';

// 20 ms mic frames. Keep a short lead-in, then cut at a pause or the block cap.
export function previewFrames(send: (samples: Float32Array) => void, maxFrames = 150) {
  const buffer = new Float32Array(maxFrames * 320);
  let used = 0;
  let speech = 0;
  let quiet = 0;
  return (frame: Float32Array) => {
    if (frameRms(frame) > 0.008) {
      speech++;
      quiet = 0;
    } else {
      quiet++;
      if (!speech && used >= 1600) {
        buffer.copyWithin(0, 320, used);
        used -= 320;
      }
    }
    buffer.set(frame, used);
    used += frame.length;
    if (used === buffer.length || (quiet >= 12 && speech)) {
      if (speech >= 8) send(buffer.slice(0, used));
      used = speech = quiet = 0;
    }
  };
}

export type MonitorDevices = { inputId?: string; outputId?: string };
type SinkContext = AudioContext & { setSinkId?: (id: string) => Promise<void>; sinkId?: string };

export function supportsOutputRouting() {
  return typeof AudioContext !== 'undefined' && 'setSinkId' in AudioContext.prototype;
}

export async function monitorVoice(
  profile: string,
  signal: AbortSignal,
  devices: MonitorDevices = {},
) {
  const release = acquireSynthesis();
  if (!release) throw new Error(tr('tts_errors.generation_in_progress'));
  const finish = beginAppActivity('recording');
  let stream: MediaStream | undefined;
  let stop: (() => Promise<void>) | undefined;
  let context: AudioContext | undefined;
  const request = new AbortController();
  let closed = false;
  let released = false;
  const close = () => {
    closed = true;
    request.abort();
    stream?.getTracks().forEach((track) => track.stop());
    stream = undefined;
    void stop?.().catch(() => {});
    stop = undefined;
    if (context && context.state !== 'closed') void context.close().catch(() => {});
    context = undefined;
    if (!released) {
      released = true;
      finish();
      release();
    }
  };
  signal.addEventListener('abort', close, { once: true });
  try {
    signal.throwIfAborted();
    context = new AudioContext();
    await context.resume();
    signal.throwIfAborted();
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          ...(devices.inputId ? { deviceId: { exact: devices.inputId } } : {}),
        },
      });
    } catch (err) {
      const reason = describeMicError(err);
      throw new Error(tr(reason.key, reason.params));
    }
    signal.throwIfAborted();
    const output = context as SinkContext;
    if (devices.outputId) {
      if (!output.setSinkId) throw new Error(tr('convert.output_routing_unavailable'));
      await output.setSinkId(devices.outputId);
      signal.throwIfAborted();
    }
    let processing = false;
    let playbackEnd = 0;
    let scheduled = 0;
    let latest: Float32Array | undefined;
    let fail: (error: unknown) => void;
    const done = new Promise<void>((resolve, reject) => {
      fail = reject;
      request.signal.addEventListener('abort', () => resolve(), { once: true });
      stream?.getAudioTracks()[0]?.addEventListener('ended', () => resolve(), { once: true });
    });
    const onDevicesChanged = async () => {
      if (!devices.outputId || closed) return;
      try {
        const available = await navigator.mediaDevices.enumerateDevices();
        if (!available.some((d) => d.kind === 'audiooutput' && d.deviceId === devices.outputId)) {
          fail(new Error(tr('convert.output_routing_unavailable')));
        }
      } catch (error) {
        fail(error);
      }
    };
    navigator.mediaDevices.addEventListener('devicechange', onDevicesChanged);
    request.signal.addEventListener(
      'abort',
      () => {
        navigator.mediaDevices.removeEventListener('devicechange', onDevicesChanged);
      },
      { once: true },
    );
    // One conversion at a time, with only the newest waiting phrase on slow hosts.
    // Conversion can overlap playback, but schedule at most one extra phrase.
    async function play(samples: Float32Array) {
      if (closed) return;
      if (processing || scheduled >= 2) {
        latest = samples;
        return;
      }
      processing = true;
      const body = new FormData();
      body.append('profile_id', profile);
      body.append('audio', new Blob([floatToInt16(samples).buffer]), 'mic.pcm');
      const response = await apiFetch('/convert/preview', {
        method: 'POST',
        signal: request.signal,
        body,
      });
      const buffer = await output.decodeAudioData(await response.arrayBuffer());
      if (closed) return;
      const source = output.createBufferSource();
      source.buffer = buffer;
      source.connect(output.destination);
      const startsAt = Math.max(output.currentTime, playbackEnd);
      playbackEnd = startsAt + buffer.duration;
      processing = false;
      scheduled++;
      source.onended = () => {
        source.disconnect();
        scheduled--;
        pump();
      };
      source.start(startsAt);
      pump();
    }
    function pump() {
      if (!processing && latest && scheduled < 2) {
        const next = latest;
        latest = undefined;
        void play(next).catch(fail);
      }
    }
    const capture = startMicCapture(
      stream,
      previewFrames((samples) => void play(samples).catch(fail), devices.outputId ? 60 : 150),
      {
        sampleRate: 16000,
        frameSize: 320,
      },
    );
    // Observe both the capture initializer and early stop/device errors.
    try {
      const cleanup = await Promise.race([capture, done]);
      if (!cleanup || closed) {
        void capture.then(
          (cleanup) => cleanup(),
          () => {},
        );
        return;
      }
      stop = cleanup;
      await done;
    } catch (error) {
      if (!stop) {
        void capture.then(
          (cleanup) => cleanup(),
          () => {},
        );
      }
      throw error;
    }
  } finally {
    signal.removeEventListener('abort', close);
    close();
  }
}
