import { FAILURE_CATALOG, isFailureTopic } from './failureCatalog.ts';

/** Translate known diagnostic topics, never a translation key supplied by a server. */
export function generationFailureMessage(
  value: unknown,
  translate: (key: string) => string,
): string | undefined {
  if (!value || typeof value !== 'object') return undefined;
  // Stable transcription failure codes (backend/core/public_errors.py): the
  // backend sends fixed English text, the app shows the localized equivalent.
  switch ((value as { code?: unknown }).code) {
    case 'transcription_media_tool':
      return translate('tts_errors.transcription_media_tool');
    case 'transcription_disk_full':
      return translate('tts_errors.disk_full');
    case 'transcription_pipe_lost':
      return translate('tts_errors.transcription_pipe_lost');
    case 'backend_connection_lost':
      // Sent by the desktop proxy (main/protocol.ts), not the backend.
      return translate('tts_errors.backend_connection_lost');
    case 'reference_transcript_required':
      return translate('tts_errors.reference_transcript_required');
  }
  // Voice conversion uses the error field for its structured failures.
  switch ((value as { error?: unknown }).error) {
    case 'singing_rvc_busy':
      return translate('modelSettings.localModelBusy');
    case 'singing_conversion_timeout':
      return translate('convert.singing_timeout');
  }
  // Every diagnosed class has a catalog message (failureCatalog.ts).
  const topic = (value as { docs_topic?: unknown }).docs_topic;
  return isFailureTopic(topic) ? translate(FAILURE_CATALOG[topic].messageKey) : undefined;
}
