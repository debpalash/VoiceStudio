export interface LongformSpan {
  voice_id: string | null;
  text: string;
  pause_ms_after: number;
  speed: number | null;
  join?: 'paragraph' | 'continue';
  emotion?: string;
}
export interface LongformChapter {
  title: string;
  spans: LongformSpan[];
}
export const PAUSE_DEFAULT_MS: number;
export const PAUSE_MAX_MS: number;
export const EMOTION_MAX_CHARS: number;
export function roundHalfToEven(x: number): number;
export function pauseMilliseconds(text: string): number;
export function parseChapterBody(
  body: string,
  options?: { defaultVoice?: string | null; defaultSpeed?: number | null },
): LongformSpan[];
export function parseScriptToSpans(
  text: string,
  options?: { defaultVoice?: string | null; defaultSpeed?: number | null },
): LongformChapter[];
