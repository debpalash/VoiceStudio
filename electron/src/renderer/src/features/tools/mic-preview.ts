import { startMicCapture } from '@shared/utils/aec/micCapture';
import { floatToInt16 } from '@shared/utils/aec/pcm';
import { frameRms } from '@/features/transcriptions/level-meter';
import { apiFetch } from '@/lib/api/client';
import { beginAppActivity } from '@/lib/app-activity';
import { tr } from '@/lib/i18n-text';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { describeMicError } from '@/lib/audio/recorder';

// 20 ms mic frames. Keep a short lead-in, then cut at a pause or three seconds.
export function previewFrames(send: (samples: Float32Array) => void) {
  const buffer = new Float32Array(48000);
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

export async function monitorVoice(profile: string, signal: AbortSignal) {
  const release = acquireSynthesis();
  if (!release) throw new Error(tr('tts_errors.generation_in_progress'));
  const finish = beginAppActivity('recording');
  let stream: MediaStream | undefined;
  let stop: (() => Promise<void>) | undefined;
  let context: AudioContext | undefined;
  const request = new AbortController();
  let closed = false;
  const close = () => {
    closed = true;
    request.abort();
    stream?.getTracks().forEach((track) => track.stop());
    void stop?.().catch(() => {});
    stop = undefined;
    if (context && context.state !== 'closed') void context.close().catch(() => {});
    finish();
    release();
  };
  signal.addEventListener('abort', close, { once: true });
  try {
    signal.throwIfAborted();
    context = new AudioContext();
    await context.resume();
    signal.throwIfAborted();
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true } });
    } catch (err) {
      const reason = describeMicError(err);
      throw new Error(tr(reason.key, reason.params));
    }
    signal.throwIfAborted();
    const output = context;
    let playing = false;
    let latest: Float32Array | undefined;
    let fail: (error: unknown) => void;
    const done = new Promise<void>((resolve, reject) => {
      fail = reject;
      signal.addEventListener('abort', () => resolve(), { once: true });
      stream?.getAudioTracks()[0]?.addEventListener('ended', () => resolve(), { once: true });
    });
    // One conversion at a time, with only the newest waiting phrase on slow hosts.
    async function play(samples: Float32Array) {
      if (closed) return;
      if (playing) {
        latest = samples;
        return;
      }
      playing = true;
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
      source.onended = () => {
        source.disconnect();
        playing = false;
        const next = latest;
        latest = undefined;
        if (next) void play(next).catch(fail);
      };
      source.start();
    }
    stop = await startMicCapture(
      stream,
      previewFrames((samples) => void play(samples).catch(fail)),
      {
        sampleRate: 16000,
        frameSize: 320,
      },
    );
    await done;
  } finally {
    signal.removeEventListener('abort', close);
    close();
  }
}
