import { Menu } from '@base-ui/react/menu';
import { useNavigate } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import {
  CheckIcon,
  ChevronDownIcon,
  LanguagesIcon,
  LoaderCircleIcon,
  Settings2Icon,
  WandSparklesIcon,
} from 'lucide-react';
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

export const DEFAULT_TRANSLATION_AGENT_KEY = 'voicestudio.defaultTranslationAgent';

type EngineQuality = 'fast' | 'autofit' | 'cinematic';
const CATEGORIES: TranslationEngine['category'][] = ['offline', 'online', 'llm'];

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

const ITEM =
  'flex cursor-default items-center gap-2 rounded-md px-2.5 py-1.5 text-sm outline-none data-highlighted:bg-accent data-disabled:opacity-50';
const GROUP_LABEL =
  'px-2.5 pb-1 pt-2 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground';

/**
 * One translate action: the button runs the chosen translator, named beside
 * the verb, and its menu lists every translator, agents and engines alike,
 * grouped by where they run. Choosing one only selects it; nothing starts.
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
  const variant = 'default' as const;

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
  const check = (on: boolean) => (
    <CheckIcon aria-hidden="true" className={cn('size-3.5 shrink-0', !on && 'invisible')} />
  );

  return (
    <div data-slot="dub-translate" className="flex min-w-0 max-w-full items-center">
      <DisabledReason reason={reason} className="min-w-0">
        {(describedBy) => (
          <Button
            data-slot="translate-with-agent"
            variant={variant}
            disabled={Boolean(reason) || busy || (usingAgent && agentLoading)}
            aria-describedby={describedBy}
            title={translator}
            aria-label={`${verb}, ${translator}`}
            className="min-w-0 shrink rounded-r-none"
            onClick={() => void translateTargets(usingAgent)}
          >
            {usingAgent && agentLoading ? (
              <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
            ) : (
              <Icon />
            )}
            <span className="truncate">{verb}</span>
            <span className="truncate font-normal opacity-75">{translator}</span>
          </Button>
        )}
      </DisabledReason>
      <Menu.Root>
        <Menu.Trigger
          aria-label={t('about.translator')}
          title={t('about.translator')}
          disabled={busy || selection.busy}
          className={cn(
            buttonVariants({ variant, size: 'icon' }),
            'rounded-l-none border-l border-primary-foreground/20',
          )}
        >
          {selection.busy ? (
            <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
          ) : (
            <ChevronDownIcon />
          )}
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner side="top" sideOffset={6} align="end" className="z-50">
            <Menu.Popup className="cn-menu-target cn-menu-translucent max-h-[min(28rem,var(--available-height))] min-w-56 overflow-y-auto rounded-lg p-1 surface-glass text-popover-foreground shadow-lg ring-1 ring-border outline-none">
              <Menu.Group>
                <Menu.GroupLabel className={GROUP_LABEL}>
                  {t('dub.translator_agent')}
                </Menu.GroupLabel>
                {availableTranslationAgents.map((agent) => (
                  <Menu.Item key={agent.id} className={ITEM} onClick={() => chooseAgent(agent)}>
                    {check(usingAgent && agent.id === translationAgent)}
                    <WandSparklesIcon
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-muted-foreground"
                    />
                    <span className="min-w-0 truncate">{agent.label}</span>
                    <span className="ml-auto max-w-24 truncate text-xs text-muted-foreground">
                      {agent.version}
                    </span>
                  </Menu.Item>
                ))}
                {!availableTranslationAgents.length && (
                  <Menu.Item
                    className={ITEM}
                    disabled={!llmAgentReady}
                    title={llmAgentReady ? undefined : t('dub.no_local_agents')}
                    onClick={() => chooseAgent()}
                  >
                    {check(usingAgent)}
                    <WandSparklesIcon
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-muted-foreground"
                    />
                    {t('dub.translator_agent')}
                  </Menu.Item>
                )}
              </Menu.Group>
              {CATEGORIES.map((category) => {
                const group = engines.data?.engines.filter(
                  (engine) => engine.category === category,
                );
                if (!group?.length) return null;
                return (
                  <Menu.Group key={category}>
                    <Menu.GroupLabel className={GROUP_LABEL}>
                      {t('modelMaintenance.' + category)}
                    </Menu.GroupLabel>
                    {group.map((engine) => {
                      const ready = engine.ready ?? engine.installed;
                      const [name, detail] = splitEngineName(engine.display_name);
                      return (
                        <Menu.Item
                          key={engine.id}
                          className={ITEM}
                          disabled={!ready}
                          title={engine.availability_reason ?? engine.display_name}
                          onClick={() => chooseEngine(engine)}
                        >
                          {check(!usingAgent && engine.id === engines.data?.active)}
                          <LanguagesIcon
                            aria-hidden="true"
                            className="size-3.5 shrink-0 text-muted-foreground"
                          />
                          <span className="min-w-0 truncate">{name}</span>
                          <span className="ml-auto max-w-28 truncate text-xs text-muted-foreground">
                            {ready ? detail : t('repairAgent.notInstalled')}
                          </span>
                        </Menu.Item>
                      );
                    })}
                  </Menu.Group>
                );
              })}
              <Menu.Separator className="my-1 h-px bg-border" />
              <Menu.Item
                className={ITEM}
                onClick={() =>
                  runRendererTask('Open translation settings', () =>
                    navigate({ to: '/settings/models/$family', params: { family: 'translation' } }),
                  )
                }
              >
                <Settings2Icon
                  aria-hidden="true"
                  className="size-3.5 shrink-0 text-muted-foreground"
                />
                {t('nav.settings')}
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      {selection.failed && (
        <span role="alert" className="sr-only">
          {selection.failed}
        </span>
      )}
    </div>
  );
}
