import type { DubSegment } from './dub-session';

export type CueFit = { tone: 'fits' | 'tight' | 'over'; overrun: number };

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

export interface SpeakerLanes {
  /** Speaker ids in order of first appearance; '' for cues without one. */
  names: string[];
  /** Lane per cue id; every cue is in lane 0 when there is a single speaker. */
  laneOf: ReadonlyMap<string, number>;
}

/** One row per speaker, so who talks when, and overlaps, read at a glance. */
export function speakerLanes(
  segments: readonly Pick<DubSegment, 'id' | 'speaker_id'>[],
): SpeakerLanes {
  const names: string[] = [];
  const laneOf = new Map<string, number>();
  for (const segment of segments) {
    const name = segment.speaker_id ?? '';
    let lane = names.indexOf(name);
    if (lane < 0) lane = names.push(name) - 1;
    laneOf.set(segment.id, lane);
  }
  return { names: names.length ? names : [''], laneOf };
}

const STEPS = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** Ruler marks at a round step that leaves at least `spacing` pixels between labels. */
export function rulerTicks(duration: number, width: number, spacing = 72): number[] {
  if (!(duration > 0) || !(width > 0)) return [];
  const least = (duration / width) * spacing;
  const step = STEPS.find((value) => value >= least) ?? Math.ceil(least / 3600) * 3600;
  const ticks: number[] = [];
  for (let time = 0; time <= duration + 1e-6; time += step) ticks.push(Number(time.toFixed(3)));
  return ticks;
}

/**
 * Track geometry, in pixels: the source waveform in a strip of its own, then
 * one fixed-height lane per speaker. A taller panel never stretches cues into a
 * wall; it just has room for more lanes.
 */
export const WAVE_PX = 40;
export const LANE_PX = 30;
export const laneTop = (lane: number) => WAVE_PX + lane * LANE_PX;
export const trackHeight = (lanes: number) => laneTop(Math.max(1, lanes)) + 4;
