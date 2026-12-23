import { apiJson } from './client';
import { acquireSynthesis } from '@/lib/synthesis-lock';
import { tr } from '@/lib/i18n-text';
import { beginAppActivity } from '@/lib/app-activity';
export interface ConvertResult {
  id: string;
  audio_url: string;
  text: string;
  duration_s: number;
  gen_time_s: number;
  /** Engine that converted the recording (Keep my delivery only). */
  engine?: string;
  /** Video with the new voice (video sources only; null when it fell back to audio). */
  video_url?: string | null;
  /** Fallbacks taken on a video swap: `no_separation`, `no_background`, `audio_only`. */
  notes?: string[];
  message?: string;
}
export function fetchSingingStatus(signal?: AbortSignal): Promise<{ available: boolean }> {
  return apiJson('/convert/singing/status', { signal });
}

export async function convertSinging(audio: File, signal: AbortSignal): Promise<ConvertResult> {
  signal.throwIfAborted();
  const release = acquireSynthesis();
  if (!release) throw new Error(tr('tts_errors.generation_in_progress'));
  const finishActivity = beginAppActivity('synthesis');
  try {
    const body = new FormData();
    body.append('audio', audio);
    return await apiJson<ConvertResult>('/convert/singing', { method: 'POST', body, signal });
  } finally {
    finishActivity();
    release();
  }
}

export async function convertSpeech(
  audio: File,
  profileId: string,
  matchDuration: boolean,
  signal: AbortSignal,
  language = 'Auto',
  keepDelivery = false,
): Promise<ConvertResult> {
  signal.throwIfAborted();
  const release = acquireSynthesis();
  if (!release) throw new Error(tr('tts_errors.generation_in_progress'));
  const finishActivity = beginAppActivity('synthesis');
  try {
    const body = new FormData();
    body.append('audio', audio);
    body.append('profile_id', profileId);
    body.append('match_duration', matchDuration ? '1' : '0');
    if (language !== 'Auto') body.append('language', language);
    if (keepDelivery) body.append('keep_delivery', '1');
    return await apiJson<ConvertResult>('/convert', { method: 'POST', body, signal });
  } finally {
    finishActivity();
    release();
  }
}
