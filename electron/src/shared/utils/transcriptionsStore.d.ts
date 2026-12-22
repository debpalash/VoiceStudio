export interface TranscriptSegment {
  start?: number | null;
  end?: number | null;
  text: string;
  speaker?: string;
  words?: { word: string; start: number; end: number }[];
}
export interface TranscriptEntry {
  id: number;
  text: string;
  refined_text?: string;
  edited_text?: string;
  language: string;
  duration_s: number;
  segments: TranscriptSegment[];
  /** Explicit recognition timing provenance; absent on ambiguous legacy history. */
  timestamps_available?: boolean;
  speakers?: string[];
  timestamp: string;
  /** The retained request that produced this row, so it is saved only once. */
  request_id?: string;
}
export const TRANSCRIPTIONS_KEY: string;
export const TRANSCRIPTION_EVENT: string;
export function loadTranscriptions(): TranscriptEntry[];
export function addTranscription(entry: Partial<TranscriptEntry>): TranscriptEntry;
export function subscribeTranscriptions(listener: (entries: TranscriptEntry[]) => void): () => void;
export function removeTranscription(id: number): void;
export function saveTranscriptEdit(entry: TranscriptEntry, text: string): void;
