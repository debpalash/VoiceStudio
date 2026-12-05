import { useId, type ComponentType } from 'react';
import {
  ChevronDownIcon,
  ClapperboardIcon,
  Clock3Icon,
  GaugeIcon,
  ListIcon,
  SpeechIcon,
  StretchHorizontalIcon,
  TimerIcon,
  UserCheckIcon,
  WandSparklesIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';
import { DubInfoTip, DubTip } from './dub-info-tip';
import { setDubFitOptions, setDubProduction, type DubSession } from './dub-session';

type Icon = ComponentType<{ className?: string }>;
type Strategy = 'strict_slot' | 'concise' | 'smart_fit' | 'stretch_video';

// Lip sync (strict slot) is the default, so it leads.
const MODES: [Strategy, Icon][] = [
  ['strict_slot', SpeechIcon],
  ['concise', TimerIcon],
  ['smart_fit', WandSparklesIcon],
  ['stretch_video', StretchHorizontalIcon],
];
const MATCHES: ['per_line' | 'consistent', Icon][] = [
  ['per_line', ListIcon],
  ['consistent', UserCheckIcon],
];
const KNOBS = [
  { key: 'audio_rate_cap', label: 'dub.fit_max_speed', min: 1, max: 2, defaultValue: 1.5 },
  { key: 'min_audio_rate', label: 'dub.fit_min_speed', min: 0.5, max: 1, defaultValue: 0.85 },
] as const;

const modeKey = (value: Strategy) => (value === 'strict_slot' ? 'lip_sync' : value);

/** Segmented icon buttons, each explained by its tooltip. */
function Segmented<V extends string>({
  label,
  items,
  value,
  name,
  hint,
  disabled,
  onChange,
}: {
  label: string;
  items: [V, Icon][];
  value: V;
  name: (value: V) => string;
  hint: (value: V) => string;
  disabled: boolean;
  onChange: (value: V) => void;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="grid auto-cols-fr grid-flow-col gap-0.5 rounded-lg bg-muted/40 p-0.5"
    >
      {items.map(([item, ItemIcon]) => (
        <DubTip key={item} text={hint(item)}>
          <button
            type="button"
            aria-pressed={value === item}
            disabled={disabled}
            onClick={() => onChange(item)}
            className={cn(
              'flex min-w-0 flex-col items-center gap-0.5 rounded-md px-1 py-1.5 text-[11px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50',
              value === item
                ? 'bg-background text-foreground shadow-xs'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            <ItemIcon aria-hidden="true" className="size-4" />
            <span className="w-full break-words text-center leading-tight">{name(item)}</span>
          </button>
        </DubTip>
      ))}
    </div>
  );
}

export function DubTimingPanel({ session, locked }: { session: DubSession; locked: boolean }) {
  const { t } = useTranslation();
  const strategy = (session.timingStrategy || 'strict_slot') as Strategy;
  const match = session.voiceMatch || 'per_line';
  const modeName = (value: Strategy) => t('dub.timing_' + modeKey(value));
  const autoFitId = useId();
  return (
    <details className="group studio-panel p-3" data-slot="dub-timing">
      <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-medium">
        <Clock3Icon className="size-4 text-muted-foreground" />
        {t('dub.timing_label')}
        {/* The choice stays visible while the section is folded. */}
        <span className="ml-auto truncate text-xs font-normal text-muted-foreground">
          {modeName(strategy)}
        </span>
        <ChevronDownIcon className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180" />
      </summary>
      <div className="mt-3 space-y-3">
        <Segmented
          label={t('dub.timing_label')}
          items={MODES}
          value={strategy}
          name={modeName}
          hint={(value) =>
            t(
              value === 'smart_fit'
                ? 'dub.timing_smart_fit_title'
                : 'dub.timing_' + modeKey(value) + '_hint',
            )
          }
          disabled={locked}
          onChange={(value) => setDubProduction({ timingStrategy: value })}
        />
        {(strategy === 'smart_fit' || strategy === 'stretch_video') && (
          <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <ClapperboardIcon aria-hidden="true" className="size-3.5 shrink-0" />
            <span className="truncate">{t('dub.timing_reencodes')}</span>
            <DubInfoTip text={t('exportModal.retime_note')} />
          </p>
        )}
        {strategy === 'smart_fit' &&
          KNOBS.map((knob) => {
            const current = session.fitOptions?.[knob.key] ?? knob.defaultValue;
            return (
              <label key={knob.key} className="flex items-center gap-2 text-xs">
                <span className="w-24 shrink-0 truncate text-muted-foreground">
                  {t(knob.label)}
                </span>
                <input
                  type="range"
                  className="min-w-0 flex-1 accent-primary"
                  aria-label={t(knob.label)}
                  title={t('dub.fit_speed_hint')}
                  min={knob.min}
                  max={knob.max}
                  step={0.05}
                  value={current}
                  disabled={locked}
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    setDubFitOptions({
                      [knob.key]: value === knob.defaultValue ? undefined : value,
                    });
                  }}
                />
                <span className="w-10 text-end tabular-nums">{current.toFixed(2)}×</span>
              </label>
            );
          })}
        <div className="flex items-center gap-2 text-xs">
          <GaugeIcon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
          <span id={autoFitId} className="min-w-0 truncate">
            {t('dub.auto_fit_overflow')}
          </span>
          <DubInfoTip text={t('dub.auto_fit_overflow_hint')} />
          <Switch
            size="sm"
            className="ml-auto"
            aria-labelledby={autoFitId}
            checked={session.autoFitOverflow === true}
            disabled={locked}
            onCheckedChange={(checked) => setDubProduction({ autoFitOverflow: checked })}
          />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
            {t('dub.voice_match')}
            <DubInfoTip text={t('dub.voice_match_title')} />
          </div>
          <Segmented
            label={t('dub.voice_match')}
            items={MATCHES}
            value={match}
            name={(value) => t('dub.voice_match_' + value)}
            hint={(value) => t('dub.voice_match_' + value + '_title')}
            disabled={locked}
            onChange={(value) => setDubProduction({ voiceMatch: value })}
          />
        </div>
      </div>
    </details>
  );
}
