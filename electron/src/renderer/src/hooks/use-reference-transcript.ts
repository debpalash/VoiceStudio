import { useEffect, useState } from 'react';
import { apiJson, ApiError } from '@/lib/api/client';
import { ASR_DISABLED } from '@/lib/speech-to-text';
import { cloneSettingsStore, setCloneSetting } from '@/lib/store/clone-settings';
import { beginAppActivity } from '@/lib/app-activity';

/**
 * The existing capture endpoint preflights installed models and honors the selected ASR engine.
 *
 * `skip`: the active engine keeps only part of this clip and picks that part
 * itself (#2281). A whole-clip transcript would not match what it keeps — and
 * OmniVoice rejects one outright — so leave the transcript to the engine.
 * When `skip` turns true after this hook already filled the transcript (the
 * engine list loaded late, or the user switched engines), that machine
 * transcript is cleared; a transcript the user edited is kept.
 */
export interface RecommendedAsrModel {
  repo_id: string;
  label: string;
  size_gb: number;
}

// The original draft survives navigation and owns the automatic transcript
// across both audio variants. Discarding the File releases its entry.
const automaticText = new WeakMap<File, string>();

export function useReferenceTranscript(
  file: File | null,
  { skip = false, identity = file }: { skip?: boolean; identity?: File | null } = {},
) {
  const [state, setState] = useState<'idle' | 'busy' | 'ready' | 'unavailable' | 'off' | 'failed'>(
    'idle',
  );
  const [attempt, setAttempt] = useState(0);
  // The model the backend offers when none is installed (hardware-aware).
  const [recommended, setRecommended] = useState<RecommendedAsrModel | null>(null);
  useEffect(() => {
    if (skip && identity) {
      if (cloneSettingsStore.state.refText === automaticText.get(identity))
        setCloneSetting('refText', '');
      automaticText.delete(identity);
    }
    if (!file || skip) {
      setState('idle');
      return;
    }
    if (cloneSettingsStore.state.refText.trim()) {
      setState('ready');
      return;
    }
    const controller = new AbortController();
    const finishActivity = beginAppActivity('transcription');
    const before = cloneSettingsStore.state.refText;
    setState('busy');
    setRecommended(null);
    void (async () => {
      try {
        const body = new FormData();
        body.set('audio', file);
        body.set('mode', 'reference');
        body.set('refine', 'false');
        const result = await apiJson<{ text: string }>('/transcribe', {
          method: 'POST',
          body,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (
          !cloneSettingsStore.state.selectedProfileId &&
          cloneSettingsStore.state.refText === before
        ) {
          const text = result.text.trim();
          setCloneSetting('refText', text);
          if (identity) automaticText.set(identity, text);
        }
        setState('ready');
      } catch (error) {
        if (!controller.signal.aborted) {
          const detail = error instanceof ApiError ? error.payload?.detail : null;
          const missing =
            detail &&
            typeof detail === 'object' &&
            'error' in detail &&
            detail.error === 'asr_model_missing' &&
            !('reason' in detail && detail.reason === 'verification_failed');
          const offer = missing
            ? (detail as { recommended?: Partial<RecommendedAsrModel> }).recommended
            : null;
          setRecommended(
            offer && typeof offer.repo_id === 'string' && typeof offer.label === 'string'
              ? { repo_id: offer.repo_id, label: offer.label, size_gb: Number(offer.size_gb) || 0 }
              : null,
          );
          const off =
            detail &&
            typeof detail === 'object' &&
            'error' in detail &&
            detail.error === ASR_DISABLED;
          setState(off ? 'off' : missing ? 'unavailable' : 'failed');
        }
      } finally {
        finishActivity();
      }
    })();
    return () => {
      controller.abort();
      finishActivity();
    };
  }, [file, attempt, skip, identity]);
  return { state, recommended, retry: () => setAttempt((value) => value + 1) };
}
