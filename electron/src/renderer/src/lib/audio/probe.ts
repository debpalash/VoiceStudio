import { decodeToMonoLowRate } from '@shared/utils/audioTrim';
import { createObjectUrl, revokeObjectUrl } from './object-url';

const PROBE_TIMEOUT_MS = 10_000;

/**
 * Duration of an audio file in seconds via `<audio>` metadata, or null when
 * the browser cannot decode it. MediaRecorder WebM has no duration header, so
 * Chromium first reports Infinity; seeking past the end makes it scan the file
 * and report the real length. In-app recordings are delivered as that WebM, and
 * without a length the 75 s cap and the long-reference transcript rules were
 * skipped (#4728).
 */
function metadataDuration(file: Blob): Promise<number | null> {
  return new Promise((resolve) => {
    const url = createObjectUrl(file);
    if (!url || typeof Audio === 'undefined') {
      resolve(null);
      return;
    }
    const audio = new Audio();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let settled = false;
    const finish = (value: number | null): void => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      audio.removeEventListener('durationchange', onDurationChange);
      audio.removeAttribute('src');
      revokeObjectUrl(url);
      resolve(value);
    };
    timer = setTimeout(() => finish(null), PROBE_TIMEOUT_MS);
    const onDurationChange = (): void => {
      if (Number.isFinite(audio.duration)) finish(audio.duration);
    };
    audio.addEventListener(
      'loadedmetadata',
      () => {
        if (Number.isFinite(audio.duration)) {
          finish(audio.duration);
          return;
        }
        if (audio.duration !== Infinity) {
          finish(null);
          return;
        }
        audio.addEventListener('durationchange', onDurationChange);
        audio.currentTime = Number.MAX_SAFE_INTEGER;
      },
      { once: true },
    );
    audio.addEventListener('error', () => finish(null), { once: true });
    audio.preload = 'metadata';
    audio.src = url;
  });
}

// MP3 headers can include encoder delay and padding on both ends. Two seconds
// covers both 12-bit trim counts even at MP3's lowest sample rate (8 kHz).
const MP3_BOUNDARY_WINDOW_SECONDS = 2;
// A 77-second 320 kb/s MP3 is about 3 MB. Allow artwork, but avoid handing
// arbitrarily large or mislabeled files to the whole-file Web Audio decoder.
const MAX_MP3_PROBE_BYTES = 16 * 1024 * 1024;

export async function probeAudioDuration(file: File, limit: number): Promise<number | null> {
  const seconds = await metadataDuration(file);
  if (
    seconds === null ||
    Math.abs(seconds - limit) > MP3_BOUNDARY_WINDOW_SECONDS ||
    file.size > MAX_MP3_PROBE_BYTES ||
    !(/^audio\/(?:mpeg|(?:x-)?mp3)$/i.test(file.type) || /\.mp3$/i.test(file.name))
  )
    return seconds;

  try {
    // 48 kHz is at least the source rate for every MP3. One source sample
    // beyond the limit still counts even when the user's audio output is 44.1 kHz.
    const buffer = await decodeToMonoLowRate(file, 48000);
    return buffer.duration;
  } catch {
    return seconds;
  }
}
