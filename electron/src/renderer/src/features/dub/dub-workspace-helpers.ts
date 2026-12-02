export const LIVE_PREVIEW_KEY = 'voicestudio.dubLivePreview';
import { TRANSLATION_TARGET_LABELS } from '@/lib/translation-targets';
import type { mirrorDubSourceDelivery } from './dub-session';

// Targets include translate-and-speak-only languages (Kabyle, Uyghur).
export const targetOptions = TRANSLATION_TARGET_LABELS;

export type MirrorNotice = {
  tone: 'error' | 'success' | 'info';
  key: string;
  params: Record<string, unknown>;
};

export function describeMirrorOutcome(
  outcome: Awaited<ReturnType<typeof mirrorDubSourceDelivery>>,
  failureMessage: string,
): MirrorNotice {
  const state =
    outcome === null
      ? 'failed'
      : outcome.applied > 0
        ? 'applied'
        : outcome.measured === 0
          ? 'insufficient'
          : 'unchanged';
  const notices = {
    failed: {
      tone: 'error',
      key: 'dub_workflow.mirror_failed',
      params: { message: failureMessage },
    },
    applied: {
      tone: 'success',
      key: 'dub_workflow.mirror_applied',
      params: { count: outcome?.applied ?? 0 },
    },
    insufficient: {
      tone: 'info',
      key: 'dub_workflow.mirror_insufficient',
      params: {},
    },
    unchanged: { tone: 'info', key: 'dub_workflow.mirror_none', params: {} },
  } satisfies Record<typeof state, MirrorNotice>;
  return notices[state];
}
