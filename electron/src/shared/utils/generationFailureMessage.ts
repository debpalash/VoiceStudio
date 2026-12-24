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
    case 'asr_disabled':
      return translate('asr_missing.off');
    case 'singing_rvc_busy':
      return translate('modelSettings.localModelBusy');
    case 'singing_conversion_timeout':
      return translate('convert.singing_timeout');
    case 'singing_setup_unavailable':
    case 'singing_conversion_failed':
      return translate('convert.singing_setup_error');
    case 'singing_invalid_recording':
      return translate('convert.singing_invalid_recording');
    case 'singing_recording_too_long':
      return translate('convert.singing_recording_too_long');
    case 'singing_upload_too_large':
      return translate('workflowRun.invalid_media');
  }
  // Every diagnosed class has a catalog message (failureCatalog.ts).
  const topic = (value as { docs_topic?: unknown }).docs_topic;
  // The same class covers "no model installed" and "turned off by the user";
  // only the backend's own sentence tells them apart.
  if (topic === 'REFERENCE_STT_MISSING' && saysSpeechToTextIsOff(value))
    return translate('asr_missing.off');
  return isFailureTopic(topic) ? translate(FAILURE_CATALOG[topic].messageKey) : undefined;
}

/** Part of `_ReferenceAsrTurnedOff`'s sentence (omnivoice/models/omnivoice.py). */
const SPEECH_TO_TEXT_OFF = 'because speech to text is turned off';

function saysSpeechToTextIsOff(value: object): boolean {
  return Object.values(value).some(
    (part) => typeof part === 'string' && part.toLowerCase().includes(SPEECH_TO_TEXT_OFF),
  );
}
