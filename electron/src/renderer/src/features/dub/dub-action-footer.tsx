import { useTranslation } from 'react-i18next';
import { ChevronDownIcon, ChevronUpIcon, PlayIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';
import type { TtsReadinessBlocker } from '@/hooks/use-tts-readiness';
import { cancelDub, type DubSession } from './dub-session';
import { DubProgressDetails, useElapsedSeconds } from './dub-progress-details';
import { useStickyOpen } from '@/hooks/use-sticky-open';
import { DubTranslateButton } from './dub-translate-button';

export { DEFAULT_TRANSLATION_AGENT_KEY } from './dub-translate-button';

export interface DubActionFooterProps {
  session: DubSession;
  busy: boolean;
  code: string | undefined;
  stage: string;
  progressPercent: number | null;
  incrementalPlan: { stale: string[]; fresh: string[] } | null;
  translationReady: boolean;
  selectedTranslationAgent: RepairAgentInfo | undefined;
  availableTranslationAgents: RepairAgentInfo[];
  translationAgent: RepairAgentId;
  setTranslationAgent: (agent: RepairAgentId) => void;
  translationAgentsLoading: boolean;
  llmSkillsPending: boolean;
  llmAgentReady: boolean;
  translateTargets: (forceAgent?: boolean) => Promise<void>;
  generateTargets: (regenOnly?: string[]) => void;
  batchTargetCount: number;
  ttsBlocker: TtsReadinessBlocker;
  batchTranslationBlock: string | undefined;
  batchTranslationsReady: boolean;
  textReady: boolean;
  /** The engine quality to return to when the translator leaves the agent. */
  engineQuality: 'fast' | 'autofit' | 'cinematic';
}

export function DubActionFooter({
  session,
  busy,
  code,
  stage,
  progressPercent,
  incrementalPlan,
  translationReady,
  selectedTranslationAgent,
  availableTranslationAgents,
  translationAgent,
  setTranslationAgent,
  translationAgentsLoading,
  llmSkillsPending,
  llmAgentReady,
  translateTargets,
  generateTargets,
  batchTargetCount,
  ttsBlocker,
  batchTranslationBlock,
  batchTranslationsReady,
  textReady,
  engineQuality,
}: DubActionFooterProps) {
  const { t } = useTranslation();
  const [detailsOpen, toggleDetails] = useStickyOpen('voicestudio.dub-progress-open');
  const elapsed = useElapsedSeconds(busy);
  return (
    <footer className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-border/50 px-4 py-2">
      {busy ? (
        <>
          {detailsOpen && (
            <DubProgressDetails
              id="dub-progress-details"
              session={session}
              stage={stage}
              percent={progressPercent}
              elapsed={elapsed}
            />
          )}
          <button
            type="button"
            aria-expanded={detailsOpen}
            aria-controls={detailsOpen ? 'dub-progress-details' : undefined}
            title={t('common.details')}
            onClick={toggleDetails}
            className="mr-auto flex min-w-0 items-center gap-1.5 rounded text-start text-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            {detailsOpen ? (
              <ChevronDownIcon aria-hidden="true" className="size-4 shrink-0" />
            ) : (
              <ChevronUpIcon aria-hidden="true" className="size-4 shrink-0" />
            )}
            <span role="status">
              {session.batchProgress
                ? `${session.batchProgress.current}/${session.batchProgress.total} · ${session.batchProgress.language} · `
                : ''}
              {t(stage)}
              {progressPercent !== null
                ? ` ${Math.max(0, Math.min(100, Math.round(progressPercent)))}%`
                : ''}
            </span>
          </button>
          <Button
            variant="outline"
            disabled={session.phase === 'importing'}
            onClick={() => void cancelDub()}
          >
            {t('common.cancel')}
          </Button>
        </>
      ) : (
        <>
          {session.phase === 'done' && incrementalPlan && (
            <span className="mr-auto text-xs text-muted-foreground">
              {incrementalPlan.stale.length
                ? t('dub.segments_changed', {
                    count: incrementalPlan.stale.length,
                  })
                : t('dub.all_up_to_date', {
                    count: incrementalPlan.fresh.length,
                  })}
            </span>
          )}
          {!session.narration?.enabled && (
            <DubTranslateButton
              session={session}
              busy={busy}
              code={code}
              translationReady={translationReady}
              selectedTranslationAgent={selectedTranslationAgent}
              availableTranslationAgents={availableTranslationAgents}
              translationAgent={translationAgent}
              setTranslationAgent={setTranslationAgent}
              translationAgentsLoading={translationAgentsLoading}
              llmSkillsPending={llmSkillsPending}
              llmAgentReady={llmAgentReady}
              translateTargets={translateTargets}
              engineQuality={engineQuality}
            />
          )}
          {batchTargetCount > 1 && (
            <Button
              variant="outline"
              disabled={
                Boolean(session.recovery) ||
                ttsBlocker !== null ||
                !code ||
                Boolean(batchTranslationBlock) ||
                (!batchTranslationsReady &&
                  !textReady &&
                  session.segments.some((s) => !s.text.trim()))
              }
              onClick={() => generateTargets()}
            >
              <PlayIcon />
              {t('dub.generate_dub_multi', { count: batchTargetCount })}
            </Button>
          )}
          {session.phase === 'done' && Boolean(incrementalPlan?.stale.length) && (
            <Button
              variant="secondary"
              disabled={Boolean(session.recovery) || ttsBlocker !== null || !code}
              onClick={() => void generateTargets(incrementalPlan?.stale)}
            >
              <PlayIcon />
              {t('dub.regen_changed', {
                count: incrementalPlan?.stale.length || 0,
              })}
            </Button>
          )}
        </>
      )}
    </footer>
  );
}
