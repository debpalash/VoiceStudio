import { useEffect } from 'react';

/** How the Dubbing transcript shows its lines; remembered between sessions. */
export type TranscriptView = 'list' | 'timeline';

const KEY = 'voicestudio.dub.transcriptView';

export function readTranscriptView(): TranscriptView {
  try {
    return localStorage.getItem(KEY) === 'timeline' ? 'timeline' : 'list';
  } catch {
    return 'list';
  }
}

export function storeTranscriptView(view: TranscriptView): void {
  try {
    localStorage.setItem(KEY, view);
  } catch {
    // The choice still applies for this session.
  }
}

/**
 * Timeline rows have no editor, so opening a line's text or options from
 * elsewhere (the picture's Edit, an issue's Fix, Review) returns to the list
 * on that line instead of opening something that never appears.
 */
export function useListForOpenLine(
  view: TranscriptView,
  openId: string | null | undefined,
  showList: (id: string) => void,
): void {
  useEffect(() => {
    if (view === 'timeline' && openId) showList(openId);
    // Only a newly opened line switches; switching to Timeline closes nothing.
  }, [openId]);
}
