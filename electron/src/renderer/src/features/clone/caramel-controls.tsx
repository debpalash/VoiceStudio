import { HeartPulseIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  acceptsCloneSetting,
  CARAMEL_SCHEDULES,
  CARAMEL_TONES,
  setCloneSetting,
  useCloneSettings,
} from '@/lib/store/clone-settings';

export function CaramelControls({ disabled }: { disabled: boolean }) {
  const { t, i18n } = useTranslation();
  const number = new Intl.NumberFormat(i18n.language, { minimumFractionDigits: 2 });
  const range = (start: number, end: number) => number.format(start) + ' → ' + number.format(end);
  const labels = {
    cosine125_180: [t('cloneEmotion.cosine'), range(1.25, 1.8)],
    cosine130_185: [t('cloneEmotion.cosine'), range(1.3, 1.85)],
    linear120_185: [t('cloneEmotion.linear'), range(1.2, 1.85)],
    flat125: [t('cloneEmotion.constant'), number.format(1.25)],
  };
  const { caramelTone, caramelBestOf, caramelSchedule, caramelSeed } = useCloneSettings();
  return (
    <Popover>
      <PopoverTrigger
        disabled={disabled}
        className={buttonVariants({ variant: 'ghost', size: 'lg' })}
      >
        <HeartPulseIcon aria-hidden />
        {t('cloneEmotion.title')} · {t(`cloneEmotion.${caramelTone}`)}
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        aria-label={t('cloneEmotion.title')}
        className="w-[min(380px,calc(100vw-32px))] max-h-[var(--available-height)] overflow-y-auto space-y-4 p-4"
      >
        <fieldset>
          <legend className="mb-2 text-sm font-semibold">{t('cloneEmotion.title')}</legend>
          <div className="grid grid-cols-3 gap-1.5">
            {CARAMEL_TONES.map((tone) => (
              <Button
                key={tone}
                size="sm"
                variant={caramelTone === tone ? 'default' : 'outline'}
                aria-pressed={caramelTone === tone}
                onClick={() => setCloneSetting('caramelTone', tone)}
              >
                {t(`cloneEmotion.${tone}`)}
              </Button>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend className="mb-2 text-sm font-medium">{t('cloudsync.takes')}</legend>
          <div className="grid grid-cols-4 gap-1.5">
            {[1, 2, 3, 4].map((n) => (
              <Button
                key={n}
                size="sm"
                variant={caramelBestOf === n ? 'default' : 'outline'}
                aria-pressed={caramelBestOf === n}
                onClick={() => setCloneSetting('caramelBestOf', n)}
              >
                {n}
              </Button>
            ))}
          </div>
          <div className="mt-1 flex justify-between text-xs text-muted-foreground">
            <span>{t('performanceProfile.fast')}</span>
            <span>{t('cloneQuality.best')}</span>
          </div>
        </fieldset>
        <label className="flex items-center justify-between gap-3 text-sm">
          {t('clone.seed_label')}
          <Input
            className="w-36"
            inputMode="numeric"
            value={caramelSeed}
            placeholder={t('clone.auto')}
            onChange={(event) => {
              const value = event.target.value;
              if (acceptsCloneSetting('caramelSeed', value)) setCloneSetting('caramelSeed', value);
            }}
          />
        </label>
        <details className="text-xs">
          <summary className="cursor-pointer">
            {t('dub.advanced')} · {t('clone.cfg')}
          </summary>
          <div className="mt-2 grid grid-cols-2 gap-1.5">
            {CARAMEL_SCHEDULES.map((schedule) => (
              <Button
                key={schedule}
                className="h-auto py-1.5"
                size="sm"
                variant={caramelSchedule === schedule ? 'default' : 'outline'}
                aria-pressed={caramelSchedule === schedule}
                onClick={() => setCloneSetting('caramelSchedule', schedule)}
              >
                <span className="flex flex-col">
                  {labels[schedule][0]}
                  <bdi dir="ltr" className="text-xs tabular-nums">
                    {labels[schedule][1]}
                  </bdi>
                </span>
              </Button>
            ))}
          </div>
        </details>
      </PopoverContent>
    </Popover>
  );
}
