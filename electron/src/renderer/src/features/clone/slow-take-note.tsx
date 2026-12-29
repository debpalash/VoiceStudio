import { useEffect, useState } from 'react';
import { ClockIcon, ZapIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { RunningTake, UseGenerateClone } from '@/hooks/use-generate';
import { stepLadder } from '@/lib/audio/render-speed';
import { applyFasterSettings, useQualityOffer } from '@/lib/store/quality-offer';

/** How long a take renders on the processor before faster settings are offered. */
export const SLOW_TAKE_NOTE_MS = 120_000;

/**
 * Shown while a take renders for minutes on a computer without a usable GPU.
 * The other speed offer needs a finished take to measure, so without this a
 * first take on a slow computer gets no advice, and one given up on never does.
 */
export function SlowTakeNote({
  take,
  stage,
  onRestart,
}: {
  take: RunningTake | null;
  stage: UseGenerateClone['stage'];
  onRestart: (id: string, steps: number) => void;
}) {
  const { t } = useTranslation();
  const offer = useQualityOffer();
  const [dueFor, setDueFor] = useState<string | null>(null);
  // Loading or downloading the model is not the engine being slow.
  const watched = take?.device === 'cpu' && stage === 'generating' ? take.id : null;
  useEffect(() => {
    if (!watched) return;
    const timer = setTimeout(() => setDueFor(watched), SLOW_TAKE_NOTE_MS);
    return () => {
      clearTimeout(timer);
      // A failed take can be retried under the same id; it gets its own two minutes.
      setDueFor(null);
    };
  }, [watched]);

  if (!take || !watched || dueFor !== watched || offer.muted.includes(take.engineId)) return null;
  const to = stepLadder(take.engineId, take.steps)[0];
  if (to === undefined) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border/60 pt-2 text-xs text-muted-foreground">
      <span role="status" className="me-auto flex items-center gap-1.5">
        <ClockIcon aria-hidden="true" className="size-3.5 shrink-0" />
        {t('cloneQuality.slowNow')}
      </span>
      <Button
        variant="ghost"
        size="xs"
        className="h-auto min-h-7 max-w-full rounded-full bg-primary/10 px-3 whitespace-normal text-primary"
        title={t('cloneQuality.change', { from: take.steps, to })}
        onClick={() => {
          applyFasterSettings(take.engineId, take.steps, to);
          onRestart(take.id, to);
        }}
      >
        <ZapIcon aria-hidden="true" />
        {t('cloneQuality.restartFaster')}
      </Button>
    </div>
  );
}
