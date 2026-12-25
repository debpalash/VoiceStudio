import { apiJson } from '@/lib/api/client';
import { queryClient, queryKeys } from '@/lib/query';

/** The backend's refusal while the user has speech to text turned off (#4959). */
export const ASR_DISABLED = 'asr_disabled';

const AFFECTED_KEYS = [
  queryKeys.engines[0],
  'transcription-readiness',
  'loaded-models',
  'sidebar-model-status',
  'performance-profile',
];

/** Turn speech to text on or off; the engine, model and files are kept. */
export async function setSpeechToText(enabled: boolean, client = queryClient) {
  await apiJson('/engines/asr/enabled', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  await Promise.all(AFFECTED_KEYS.map((key) => client.invalidateQueries({ queryKey: [key] })));
}
