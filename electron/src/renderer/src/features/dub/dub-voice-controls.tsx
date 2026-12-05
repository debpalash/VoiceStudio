import { RotateCcwIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DubTip } from './dub-info-tip';
import { DubInspectorSection } from './dub-inspector';
import { setDubProduction, type DubSession } from './dub-session';

const KNOBS = [
  { key: 'steps', label: 'steps', min: 8, max: 64, step: 1, defaultValue: 16 },
  { key: 'guidance', label: 'cfg', min: 0, max: 4, step: 0.1, defaultValue: 2 },
  { key: 'speed', label: 'speed', min: 0.5, max: 2, step: 0.05, defaultValue: 1 },
] as const;

/** The voice render controls: dense slider rows and a reset in the header. */
export function DubVoiceControls({ session, locked }: { session: DubSession; locked: boolean }) {
  const { t } = useTranslation();
  return (
    <DubInspectorSection
      title={t('clone.production_overrides')}
      end={
        <DubTip text={t('dub.reset')}>
          <Button
            size="icon-xs"
            variant="ghost"
            aria-label={t('dub.reset')}
            disabled={locked}
            onClick={() =>
              setDubProduction({
                steps: undefined,
                guidance: undefined,
                speed: undefined,
                instruct: undefined,
              })
            }
          >
            <RotateCcwIcon />
          </Button>
        </DubTip>
      }
    >
      {KNOBS.map((knob) => (
        <label key={knob.key} className="flex items-center gap-2 text-xs">
          <span className="w-16 shrink-0 truncate text-muted-foreground">
            {t('clone.' + knob.label)}
          </span>
          <input
            type="range"
            className="min-w-0 flex-1 accent-primary"
            aria-label={t('clone.' + knob.label)}
            min={knob.min}
            max={knob.max}
            step={knob.step}
            value={session[knob.key] ?? knob.defaultValue}
            disabled={locked}
            onChange={(event) => setDubProduction({ [knob.key]: Number(event.target.value) })}
          />
          <span className="w-8 text-end tabular-nums">
            {session[knob.key] ?? knob.defaultValue}
          </span>
        </label>
      ))}
      <label className="flex items-center gap-2 text-xs">
        <span className="w-16 shrink-0 truncate text-muted-foreground">{t('dub.style')}</span>
        <Input
          className="h-8 min-w-0 flex-1"
          value={session.instruct || ''}
          placeholder={t('dub.style_placeholder')}
          disabled={locked}
          onChange={(event) => setDubProduction({ instruct: event.target.value })}
        />
      </label>
    </DubInspectorSection>
  );
}
