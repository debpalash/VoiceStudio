import { Menu } from '@base-ui/react/menu';
import { useTranslation } from 'react-i18next';
import {
  ChevronDownIcon,
  ChevronUpIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  PlayIcon,
  WandSparklesIcon,
} from 'lucide-react';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { Button, buttonVariants } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';
import type { TtsReadinessBlocker } from '@/hooks/use-tts-readiness';
import { cancelDub, type DubSession } from './dub-session';
import { DubProgressDetails, useElapsedSeconds } from './dub-progress-details';
import { useStickyOpen } from '@/hooks/use-sticky-open';

export const DEFAULT_TRANSLATION_AGENT_KEY = 'voicestudio.defaultTranslationAgent';

export interface DubActionFooterProps {
  session: DubSession;
  busy: boolean;
  code: string | undefined;
  stage: string;
  progressPercent: number | null;
  incrementalPlan: { stale: string[]; fresh: string[] } | null;
  translationReady: boolean;
  translationBlock: string;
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
}

export function DubActionFooter({
  session,
  busy,
  code,
  stage,
  progressPercent,
  incrementalPlan,
  translationReady,
  translationBlock,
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
            <>
              {session.quality !== 'agent' && (
                <DisabledReason
                  reason={firstReason([
                    [Boolean(session.recovery), t('disabledReason.recovery_pending')],
                    [!session.segments.length, t('disabledReason.segments_required')],
                    [!code, t('disabledReason.language_required')],
                    [!translationReady, t('disabledReason.translation_not_ready')],
                  ])}
                >
                  {(describedBy) => (
                    <Button
                      variant="outline"
                      disabled={
                        Boolean(session.recovery) ||
                        !session.segments.length ||
                        !code ||
                        !translationReady
                      }
                      aria-describedby={describedBy}
                      onClick={() => void translateTargets()}
                    >
                      <LanguagesIcon />
                      {t(
                        code && hasCompleteTranslation(session.segments, code)
                          ? 'dub.retranslate_all'
                          : 'dub.translate_all',
                      )}
                    </Button>
                  )}
                </DisabledReason>
              )}
              {selectedTranslationAgent ? (
                // Shrinks with a narrow sidebar: the label truncates instead of overflowing.
                <div className="flex min-w-0 max-w-full items-center">
                  <Button
                    data-slot="translate-with-agent"
                    variant={
                      session.agentCli === selectedTranslationAgent.id ? 'default' : 'outline'
                    }
                    className="min-w-0 shrink rounded-r-none border-primary/25 bg-primary/[0.06] text-foreground hover:bg-primary/10"
                    disabled={
                      Boolean(session.recovery) || !session.segments.length || !code || busy
                    }
                    title={t('dub.agent_cli_desc', {
                      agent: selectedTranslationAgent.label,
                    })}
                    onClick={() => void translateTargets(true)}
                  >
                    <WandSparklesIcon />
                    <span className="truncate">{t('dub.translate_with_agent')}</span>
                  </Button>
                  <Menu.Root>
                    <Menu.Trigger
                      aria-label={t('dub.choose_translation_agent')}
                      title={selectedTranslationAgent.label}
                      className={cn(
                        buttonVariants({
                          variant:
                            session.agentCli === selectedTranslationAgent.id
                              ? 'default'
                              : 'outline',
                          size: 'icon',
                        }),
                        'rounded-l-none border-l-0 border-primary/25 bg-primary/[0.06] hover:bg-primary/10',
                      )}
                    >
                      <ChevronDownIcon />
                    </Menu.Trigger>
                    <Menu.Portal>
                      <Menu.Positioner side="top" sideOffset={6} align="end" className="z-50">
                        <Menu.Popup className="cn-menu-target cn-menu-translucent min-w-44 rounded-lg p-1 surface-glass text-popover-foreground shadow-lg ring-1 ring-border outline-none">
                          {availableTranslationAgents.map((agent) => (
                            <Menu.Item
                              key={agent.id}
                              onClick={() => {
                                setTranslationAgent(agent.id);
                                try {
                                  localStorage.setItem(DEFAULT_TRANSLATION_AGENT_KEY, agent.id);
                                } catch {
                                  // The selection remains active for this session.
                                }
                              }}
                              className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                            >
                              <span
                                className={cn(
                                  'size-1.5 rounded-full',
                                  agent.id === translationAgent
                                    ? 'bg-primary'
                                    : 'bg-muted-foreground/40',
                                )}
                              />
                              <span>{agent.label}</span>
                              <span className="ml-auto max-w-32 truncate text-xs text-muted-foreground">
                                {agent.version}
                              </span>
                            </Menu.Item>
                          ))}
                        </Menu.Popup>
                      </Menu.Positioner>
                    </Menu.Portal>
                  </Menu.Root>
                </div>
              ) : translationAgentsLoading || llmSkillsPending ? (
                <Button data-slot="translate-with-agent" variant="outline" disabled>
                  <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
                  {t('dub.translate_with_agent')}
                </Button>
              ) : llmAgentReady ? (
                <DisabledReason reason={!translationReady ? translationBlock : undefined}>
                  {(describedBy) => (
                    <Button
                      data-slot="translate-with-agent"
                      variant={session.quality === 'agent' ? 'default' : 'outline'}
                      className="border-primary/25 bg-primary/[0.06] text-foreground hover:bg-primary/10"
                      disabled={
                        Boolean(session.recovery) ||
                        !session.segments.length ||
                        !code ||
                        busy ||
                        !translationReady
                      }
                      aria-describedby={describedBy}
                      title={translationReady ? t('dub.agent_quality_desc') : undefined}
                      onClick={() => void translateTargets(true)}
                    >
                      <WandSparklesIcon />
                      {t('dub.translate_with_agent')}
                    </Button>
                  )}
                </DisabledReason>
              ) : (
                <Button
                  data-slot="translate-with-agent"
                  variant="outline"
                  disabled
                  title={t('dub.no_local_agents')}
                >
                  <WandSparklesIcon />
                  {t('dub.translate_with_agent')}
                </Button>
              )}
            </>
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
