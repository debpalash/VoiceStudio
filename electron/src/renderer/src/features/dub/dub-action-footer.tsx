import { useTranslation } from 'react-i18next';
import { useLanguageName } from '@/lib/use-language-name';
import { ChevronDownIcon, ChevronUpIcon, PlayIcon } from 'lucide-react';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { Button } from '@/components/ui/button';
import type { TtsReadinessBlocker } from '@/hooks/use-tts-readiness';
import { cancelDub, type DubSession } from './dub-session';
import { DubProgressDetails, useElapsedSeconds } from './dub-progress-details';
import { useStickyOpen } from '@/hooks/use-sticky-open';
import { useStore } from '@tanstack/react-store';
import { translationActivity, translationDock } from './translation-activity';

export interface DubActionFooterProps {
  session: DubSession;
  busy: boolean;
  code: string | undefined;
  stage: string;
  progressPercent: number | null;
  incrementalPlan: { stale: string[]; fresh: string[] } | null;
  generateTargets: (regenOnly?: string[]) => void;
  batchTargetCount: number;
  ttsBlocker: TtsReadinessBlocker;
  batchTranslationBlock: string | undefined;
  batchTranslationsReady: boolean;
  textReady: boolean;
}

export function DubActionFooter({
  session,
  busy,
  code,
  stage,
  progressPercent,
  incrementalPlan,
  generateTargets,
  batchTargetCount,
  ttsBlocker,
  batchTranslationBlock,
  batchTranslationsReady,
  textReady,
}: DubActionFooterProps) {
  const { t } = useTranslation();
  const languageName = useLanguageName();
  const [detailsOpen, toggleDetails] = useStickyOpen('voicestudio.dub-progress-open');
  const elapsed = useElapsedSeconds(busy);
  const dockShown = useStore(translationDock, (state) => state.visible);
  const agentTranslating = useStore(translationActivity, (state) =>
    state.runs.some(
      (run) =>
        run.status === 'running' && run.purpose === 'translate' && run.jobId === session.jobId,
    ),
  );
  // Why the buttons below are grey, shown on hover and to screen readers.
  const blocked = firstReason([
    [Boolean(session.recovery), t('disabledReason.recovery_pending')],
    [!code, t('disabledReason.language_required')],
    [ttsBlocker === 'engine', t('engines.none_ready_title')],
    [ttsBlocker !== null, t('capture.model_loading')],
  ]);
  const batchBlocked =
    blocked ??
    batchTranslationBlock ??
    (!batchTranslationsReady && !textReady && session.segments.some((s) => !s.text.trim())
      ? t('disabledReason.text_required')
      : null);
  // The translation dock just below already shows this run's status, progress and Cancel.
  if (busy && dockShown && agentTranslating && session.phase === 'translating') return null;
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
                ? `${session.batchProgress.current}/${session.batchProgress.total} · ${languageName(session.batchProgress.language)} · `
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
          {batchTargetCount > 1 && (
            <DisabledReason reason={batchBlocked}>
              {(describedBy) => (
                <Button
                  variant="outline"
                  disabled={Boolean(batchBlocked)}
                  aria-describedby={describedBy}
                  onClick={() => generateTargets()}
                >
                  <PlayIcon />
                  {t('dub.generate_dub_multi', { count: batchTargetCount })}
                </Button>
              )}
            </DisabledReason>
          )}
          {session.phase === 'done' && Boolean(incrementalPlan?.stale.length) && (
            <DisabledReason reason={blocked}>
              {(describedBy) => (
                <Button
                  variant="secondary"
                  disabled={Boolean(blocked)}
                  aria-describedby={describedBy}
                  onClick={() => void generateTargets(incrementalPlan?.stale)}
                >
                  <PlayIcon />
                  {t('dub.regen_changed', {
                    count: incrementalPlan?.stale.length || 0,
                  })}
                </Button>
              )}
            </DisabledReason>
          )}
        </>
      )}
    </footer>
  );
}
