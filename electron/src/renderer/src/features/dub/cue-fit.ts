import type { DubSegment } from './dub-session';

export type CueFit = { tone: 'fits' | 'tight' | 'over'; overrun: number };

/** The colour each fit reads as, wherever a line shows it. */
export const FIT_TONE: Record<CueFit['tone'], string> = {
  fits: 'bg-success',
  tight: 'bg-warning',
  over: 'bg-destructive',
};

/**
 * How the dubbed speech fits its cue: measured once a take exists
 * (`fit_status`), estimated before (`plan`). Stretching the picture or slowing
 * the audio made it fit, which counts as tight.
 */
export function cueFit(segment: Pick<DubSegment, 'fit_status' | 'plan'>): CueFit | null {
  const measured = segment.fit_status;
  if (measured) {
    if (measured.status === 'overflows')
      return { tone: 'over', overrun: Math.max(0, measured.overflow_s ?? 0) };
    if (measured.status === 'fits') return { tone: 'fits', overrun: 0 };
    return { tone: 'tight', overrun: 0 };
  }
  const plan = segment.plan;
  if (!plan) return null;
  if (plan.status === 'impossible')
    return { tone: 'over', overrun: Math.max(0, plan.est_overrun_s ?? 0) };
  return { tone: plan.status === 'tight' ? 'tight' : 'fits', overrun: 0 };
}
