import { preferredTranscript } from '@shared/utils/transcriptionFormat';
import type { TranscriptEntry } from '@shared/utils/transcriptionsStore';

export function historyMatch(entry: TranscriptEntry, query: string) {
  const text = preferredTranscript(entry);
  if (!query) return { text, index: -1 };
  for (const source of [text, entry.refined_text, entry.text]) {
    if (!source) continue;
    const index = source.toLocaleLowerCase().indexOf(query.toLocaleLowerCase());
    if (index >= 0) return { text: source, index };
  }
  return entry.language?.toLocaleLowerCase().includes(query.toLocaleLowerCase())
    ? { text, index: -1 }
    : null;
}

export function HistoryPreview({ entry, query }: { entry: TranscriptEntry; query: string }) {
  const match = historyMatch(entry, query);
  if (!match || match.index < 0) return preferredTranscript(entry);
  const { text, index } = match;
  const start = Math.max(0, index - 12);
  return (
    <>
      {start > 0 && '…'}
      {text.slice(start, index)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {text.slice(index, index + query.length)}
      </mark>
      {text.slice(index + query.length)}
    </>
  );
}
