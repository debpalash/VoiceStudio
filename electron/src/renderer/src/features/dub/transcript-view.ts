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
