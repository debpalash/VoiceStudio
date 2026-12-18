import { queryPattern } from '../dub/segment-find';
import { preferredTranscript } from '@shared/utils/transcriptionFormat';
import type { TranscriptEntry } from '@shared/utils/transcriptionsStore';

export function historyMatch(entry: TranscriptEntry, query: string) {
  const text = preferredTranscript(entry);
  const pattern = queryPattern(query);
  if (!pattern) return { text, index: -1, end: -1 };
  for (const source of [text, entry.refined_text, entry.text]) {
    if (!source) continue;
    const match = pattern.exec(source);
    if (match) return { text: source, index: match.index, end: pattern.lastIndex };
  }
  return entry.language && pattern.test(entry.language)
    ? { text, index: -1, end: -1 }
    : null;
}

export function HistoryPreview({ entry, query }: { entry: TranscriptEntry; query: string }) {
  const match = historyMatch(entry, query);
  if (!match || match.index < 0) return preferredTranscript(entry);
  const { text, index, end } = match;
  const start = Math.max(0, index - 12);
  return (
    <>
      {start > 0 && '…'}
      {text.slice(start, index)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {text.slice(index, end)}
      </mark>
      {text.slice(end)}
    </>
  );
}
