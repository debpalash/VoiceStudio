import { useMemo } from 'react';
import {
  ArrowRightIcon,
  BellOffIcon,
  ChevronDownIcon,
  ClockIcon,
  RotateCcwIcon,
  XIcon,
  ZapIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button, buttonVariants } from '@/components/ui/button';
import { useEngines } from '@/hooks/use-engines';
import { belowBestQuality, bestSamplingSteps, effectiveSamplingSteps } from '@/lib/audio/quality';
import {
  estimateRender,
  fasterPlan,
  isSlowRender,
  readRenderSamples,
  speedKey,
  type FasterPlan,
} from '@/lib/audio/render-speed';
import { useCloneSetting } from '@/lib/store/clone-settings';
import {
  applyFasterSettings,
  dontAskAgain,
  keepBestQuality,
  restoreBestQuality,
  useQualityOffer,
} from '@/lib/store/quality-offer';
import { cn } from '@/lib/utils';

/** Faster settings accepted from an offer and still in effect. */
interface AppliedChange {
  from: number;
  to: number;
}

export type QualityOfferView =
  | {
      kind: 'before' | 'after';
      engineId: string;
      seconds: number;
      atBest: boolean;
      plan: FasterPlan;
      applied: AppliedChange | null;
    }
  | ({ kind: 'applied' } & AppliedChange);

/** What, if anything, to say about speed beside the Generate button. Never changes settings. */
export function useQualityOfferView(text: string, isGenerating: boolean): QualityOfferView | null {
  const { activeTts } = useEngines();
  const offer = useQualityOffer();
  const steps = useCloneSetting('steps');
  const engineId = activeTts?.id ?? null;
  const key = engineId ? speedKey(engineId, activeTts?.effective_device) : null;
  // `version` changes whenever a take is measured.
  const samples = useMemo(
    () => (key ? readRenderSamples(key) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key, offer.version],
  );
  if (!engineId || isGenerating) return null;
  const current = effectiveSamplingSteps(steps, engineId);
  const atBest = current >= (bestSamplingSteps(engineId) ?? current);
  const applied =
    offer.applied?.engineId === engineId && belowBestQuality(steps, engineId)
      ? { from: offer.applied.from, to: current }
      : null;
  const ask = (): QualityOfferView | null => {
    if (offer.muted.includes(engineId) || offer.dismissed.includes(engineId)) return null;
    const last = offer.lastTake?.key === key ? offer.lastTake : null;
    if (last && isSlowRender(last)) {
      const plan = fasterPlan(engineId, current, samples, last.chars);
      if (plan)
        return { kind: 'after', engineId, seconds: last.renderSeconds, atBest, plan, applied };
    }
    const chars = text.trim().length;
    const estimate = estimateRender(samples, chars, current);
    if (!estimate || !isSlowRender(estimate)) return null;
    const plan = fasterPlan(engineId, current, samples, chars);
    if (!plan) return null;
    return { kind: 'before', engineId, seconds: estimate.renderSeconds, atBest, plan, applied };
  };
  // Accepted faster settings can still prove slow; offer the next step then,
  // with Restore best quality alongside.
  return ask() ?? (applied ? { kind: 'applied', ...applied } : null);
}

/** "45 s" / "2 min", rounded the way a wait is felt, in the UI language. */
export function formatWait(seconds: number, locale: string): string {
  const minutes = seconds >= 90;
  const value = minutes
    ? Math.round(seconds / 60)
    : seconds >= 20
      ? Math.round(seconds / 5) * 5
      : Math.max(1, Math.round(seconds));
  try {
    return new Intl.NumberFormat(locale, {
      style: 'unit',
      unit: minutes ? 'minute' : 'second',
      unitDisplay: 'short',
    }).format(value);
  } catch {
    return `${value} ${minutes ? 'min' : 's'}`;
  }
}

/** Inline note by the Generate button: offers faster settings, never applies them alone. */
export function QualityOffer({
  text,
  isGenerating,
  className,
}: {
  text: string;
  isGenerating: boolean;
  className?: string;
}) {
  const { t, i18n } = useTranslation();
  const view = useQualityOfferView(text, isGenerating);
  if (!view) return null;
  const wait = (seconds: number) => formatWait(seconds, i18n.language);
  const change = (from: number, to: number) => t('cloneQuality.change', { from, to });

  const row = cn(
    '@container/offer mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border/60 pt-2 text-xs tabular-nums text-muted-foreground',
    className,
  );
  const restore = (
    <Button
      variant="ghost"
      size="xs"
      className="h-auto min-h-7 max-w-full whitespace-normal"
      onClick={restoreBestQuality}
    >
      <RotateCcwIcon aria-hidden="true" />
      {t('cloneQuality.restore')}
    </Button>
  );
  if (view.kind === 'applied')
    return (
      <div className={row}>
        <span role="status" className="me-auto flex items-center gap-1.5">
          <ZapIcon aria-hidden="true" className="size-3.5 shrink-0 text-primary" />
          {change(view.from, view.to)}
        </span>
        {restore}
      </div>
    );

  const { plan, engineId } = view;
  const summary =
    view.kind === 'after'
      ? t('cloneQuality.slowTake', { time: wait(view.seconds) })
      : t(view.atBest ? 'cloneQuality.estimateBest' : 'cloneQuality.estimate', {
          time: wait(view.seconds),
        });
  const faster = t('cloneQuality.fasterOption', { time: wait(plan.renderSeconds) });
  const refinement = change(plan.from, plan.to);
  // A measured take can be shorter than the model's prediction.
  const longest = Math.max(view.seconds, plan.renderSeconds);
  const timeBar = (seconds: number, color: string) => (
    <div aria-hidden="true" className="-mt-1.5 h-1 rounded-full bg-muted-foreground/10">
      <div
        className={cn('h-full rounded-full', color)}
        style={{ width: `${(100 * seconds) / longest}%` }}
      />
    </div>
  );
  const keep = t(view.atBest ? 'cloneQuality.keepBest' : 'cloneQuality.keepCurrent');
  return (
    <div className={row}>
      <span role="status" className="me-auto flex flex-wrap items-center gap-2" title={summary}>
        <span className="sr-only">
          {summary} · {faster} · {refinement}
        </span>
        <span aria-hidden="true" className="flex items-center gap-1.5">
          <ClockIcon className="size-3.5 shrink-0" />
          {view.kind === 'after' ? summary : <bdi>≈{wait(view.seconds)}</bdi>}
        </span>
        <span aria-hidden="true" className="flex items-center gap-1.5 font-medium text-primary">
          <ArrowRightIcon className="size-3.5 text-muted-foreground rtl:rotate-180" />
          <ZapIcon className="size-3.5" />
          <bdi>≈{wait(plan.renderSeconds)}</bdi>
        </span>
      </span>
      {view.applied && restore}
      <div className="flex max-w-full items-center gap-1">
        <div className="flex min-w-0 items-stretch rounded-full bg-primary/10 text-primary">
          <Button
            variant="ghost"
            size="xs"
            className="h-auto min-h-7 min-w-0 shrink rounded-s-full rounded-e-none ps-3 whitespace-normal hover:bg-primary/10"
            aria-label={t('cloneQuality.useFaster')}
            title={refinement}
            onClick={() => applyFasterSettings(engineId, plan.from, plan.to)}
          >
            <span className="@max-[24rem]/offer:hidden">{t('cloneQuality.useFaster')}</span>
            <span className="@min-[24rem]/offer:hidden">{t('cloneQuality.faster')}</span>
          </Button>
          <Popover>
            <PopoverTrigger
              aria-label={t('segmentEditing.more')}
              className={cn(
                buttonVariants({ variant: 'ghost', size: 'icon-sm' }),
                'h-auto rounded-s-none rounded-e-full border-s-primary/15 hover:bg-primary/10',
              )}
            >
              <ChevronDownIcon aria-hidden="true" className="in-aria-expanded:rotate-180" />
            </PopoverTrigger>
            <PopoverContent
              side="top"
              align="end"
              aria-label={t('cloneQuality.title')}
              className="w-60 max-w-[calc(100vw-2rem)] bg-popover! p-1 text-xs tabular-nums"
            >
              <div className="flex flex-col gap-3 px-3 py-2.5">
                <div className="flex items-center gap-2">
                  <ClockIcon
                    aria-hidden="true"
                    className="size-3.5 shrink-0 text-muted-foreground"
                  />
                  {view.kind === 'after' ? (
                    summary
                  ) : (
                    <>
                      <span className="first-letter:uppercase">
                        {t(view.atBest ? 'cloneQuality.best' : 'updates.current')}
                      </span>
                      <bdi className="ms-auto whitespace-nowrap font-medium">
                        ≈{wait(view.seconds)}
                      </bdi>
                    </>
                  )}
                </div>
                {timeBar(view.seconds, 'bg-muted-foreground/45')}
                <div className="flex items-center gap-2 font-medium text-primary">
                  <ZapIcon aria-hidden="true" className="size-3.5 shrink-0" />
                  {t('cloneQuality.faster')}
                  <bdi className="ms-auto whitespace-nowrap">≈{wait(plan.renderSeconds)}</bdi>
                </div>
                {timeBar(plan.renderSeconds, 'bg-primary')}
                <div className="flex items-center justify-between gap-2 text-muted-foreground">
                  <span className="sr-only">{refinement}</span>
                  <span aria-hidden="true">{t('cloneQuality.effort')}</span>
                  <span aria-hidden="true" className="flex items-center gap-1.5">
                    {plan.from}
                    <ArrowRightIcon className="size-3 rtl:rotate-180" />
                    <span className="font-medium text-foreground">{plan.to}</span>
                  </span>
                </div>
              </div>
              <div className="border-t border-border pt-1">
                <Button
                  variant="ghost"
                  size="xs"
                  className="h-auto min-h-8 w-full justify-start gap-2 px-3 text-start font-normal whitespace-normal text-muted-foreground"
                  onClick={() => dontAskAgain(engineId)}
                >
                  <BellOffIcon aria-hidden="true" />
                  {t('cloneQuality.dontAsk')}
                </Button>
              </div>
            </PopoverContent>
          </Popover>
        </div>
        <Button
          variant="ghost"
          size="icon-sm"
          className="rounded-full"
          aria-label={keep}
          title={keep}
          onClick={() => keepBestQuality(engineId)}
        >
          <XIcon aria-hidden="true" />
        </Button>
      </div>
    </div>
  );
}
