export interface ParsedLine {
  speaker: string;
  text: string;
}
export function normalizeSpeaker(raw: string): string;
export function hasSpeakerTags(text: string): boolean;
export function parseTaggedScript(text: string): ParsedLine[];
export function parseScript(text: string): ParsedLine[];
export function pronounReference(name: string | null | undefined): 'first' | 'other' | null;
