import type { Dispatch, SetStateAction, RefObject } from 'react';
import type { Virtualizer } from '@tanstack/react-virtual';
import type { DubSession } from './dub-session';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import type { ReviewMode } from '@/hooks/use-review-mode';
import { dubCheckpoint } from './checkpoint-banner';
import { useMemo, useCallback, useEffect } from 'react';
import { castSpeakers } from '@shared/utils/segments';
import { useSegmentFind } from './use-segment-find';
import {
  multiLangTargets,
  hasCompleteTranslation,
  translationProgressByCode,
} from '@shared/utils/multiLang';
import { getBridge } from '@/components/bridge';
import { type RepairAgentId } from '../../../../preload/index.d';
import { DEFAULT_TRANSLATION_AGENT_KEY } from './dub-action-footer';
import { DEFAULT_REPAIR_AGENT_KEY } from '@/lib/repair-agent-events';

export interface DubBatchProgressInput {
  session: NoInfer<DubSession>;
  reviewMode: ReviewMode;
  dismissedCheckpoints: Set<string>;
  segmentVirtualizer: Virtualizer<HTMLDivElement, Element>;
  code: string | undefined;
  setSelectedSegmentId: Dispatch<SetStateAction<string | null>>;
  target: string;
  setTranslationAgentsLoading: Dispatch<SetStateAction<boolean>>;
  setTranslationAgents: Dispatch<SetStateAction<RepairAgentInfo[]>>;
  setTranslationAgent: Dispatch<SetStateAction<RepairAgentId>>;
  lastEngineQuality: RefObject<'fast' | 'autofit' | 'cinematic'>;
}

/** Segment find, batch targets and per-language translation progress. */
export function useDubBatchProgress({
  session,
  reviewMode,
  dismissedCheckpoints,
  segmentVirtualizer,
  code,
  setSelectedSegmentId,
  target,
  setTranslationAgentsLoading,
  setTranslationAgents,
  setTranslationAgent,
  lastEngineQuality,
}: DubBatchProgressInput) {
  const checkpoint = dubCheckpoint(session, reviewMode, dismissedCheckpoints);
  const speakers = useMemo(() => castSpeakers(session.segments) as string[], [session.segments]);
  const scrollToSegmentRow = useCallback(
    (row: number) => segmentVirtualizer.scrollToIndex(row, { align: 'center' }),
    [segmentVirtualizer],
  );
  const find = useSegmentFind({
    segments: session.segments,
    targetCode: code,
    select: setSelectedSegmentId,
    scrollToRow: scrollToSegmentRow,
  });
  const batchTargets = multiLangTargets(
    target,
    code || '',
    session.narration?.enabled ? [] : session.multiTargets || [],
  );
  const batchNeedsTranslation =
    batchTargets.length > 1
      ? batchTargets.filter(
          ({ code }) =>
            (session.quality === 'agent' && !session.agentCli) ||
            !hasCompleteTranslation(session.segments, code),
        )
      : [];
  const batchTranslationsReady = batchTargets.length > 1 && batchNeedsTranslation.length === 0;
  useEffect(() => {
    const repair = getBridge()?.repair;
    if (!repair) {
      setTranslationAgentsLoading(false);
      return;
    }
    void repair
      .list()
      .then((agents) => {
        setTranslationAgents(agents);
        const available = agents.filter((agent) => agent.available);
        let remembered: RepairAgentId | null = null;
        try {
          remembered = (localStorage.getItem(DEFAULT_TRANSLATION_AGENT_KEY) ||
            localStorage.getItem(DEFAULT_REPAIR_AGENT_KEY)) as RepairAgentId | null;
        } catch {
          // Storage can be unavailable in hardened renderer contexts.
        }
        const next = available.find((agent) => agent.id === remembered) || available[0];
        if (next) setTranslationAgent(next.id);
      })
      .catch(() => setTranslationAgents([]))
      .finally(() => setTranslationAgentsLoading(false));
  }, []);
  useEffect(() => {
    if (session.quality !== 'agent') lastEngineQuality.current = session.quality;
  }, [session.quality]);
  const activeTranslationProgress = code
    ? translationProgressByCode(session.segments, [{ lang: target, code }])[code]
    : { ready: 0, total: 0 };
  return {
    checkpoint,
    speakers,
    find,
    batchTargets,
    batchNeedsTranslation,
    batchTranslationsReady,
    activeTranslationProgress,
  };
}
