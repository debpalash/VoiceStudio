import { historyMatch } from './history-preview';
import { beforeEach, expect, it, vi } from 'vitest';
import {
  addTranscription,
  saveTranscriptEdit,
  loadTranscriptions,
  TRANSCRIPTIONS_KEY,
  TRANSCRIPTION_EVENT,
} from '@shared/utils/transcriptionsStore';
import { formatTranscriptExport } from '@shared/utils/transcriptionFormat';
beforeEach(() => localStorage.clear());
it('preserves existing history and publishes a complete entry with nullable timings', () => {
  localStorage.setItem(TRANSCRIPTIONS_KEY, JSON.stringify([{ id: 1, text: 'Existing' }]));
  const listener = vi.fn();
  window.addEventListener(TRANSCRIPTION_EVENT, listener);
  try {
    const saved = addTranscription({
      text: 'New',
      segments: [{ text: 'New', start: null, end: null }],
    });
    expect(saved.segments[0].start).toBeNull();
    expect(loadTranscriptions().map((entry) => entry.text)).toEqual(['New', 'Existing']);
    expect(listener).toHaveBeenCalledOnce();
  } finally {
    window.removeEventListener(TRANSCRIPTION_EVENT, listener);
  }
});
it('keeps the existing 200-entry bound and recovers from malformed storage', () => {
  localStorage.setItem(TRANSCRIPTIONS_KEY, '{');
  expect(loadTranscriptions()).toEqual([]);
  localStorage.setItem(
    TRANSCRIPTIONS_KEY,
    JSON.stringify(Array.from({ length: 200 }, (_, id) => ({ id, text: 'Old' }))),
  );
  addTranscription({ text: 'Latest' });
  expect(loadTranscriptions()).toHaveLength(200);
  expect(loadTranscriptions()[0].text).toBe('Latest');
});

it('keeps raw and refined transcripts separately', () => {
  addTranscription({ text: 'um original', refined_text: 'Original.' });
  expect(loadTranscriptions()[0]).toMatchObject({ text: 'um original', refined_text: 'Original.' });
});

it('exports speaker-labelled text, merging consecutive segments of one speaker', () => {
  const entry = addTranscription({
    text: 'a b c',
    segments: [
      { start: 0, end: 1, text: 'a', speaker: 'Speaker 1' },
      { start: 1, end: 2, text: 'b', speaker: 'Speaker 1' },
      { start: 2, end: 3, text: 'c', speaker: 'Speaker 2' },
    ],
  });
  expect(formatTranscriptExport([entry])).toContain('Speaker 1: a b\nSpeaker 2: c');
  const plain = addTranscription({ text: 'plain', segments: [{ text: 'plain' }] });
  expect(formatTranscriptExport([plain])).toContain('\nplain\n');
});

it('keeps the cleaned transcript in the export when speaker labels exist', () => {
  const entry = addTranscription({
    text: 'raw a b',
    refined_text: 'Cleaned A B.',
    segments: [
      { start: 0, end: 1, text: 'a', speaker: 'Speaker 1' },
      { start: 1, end: 2, text: 'b', speaker: 'Speaker 2' },
    ],
  });
  const out = formatTranscriptExport([entry]);
  expect(out).toContain('Cleaned A B.\n\nSpeaker 1: a\nSpeaker 2: b');
});

it('preserves source versions, speaker labels and subtitles across edits and reset', () => {
  const entry = addTranscription({
    text: 'raw',
    refined_text: 'Cleaned.',
    timestamps_available: true,
    segments: [{ start: 0, end: 2, text: 'raw', speaker: 'Speaker 1' }],
  });
  const subtitles = formatTranscriptExport([entry], { format: 'srt' });
  saveTranscriptEdit(entry, 'Corrected.');
  const [edited] = loadTranscriptions();
  expect(edited).toEqual({ ...entry, edited_text: 'Corrected.' });
  expect(formatTranscriptExport([edited])).toContain('Corrected.\n\nSpeaker 1: raw');
  expect(formatTranscriptExport([edited], { format: 'srt' })).toBe(subtitles);
  expect(() => saveTranscriptEdit(entry, 'Stale')).toThrow();
  expect(() => saveTranscriptEdit(edited, '  ')).toThrow();
  saveTranscriptEdit(edited, 'Cleaned.');
  expect(loadTranscriptions()).toEqual([entry]);
});

it('does not recreate deleted entries or discard newly arrived dictations', () => {
  const old = addTranscription({ text: 'First' });
  const next = addTranscription({ text: 'Second' });
  saveTranscriptEdit(old, 'Revised');
  expect(loadTranscriptions()[0]).toEqual(next);
  localStorage.setItem(TRANSCRIPTIONS_KEY, '[]');
  expect(() => saveTranscriptEdit(next, 'Deleted')).toThrow();
  expect(loadTranscriptions()).toEqual([]);
});

it('reports the original transcript boundaries after a casing expansion', () => {
  const entry = addTranscription({ text: '\u0130 cats.' });
  expect(historyMatch(entry, 'CATS.')).toMatchObject({ index: 2, end: 7 });
  expect(historyMatch(entry, 'cats?')).toBeNull();
});
