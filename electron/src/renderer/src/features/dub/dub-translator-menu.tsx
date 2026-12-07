import { Menu } from '@base-ui/react/menu';
import { useTranslation } from 'react-i18next';
import {
  BookAIcon,
  ClapperboardIcon,
  LanguagesIcon,
  ScalingIcon,
  ScanEyeIcon,
  ScissorsIcon,
  Settings2Icon,
  WandSparklesIcon,
  ZapIcon,
  type LucideIcon,
} from 'lucide-react';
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
const QUALITY_ICON: Record<(typeof QUALITIES)[number], LucideIcon> = {
  fast: ZapIcon,
  autofit: ScalingIcon,
  cinematic: ClapperboardIcon,
};
const TOGGLE_ICON: Record<'autoGlossary' | 'reflectPass' | 'condenseSuggest', LucideIcon> = {
  autoGlossary: BookAIcon,
  reflectPass: ScanEyeIcon,
  condenseSuggest: ScissorsIcon,
};
const TILE =
  'flex cursor-default items-center justify-center rounded-lg text-muted-foreground outline-none ring-1 ring-border/60 transition-colors data-checked:bg-primary/12 data-checked:text-primary data-checked:ring-primary/50 data-highlighted:bg-accent data-highlighted:text-foreground data-disabled:opacity-50';
const ROW =
  'flex cursor-default items-center gap-2.5 rounded-md px-2 py-1.5 text-sm outline-none data-highlighted:bg-accent data-disabled:opacity-50';
const LABEL =
  'px-2 pb-1 pt-2.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground';
const SEPARATOR = 'my-1 h-px bg-border/70';

/** The radio value of a translator: an agent or an engine, never both. */
export const agentChoice = (id = '') => `agent:${id}`;
export const engineChoice = (id: string) => `engine:${id}`;

function Indicator() {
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
      className={ROW}
    >
      <Indicator />
      <span className="grid min-w-0 flex-1 gap-0.5">
        {/* A long name (Google Cloud Translation) wraps; its detail gets its own line. */}
        <span className="flex min-w-0 items-start gap-1.5">
          <Icon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
          <span data-slot="translator-name" className="min-w-0 break-words font-medium">
            {name}
          </span>
        </span>
        {detail && (
          <span
            data-slot="translator-detail"
            className="min-w-0 truncate text-xs text-muted-foreground"
          >
            {detail}
          </span>
        )}
      </span>
      {/* The accuracy takes the free width on the right instead of a line of its own. */}
      {accuracy !== undefined && (
        <span data-slot="translator-accuracy" className="shrink-0">
          <AccuracyMeter value={accuracy} />
        </span>
      )}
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
 * The translator drop-up: how the chosen engine translates (style tiles and
 * refinement chips) on top, then every translator with its typical accuracy. Picking a
 * translator closes it; the tiles and chips stay open so several can be set.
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
      {/* How it translates, up top: style tiles, refinements and settings as icons. */}
      <div data-slot="translator-style" className="space-y-1.5 p-1 pb-1.5">
        <div className="flex gap-1">
          {!usingAgent && (
            <Menu.RadioGroup
              value={session.quality}
              disabled={locked}
              onValueChange={(value) => setDubQuality(value as (typeof QUALITIES)[number])}
              aria-label={t('settings.translate_quality')}
              className="grid flex-1 grid-cols-3 gap-1"
            >
              {QUALITIES.map((quality) => {
                const Icon = QUALITY_ICON[quality];
                return (
                  <Menu.RadioItem
                    key={quality}
                    value={quality}
                    closeOnClick={false}
                    title={t('settings.translate_quality_desc')}
                    className={cn(TILE, 'h-12 flex-col gap-1')}
                  >
                    <Icon aria-hidden="true" className="size-4" />
                    <span className="text-[11px] leading-none font-medium">
                      {t('settings.translate_' + quality)}
                    </span>
                  </Menu.RadioItem>
                );
              })}
            </Menu.RadioGroup>
          )}
          <Menu.Item
            aria-label={t('nav.settings')}
            title={t('nav.settings')}
            onClick={openSettings}
            className={cn(TILE, usingAgent ? 'ms-auto size-8' : 'h-12 w-9')}
          >
            <Settings2Icon aria-hidden="true" className="size-4" />
          </Menu.Item>
        </div>
        {!usingAgent && (
          <div className="flex flex-wrap gap-1">
            {toggles.map((row) => {
              const Icon = TOGGLE_ICON[row.key];
              return (
                <Menu.CheckboxItem
                  key={row.key}
                  checked={session[row.key] ?? row.fallback}
                  disabled={locked}
                  closeOnClick={false}
                  title={t(row.help)}
                  onCheckedChange={(checked) => setDubTranslationOptions({ [row.key]: checked })}
                  className={cn(TILE, 'h-7 min-w-0 gap-1.5 rounded-full px-2.5')}
                >
                  <Icon aria-hidden="true" className="size-3.5 shrink-0" />
                  <span className="truncate text-xs font-medium">{t(row.label)}</span>
                </Menu.CheckboxItem>
              );
            })}
          </div>
        )}
      </div>
      <Menu.Separator className={SEPARATOR} />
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
    </>
  );
}
