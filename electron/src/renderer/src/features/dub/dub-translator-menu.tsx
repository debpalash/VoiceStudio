import { Menu } from '@base-ui/react/menu';
import { useTranslation } from 'react-i18next';
import { LanguagesIcon, Settings2Icon, WandSparklesIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { TranslationEngine } from '@/features/settings/translation-settings';
import type { RepairAgentInfo } from '../../../../preload/index.d';
import { setDubQuality, setDubTranslationOptions, type DubSession } from './dub-session';
import { translationToggleRows } from './dub-translation-toggles';
import { splitEngineName } from './dub-translation-panel';
import {
  AGENT_ACCURACY,
  TIER_BAR,
  accuracyTier,
  engineAccuracy,
  type AccuracyTier,
} from './dub-translator-rating';

const CATEGORIES: TranslationEngine['category'][] = ['offline', 'online', 'llm'];
const QUALITIES = ['fast', 'autofit', 'cinematic'] as const;
const ROW =
  'flex cursor-default items-center gap-2.5 rounded-md px-2 py-1.5 text-sm outline-none data-highlighted:bg-accent data-disabled:opacity-50';
const LABEL =
  'px-2 pb-1 pt-2.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground';
const SEPARATOR = 'my-1 h-px bg-border/70';

/** The radio value of a translator: an agent or an engine, never both. */
export const agentChoice = (id = '') => `agent:${id}`;
export const engineChoice = (id: string) => `engine:${id}`;

function Indicator({ shape }: { shape: 'radio' | 'switch' }) {
  if (shape === 'switch')
    return (
      <span
        aria-hidden="true"
        className="relative h-4 w-7 shrink-0 rounded-full bg-muted ring-1 ring-border transition-colors in-data-checked:bg-primary in-data-checked:ring-primary"
      >
        <span className="absolute start-0.5 top-0.5 size-3 rounded-full bg-background shadow-sm transition-transform in-data-checked:translate-x-3 rtl:in-data-checked:-translate-x-3" />
      </span>
    );
  return (
    <span
      aria-hidden="true"
      className="grid size-4 shrink-0 place-items-center rounded-full ring-1 ring-border in-data-checked:ring-primary"
    >
      <span className="size-2 scale-0 rounded-full bg-primary transition-transform in-data-checked:scale-100" />
    </span>
  );
}

/** A short accuracy bar with its tier and number: the menu's "how good is it". */
export function AccuracyMeter({ value, className }: { value: number; className?: string }) {
  const { t } = useTranslation();
  const tier = accuracyTier(value);
  return (
    <span aria-hidden="true" className={cn('flex items-center gap-1.5', className)}>
      <span className="h-1 w-14 shrink-0 overflow-hidden rounded-full bg-muted">
        <span
          className={cn('block h-full rounded-full', TIER_BAR[tier])}
          style={{ width: `${value}%` }}
        />
      </span>
      <span className="text-[11px] tabular-nums text-muted-foreground">
        {t('dub.accuracy_' + tier)} · {value}%
      </span>
    </span>
  );
}

function TranslatorItem({
  value,
  name,
  detail,
  accuracy,
  agent,
  disabled,
  title,
}: {
  value: string;
  name: string;
  detail?: string;
  accuracy?: number;
  agent?: boolean;
  disabled?: boolean;
  title?: string;
}) {
  const { t } = useTranslation();
  const Icon = agent ? WandSparklesIcon : LanguagesIcon;
  const tier: AccuracyTier | undefined =
    accuracy === undefined ? undefined : accuracyTier(accuracy);
  return (
    <Menu.RadioItem
      value={value}
      closeOnClick
      disabled={disabled}
      label={name}
      title={title}
      aria-label={
        tier
          ? t('dub.translator_option', { name, tier: t('dub.accuracy_' + tier), value: accuracy })
          : name
      }
      className={cn(ROW, 'items-start')}
    >
      <span className="mt-0.5">
        <Indicator shape="radio" />
      </span>
      <span className="grid min-w-0 flex-1 gap-1">
        <span className="flex min-w-0 items-center gap-1.5">
          <Icon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="min-w-0 truncate font-medium">{name}</span>
          {detail && (
            <span className="ms-auto max-w-[55%] shrink-0 truncate text-xs text-muted-foreground">
              {detail}
            </span>
          )}
        </span>
        {accuracy !== undefined && <AccuracyMeter value={accuracy} />}
      </span>
    </Menu.RadioItem>
  );
}

export interface DubTranslatorMenuProps {
  session: DubSession;
  locked: boolean;
  usingAgent: boolean;
  choice: string;
  onChoose: (choice: string) => void;
  agents: RepairAgentInfo[];
  llmAgentReady: boolean;
  engines: TranslationEngine[];
  activeEngine: TranslationEngine | undefined;
  openSettings: () => void;
}

/**
 * The translator drop-up: every translator with its typical accuracy, then
 * how the chosen engine translates (style and refinements). Picking a
 * translator closes it; the switches stay open so several can be set at once.
 */
export function DubTranslatorMenu({
  session,
  locked,
  usingAgent,
  choice,
  onChoose,
  agents,
  llmAgentReady,
  engines,
  activeEngine,
  openSettings,
}: DubTranslatorMenuProps) {
  const { t } = useTranslation();
  const toggles = translationToggleRows(activeEngine);
  return (
    <>
      <Menu.RadioGroup value={choice} onValueChange={(value) => onChoose(String(value))}>
        <Menu.Group>
          <Menu.GroupLabel className={LABEL}>{t('dub.translator_agent')}</Menu.GroupLabel>
          {agents.map((agent) => (
            <TranslatorItem
              key={agent.id}
              agent
              value={agentChoice(agent.id)}
              name={agent.label}
              detail={agent.version}
              accuracy={AGENT_ACCURACY}
            />
          ))}
          {!agents.length && (
            <TranslatorItem
              agent
              value={agentChoice()}
              name={t('dub.translator_agent')}
              accuracy={AGENT_ACCURACY}
              disabled={!llmAgentReady}
              title={llmAgentReady ? undefined : t('dub.no_local_agents')}
            />
          )}
        </Menu.Group>
        {CATEGORIES.map((category) => {
          const group = engines.filter((engine) => engine.category === category);
          if (!group.length) return null;
          return (
            <Menu.Group key={category}>
              <Menu.GroupLabel className={LABEL}>
                {t('modelMaintenance.' + category)}
              </Menu.GroupLabel>
              {group.map((engine) => {
                const ready = engine.ready ?? engine.installed;
                const [name, detail] = splitEngineName(engine.display_name);
                return (
                  <TranslatorItem
                    key={engine.id}
                    value={engineChoice(engine.id)}
                    name={name}
                    detail={ready ? detail : t('repairAgent.notInstalled')}
                    accuracy={engineAccuracy(engine.id)}
                    disabled={!ready}
                    title={engine.availability_reason ?? engine.display_name}
                  />
                );
              })}
            </Menu.Group>
          );
        })}
      </Menu.RadioGroup>
      <p className="px-2 pb-1 pt-1.5 text-[11px] leading-snug text-muted-foreground">
        {t('dub.accuracy_hint')}
      </p>
      {!usingAgent && (
        <>
          <Menu.Separator className={SEPARATOR} />
          <Menu.RadioGroup
            value={session.quality}
            disabled={locked}
            onValueChange={(value) => setDubQuality(value as (typeof QUALITIES)[number])}
          >
            <Menu.Group>
              <Menu.GroupLabel className={LABEL} title={t('settings.translate_quality_desc')}>
                {t('settings.translate_quality')}
              </Menu.GroupLabel>
              <div className="grid grid-cols-3 gap-1 px-1 pb-1">
                {QUALITIES.map((quality) => (
                  <Menu.RadioItem
                    key={quality}
                    value={quality}
                    className="flex h-7 cursor-default items-center justify-center rounded-md px-2 text-xs font-medium text-muted-foreground outline-none ring-1 ring-border/60 data-checked:bg-primary/12 data-checked:text-primary data-checked:ring-primary/50 data-highlighted:bg-accent data-disabled:opacity-50"
                  >
                    {t('settings.translate_' + quality)}
                  </Menu.RadioItem>
                ))}
              </div>
            </Menu.Group>
          </Menu.RadioGroup>
          <Menu.Group>
            {toggles.map((row) => (
              <Menu.CheckboxItem
                key={row.key}
                checked={session[row.key] ?? row.fallback}
                disabled={locked}
                title={t(row.help)}
                onCheckedChange={(checked) => setDubTranslationOptions({ [row.key]: checked })}
                className={ROW}
              >
                <span className="min-w-0 flex-1 truncate">{t(row.label)}</span>
                <Indicator shape="switch" />
              </Menu.CheckboxItem>
            ))}
          </Menu.Group>
        </>
      )}
      <Menu.Separator className={SEPARATOR} />
      <Menu.Item className={ROW} onClick={openSettings}>
        <Settings2Icon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
        {t('nav.settings')}
      </Menu.Item>
    </>
  );
}
