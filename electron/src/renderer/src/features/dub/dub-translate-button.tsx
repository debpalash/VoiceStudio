import { Menu } from '@base-ui/react/menu';
import { useNavigate } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { ChevronUpIcon, LanguagesIcon, LoaderCircleIcon, WandSparklesIcon } from 'lucide-react';
import { DisabledReason, firstReason } from '@/components/disabled-reason';
import { Button, buttonVariants } from '@/components/ui/button';
import { apiJson } from '@/lib/api/client';
import { runRendererTask } from '@/lib/global-error-recovery';
import { cn } from '@/lib/utils';
import type { EngineSelectionResult } from '@/lib/engine-selection-feedback';
import {
  useTranslationEngines,
  type TranslationEngine,
} from '@/features/settings/translation-settings';
import { useSelection } from '@/features/settings/model-list/use-engine-select';
import { hasCompleteTranslation } from '@shared/utils/multiLang';
import type { RepairAgentId, RepairAgentInfo } from '../../../../preload/index.d';
import { setDubQuality, type DubSession } from './dub-session';
import { splitEngineName } from './dub-translation-panel';
import { DubTranslatorMenu, agentChoice, engineChoice } from './dub-translator-menu';
import { AGENT_ACCURACY, TIER_BAR, accuracyTier, engineAccuracy } from './dub-translator-rating';

export const DEFAULT_TRANSLATION_AGENT_KEY = 'voicestudio.defaultTranslationAgent';

type EngineQuality = 'fast' | 'autofit' | 'cinematic';

export interface DubTranslateButtonProps {
  session: DubSession;
  busy: boolean;
  code: string | undefined;
  translationReady: boolean;
  selectedTranslationAgent: RepairAgentInfo | undefined;
  availableTranslationAgents: RepairAgentInfo[];
  translationAgent: RepairAgentId;
  setTranslationAgent: (agent: RepairAgentId) => void;
  translationAgentsLoading: boolean;
  llmSkillsPending: boolean;
  llmAgentReady: boolean;
  translateTargets: (forceAgent?: boolean) => Promise<void>;
  /** The engine quality to return to when leaving the agent. */
  engineQuality: EngineQuality;
}

/**
 * One translate action in two parts: the picker on the left names the chosen
 * translator and opens its drop-up (every translator with its typical
 * accuracy, plus the engine's style and switches); Translate on the right runs
 * it. Choosing a translator only selects it; nothing starts.
 */
export function DubTranslateButton({
  session,
  busy,
  code,
  translationReady,
  selectedTranslationAgent,
  availableTranslationAgents,
  translationAgent,
  setTranslationAgent,
  translationAgentsLoading,
  llmSkillsPending,
  llmAgentReady,
  translateTargets,
  engineQuality,
}: DubTranslateButtonProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const engines = useTranslationEngines();
  const selection = useSelection('translation', ['translation-engines', 'performance-profile']);
  const activeEngine = engines.data?.engines.find((engine) => engine.id === engines.data?.active);
  const usingAgent = session.quality === 'agent';
  const agentReady = Boolean(selectedTranslationAgent) || llmAgentReady;
  const agentLoading = translationAgentsLoading || llmSkillsPending;
  const translator = usingAgent
    ? (selectedTranslationAgent?.label ?? t('dub.translator_agent'))
    : activeEngine
      ? splitEngineName(activeEngine.display_name)[0]
      : t('engineSidebar.translation');
  const reason = firstReason([
    [Boolean(session.recovery), t('disabledReason.recovery_pending')],
    [!session.segments.length, t('disabledReason.segments_required')],
    [!code, t('disabledReason.language_required')],
    [usingAgent && !agentReady && !agentLoading, t('dub.no_local_agents')],
    [!usingAgent && !translationReady, t('disabledReason.translation_not_ready')],
  ]);
  const Icon = usingAgent ? WandSparklesIcon : LanguagesIcon;
  const verb = t(
    code && hasCompleteTranslation(session.segments, code)
      ? 'dub.retranslate_all'
      : 'dub.translate',
  );

  const chooseEngine = (engine: TranslationEngine) => {
    setDubQuality(engineQuality);
    if (engine.id === engines.data?.active) return;
    void selection.run(() =>
      apiJson<EngineSelectionResult>('/engines/translation/select', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ engine_id: engine.id }),
      }),
    );
  };
  const chooseAgent = (agent?: RepairAgentInfo) => {
    setDubQuality('agent');
    if (!agent) return;
    setTranslationAgent(agent.id);
    try {
      localStorage.setItem(DEFAULT_TRANSLATION_AGENT_KEY, agent.id);
    } catch {
      // The choice still applies for this session.
    }
  };
  const choose = (value: string) => {
    const [kind, id] = [value.slice(0, value.indexOf(':')), value.slice(value.indexOf(':') + 1)];
    if (kind === 'agent') chooseAgent(availableTranslationAgents.find((agent) => agent.id === id));
    const engine = engines.data?.engines.find((item) => item.id === id);
    if (kind === 'engine' && engine) chooseEngine(engine);
  };
  const choice = usingAgent
    ? agentChoice(availableTranslationAgents.length ? translationAgent : '')
    : engineChoice(engines.data?.active ?? '');
  const accuracy = usingAgent ? AGENT_ACCURACY : activeEngine && engineAccuracy(activeEngine.id);
  const tier = accuracy === undefined ? undefined : accuracyTier(accuracy);
  const pickerLabel = tier
    ? `${t('about.translator')}, ${t('dub.translator_option', { name: translator, tier: t('dub.accuracy_' + tier), value: accuracy })}`
    : `${t('about.translator')}, ${translator}`;

  return (
    <div
      data-slot="dub-translate"
      role="group"
      aria-label={t('dub.translate')}
      className="flex min-w-0 max-w-full items-stretch rounded-lg shadow-xs"
    >
      {/* The translator picker opens upward from the footer: every choice with
          how accurate it typically is, then the chosen engine's options. */}
      <Menu.Root>
        <Menu.Trigger
          data-slot="translator-picker"
          aria-label={pickerLabel}
          title={pickerLabel}
          disabled={busy || selection.busy}
          className={cn(
            buttonVariants({ variant: 'outline' }),
            'min-w-0 flex-1 shrink justify-start gap-1.5 rounded-r-none border-r-0 px-2.5 font-normal data-popup-open:bg-accent',
          )}
        >
          {selection.busy || (usingAgent && agentLoading) ? (
            <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
          ) : (
            <Icon className="text-muted-foreground" />
          )}
          <span className="min-w-0 truncate font-medium">{translator}</span>
          {tier && (
            <span
              aria-hidden="true"
              className={cn('size-1.5 shrink-0 rounded-full', TIER_BAR[tier])}
            />
          )}
          <ChevronUpIcon className="ms-auto text-muted-foreground transition-transform in-data-popup-open:rotate-180" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner side="top" sideOffset={6} align="start" className="z-50">
            <Menu.Popup
              data-slot="translator-menu"
              className="cn-menu-target cn-menu-translucent max-h-[min(34rem,var(--available-height))] w-[min(20rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl p-1 surface-glass text-popover-foreground shadow-lg ring-1 ring-border outline-none"
            >
              <DubTranslatorMenu
                session={session}
                locked={busy}
                usingAgent={usingAgent}
                choice={choice}
                onChoose={choose}
                agents={availableTranslationAgents}
                llmAgentReady={llmAgentReady}
                engines={engines.data?.engines ?? []}
                activeEngine={activeEngine}
                openSettings={() =>
                  runRendererTask('Open translation settings', () =>
                    navigate({ to: '/settings/models/$family', params: { family: 'translation' } }),
                  )
                }
              />
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <DisabledReason reason={reason} className="flex shrink-0">
        {(describedBy) => (
          <Button
            data-slot="translate-with-agent"
            disabled={Boolean(reason) || busy || (usingAgent && agentLoading)}
            aria-describedby={describedBy}
            aria-label={`${verb}, ${translator}`}
            className="rounded-l-none"
            onClick={() => void translateTargets(usingAgent)}
          >
            <LanguagesIcon />
            <span className="truncate">{verb}</span>
          </Button>
        )}
      </DisabledReason>
      {selection.failed && (
        <span role="alert" className="sr-only">
          {selection.failed}
        </span>
      )}
    </div>
  );
}
