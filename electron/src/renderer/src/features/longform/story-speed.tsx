import { RotateCcwIcon, TimerIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { IconAction, InfoTip } from './story-chips';
import type { Draft } from './longform-session';
import { formatSpeed } from './story-timeline-model';

type SpeedLine = { speed?: number | null };

/** Number of lines that carry their own positive speed. */
export function linesWithOwnSpeed(lines: SpeedLine[]): number {
  return lines.reduce((n, l) => (typeof l.speed === 'number' && l.speed > 0 ? n + 1 : n), 0);
}

const SPEED_RANGE = { min: 0.5, max: 2, step: 0.05 };

export function StorySpeed({
  draft,
  disabled,
  onChange,
}: {
  draft: Draft;
  disabled: boolean;
  onChange: (patch: Partial<Draft>) => void;
}) {
  const { t, i18n } = useTranslation();
  const overridden = linesWithOwnSpeed(draft.lines);
  const clearLineSpeeds = () =>
    onChange({ lines: draft.lines.map((l) => ({ ...l, speed: null })) });

  return (
    // Not disabled (nor aria-disabled) as a group: that would also take the help
    // tip out of the tab order, or announce it as unavailable, while busy. The
    // controls that change the story are disabled one by one.
    <fieldset className="grid gap-1 border-0 p-0">
      <div className="flex min-h-7 items-center gap-2 text-xs">
        <span className="flex min-w-[5.5rem] max-w-[45%] shrink-0 items-center gap-1.5 whitespace-nowrap text-[11px] font-medium text-muted-foreground">
          <TimerIcon className="size-3.5 shrink-0" aria-hidden="true" />
          {/* Muted like the other setting rows; the sidebar styles every legend
              as a heading, so the legend itself is for screen readers. */}
          <legend className="sr-only">{t('stories.global_speed')}</legend>
          <span aria-hidden="true" title={t('stories.global_speed')} className="min-w-0 truncate">
            {t('stories.global_speed')}
          </span>
          <InfoTip text={t('stories.speedHint')} />
        </span>
        <input
          type="range"
          {...SPEED_RANGE}
          className="min-w-0 flex-1 accent-primary"
          aria-label={t('stories.global_speed')}
          title={t('stories.global_speed_hint')}
          value={draft.globalSpeed}
          disabled={disabled}
          onChange={(e) => onChange({ globalSpeed: Number(e.currentTarget.value) })}
        />
        <output className="w-11 shrink-0 text-end font-mono text-[11px] tabular-nums text-foreground">
          {formatSpeed(draft.globalSpeed, i18n.language)}
        </output>
      </div>
      {overridden > 0 ? (
        <p className="m-0 flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span className="min-w-0">
            {t('stories.global_speed_overrides', { count: overridden })}
          </span>
          <IconAction
            label={t('stories.global_speed_apply')}
            icon={RotateCcwIcon}
            disabled={disabled}
            onClick={clearLineSpeeds}
          />
        </p>
      ) : null}
    </fieldset>
  );
}
