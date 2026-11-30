import type { DubSession } from './dub-session';
import type { PerformanceProfileState } from '@/hooks/use-performance-profile';
import { useMemo } from 'react';
import { dubGuideState } from './dub-project-guide';

export interface DubIncrementalPlanInput {
  code: string | undefined;
  session: NoInfer<DubSession>;
  target: string;
  performance: PerformanceProfileState | undefined;
  incrementalResult: { scope: object; stale: string[]; fresh: string[] } | null;
}

/** Incremental regeneration scope and the workflow guide state. */
export function useDubIncrementalPlan({
  code,
  session,
  target,
  performance,
  incrementalResult,
}: DubIncrementalPlanInput) {
  const fingerprints = code ? session.fingerprintsByLang?.[code] : undefined;
  const incrementalScope = useMemo(
    () => ({ code, target }),
    [
      code,
      target,
      session.jobId,
      session.phase,
      session.segments,
      fingerprints,
      session.voiceMatch,
      session.speed,
      session.steps,
      session.guidance,
      performance?.effective?.tts,
      performance?.selections?.tts?.engine,
      session.instruct,
      session.narration?.enabled,
    ],
  );
  const incrementalPlan = incrementalResult?.scope === incrementalScope ? incrementalResult : null;
  const guide = dubGuideState(
    session,
    code,
    session.phase === 'done' ? incrementalPlan?.stale : undefined,
  );
  const narrationPending = Boolean(session.narration?.enabled && !guide.completed[3]);
  return { fingerprints, incrementalScope, incrementalPlan, guide, narrationPending };
}
