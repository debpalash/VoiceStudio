import { Store } from '@tanstack/store';
import type { DubSegment } from './dub-session';

/** Preview speeds a reviewer steps through with `,` and `.`. */
export const REVIEW_RATES = [0.75, 1, 1.25, 1.5] as const;

const KEY = 'voicestudio.dub.reviewed.v1';
/** Enough projects to cover current work without growing the store forever. */
const MAX_SCOPES = 40;

function readReviewed(): Record<string, string[]> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(KEY) || '{}');
    return stored && typeof stored === 'object' ? (stored as Record<string, string[]>) : {};
  } catch {
    return {};
  }
}

/**
 * Reviewing a dub by ear: the preview speed, whether the selected line loops,
 * and which lines the user has marked as checked. Marks are kept on this
 * device, per project and language.
 */
export const dubReview = new Store<{
  rate: number;
  loop: boolean;
  reviewed: Record<string, string[]>;
}>({ rate: 1, loop: false, reviewed: readReviewed() });

export const reviewScope = (jobId: string | null | undefined, code: string | undefined) =>
  jobId ? `${jobId}:${code || ''}` : '';

/** A mark names the words it checked, so editing a line clears its mark. */
export function reviewToken(segment: Pick<DubSegment, 'id' | 'text'>): string {
  let hash = 0;
  for (let index = 0; index < segment.text.length; index += 1)
    hash = (hash * 31 + segment.text.charCodeAt(index)) | 0;
  return `${segment.id}:${hash}`;
}

export const isReviewed = (
  reviewed: Record<string, string[]>,
  scope: string,
  segment: Pick<DubSegment, 'id' | 'text'>,
) => Boolean(scope && reviewed[scope]?.includes(reviewToken(segment)));

export function reviewedCount(
  reviewed: Record<string, string[]>,
  scope: string,
  segments: readonly Pick<DubSegment, 'id' | 'text'>[],
): number {
  const marks = new Set(reviewed[scope]);
  return marks.size ? segments.filter((segment) => marks.has(reviewToken(segment))).length : 0;
}

/** The first unchecked line after `afterId`, wrapping to the start. */
export function nextUnreviewed<T extends Pick<DubSegment, 'id' | 'text'>>(
  reviewed: Record<string, string[]>,
  scope: string,
  segments: readonly T[],
  afterId: string | null,
): T | undefined {
  const marks = new Set(reviewed[scope]);
  const from = segments.findIndex((segment) => segment.id === afterId) + 1;
  return [...segments.slice(from), ...segments.slice(0, from)].find(
    (segment) => !marks.has(reviewToken(segment)),
  );
}

export function setReviewed(
  scope: string,
  segment: Pick<DubSegment, 'id' | 'text'>,
  on: boolean,
): void {
  if (!scope) return;
  dubReview.setState((state) => {
    // Marks for earlier wordings of this line go with the change.
    const kept = (state.reviewed[scope] || []).filter(
      (token) => !token.startsWith(`${segment.id}:`),
    );
    const marks = on ? [...kept, reviewToken(segment)] : kept;
    const { [scope]: _dropped, ...others } = state.reviewed;
    const scopes = Object.entries(others).slice(-(MAX_SCOPES - 1));
    const reviewed = Object.fromEntries(marks.length ? [...scopes, [scope, marks]] : scopes);
    try {
      localStorage.setItem(KEY, JSON.stringify(reviewed));
    } catch {
      // The marks still apply for this session.
    }
    return { ...state, reviewed };
  });
}

export const setReviewLoop = (loop: boolean) => dubReview.setState((state) => ({ ...state, loop }));

/** Steps to the next slower (-1) or faster (1) speed, or wraps round on a click (0). */
export function stepReviewRate(direction: -1 | 0 | 1): void {
  dubReview.setState((state) => {
    const at = Math.max(0, REVIEW_RATES.indexOf(state.rate as (typeof REVIEW_RATES)[number]));
    const next =
      direction === 0
        ? (at + 1) % REVIEW_RATES.length
        : Math.min(REVIEW_RATES.length - 1, Math.max(0, at + direction));
    return { ...state, rate: REVIEW_RATES[next] };
  });
}

/** Characters spoken per second, by language; mirrors the backend's planning table. */
const RATE_CPS: Record<string, number> = {
  en: 15,
  de: 14,
  fr: 15,
  es: 15.5,
  it: 15,
  pt: 15,
  ja: 10,
  ko: 10,
  zh: 6,
  hi: 17,
  bn: 17,
  ta: 14,
  te: 14,
  mr: 16,
  gu: 16,
  kn: 14,
  ml: 14,
  pa: 16,
  or: 16,
  ur: 13,
  ar: 12,
  he: 12,
  fa: 13,
  th: 10,
  vi: 16,
  id: 14,
  ms: 14,
};

/**
 * Roughly how long `text` takes to speak. The project's own planned lines set
 * the pace when it has them (they reflect the chosen voice); otherwise the
 * language's usual rate does.
 */
export function estimateSpeechSeconds(
  text: string,
  code: string | undefined,
  segments: readonly Pick<DubSegment, 'text' | 'plan'>[],
): number {
  const length = text.trim().length;
  if (!length) return 0;
  let characters = 0;
  let seconds = 0;
  for (const segment of segments) {
    if (!segment.plan?.est_dur_s || !segment.text.trim()) continue;
    characters += segment.text.trim().length;
    seconds += segment.plan.est_dur_s;
  }
  const cps =
    seconds > 3 && characters > 30
      ? characters / seconds
      : (RATE_CPS[(code || '').toLowerCase().split('-')[0]] ?? 13);
  return length / cps;
}
