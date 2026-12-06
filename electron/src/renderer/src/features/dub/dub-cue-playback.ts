import type { DubSegment, DubSession } from './dub-session';

export type CueBounds = { start: number; end: number };
export type CuePlaybackByLanguage = Record<string, Record<string, CueBounds>>;
export type PublishedCuePlayback = Record<
  string,
  { revision: string; cues: Record<string, CueBounds> }
>;

/**
 * How late a cue edit may reach: the end of the source recording. A
 * subtitle-only project has no recording, so its timeline is free to grow.
 */
export function dubCueEditDuration(
  session: Pick<DubSession, 'duration' | 'subtitleOnly'>,
): number | undefined {
  return session.subtitleOnly ? undefined : session.duration || undefined;
}

function readBounds(value: unknown): CueBounds | null {
  if (!value || typeof value !== 'object') return null;
  const { start, end } = value as Partial<CueBounds>;
  return typeof start === 'number' &&
    typeof end === 'number' &&
    Number.isFinite(start) &&
    Number.isFinite(end) &&
    start >= 0 &&
    end > start
    ? { start, end }
    : null;
}

export function readCuePlayback(value: unknown): Record<string, CueBounds> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value).flatMap(([id, candidate]) => {
      const bounds = readBounds(candidate);
      return bounds ? [[id, bounds]] : [];
    }),
  );
}

export function readPublishedCuePlayback(value: unknown): PublishedCuePlayback {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value).flatMap(([track, entry]) => {
      if (!entry || typeof entry !== 'object') return [];
      const { revision, cues } = entry as { revision?: unknown; cues?: unknown };
      return typeof revision === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(revision)
        ? [[track, { revision, cues: readCuePlayback(cues) }]]
        : [];
    }),
  );
}

export function restoreCuePlayback(
  value: unknown,
  tracks: string[],
  segments: DubSegment[],
): CuePlaybackByLanguage {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return Object.fromEntries(
      tracks
        .filter((track) => Object.hasOwn(value, track))
        .map((track) => [track, readCuePlayback((value as Record<string, unknown>)[track])]),
    );
  }
  // Older projects kept fit status for the last render only. A single track is
  // the only case where we can safely associate that timing with a language.
  if (tracks.length !== 1) return {};
  const cues = Object.fromEntries(
    segments.flatMap((cue) => {
      const bounds = readBounds({
        start: cue.fit_status?.placed_start,
        end: cue.fit_status?.placed_end,
      });
      return bounds ? [[cue.id, bounds]] : [];
    }),
  );
  return { [tracks[0]]: cues };
}

export function cuePlaybackBounds(
  playback: CuePlaybackByLanguage | undefined,
  track: string,
  cue: DubSegment,
): CueBounds {
  if (track === 'original') return cue;
  const cues = playback?.[track];
  return cues && Object.hasOwn(cues, cue.id) ? cues[cue.id] : cue;
}
