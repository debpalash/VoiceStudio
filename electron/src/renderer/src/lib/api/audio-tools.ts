import { apiFetch } from './client';

export async function processAudioFile(
  action: string,
  file: File,
  signal: AbortSignal,
  removeHum = false,
): Promise<Blob> {
  const body = new FormData();
  body.append('audio', file);
  if (action === 'cleanup' && removeHum) body.append('remove_hum', 'true');
  const response = await apiFetch('/tools/audio/' + action, { method: 'POST', body, signal });
  return response.blob();
}
