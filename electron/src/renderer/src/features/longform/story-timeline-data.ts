import { useEffect, useMemo, useState } from 'react';
import { apiJson } from '@/lib/api/client';
import { usePlaybackValue } from '@/lib/audio/playback-clock';
import { isNarrator } from './cast-color';
import {
  peakBuckets,
  type RenderPeaks,
  STORY_PLAYBACK,
  storyTimeline,
  type StoryTimeline as Timeline,
  timingContext,
} from './story-timeline-model';
import { getLongformResultState, type Draft } from './longform-session';

// The timeline dock's data: its layout of the script, the render's outline,
// and the script line it acts on.

export const ZOOM_LEVELS = [1, 1.5, 2, 3, 4, 6, 8, 12, 16, 24, 32] as const;
export const HEIGHT_KEY = 'voicestudio.stories.timelineHeight';
export const MIN_HEIGHT = 72;
export const MAX_HEIGHT = 480;
const DEFAULT_HEIGHT = 224;

const OPEN_KEY = 'voicestudio.stories.timelineOpen';
/** Whether the dock was left open (the default) or collapsed. */
export function readTimelineOpen() {
  try {
    return localStorage.getItem(OPEN_KEY) !== '0';
  } catch {
    return true;
  }
}
export function saveTimelineOpen(open: boolean) {
  try {
    localStorage.setItem(OPEN_KEY, open ? '1' : '0');
  } catch {
    // Storage unavailable: the choice still applies for this session.
  }
}

/** The dock's saved track-area height, clamped to what fits. */
export function readHeight() {
  try {
    const saved = Number(localStorage.getItem(HEIGHT_KEY));
    if (Number.isFinite(saved) && saved > 0)
      return Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, saved));
  } catch {
    // Storage unavailable: use the default.
  }
  return DEFAULT_HEIGHT;
}

/** The script laid out in time, shared by the gutter timecodes and the timeline dock. */
export function useStoryTimeline(draft: Draft): Timeline {
  const renderSeconds = usePlaybackValue(STORY_PLAYBACK, (clock) => clock.duration);
  // A result recovered only by finding its file name can't vouch that the file
  // holds that render's audio: it still plays, but clips keep their estimates.
  const verified = !getLongformResultState('stories').availabilityOnly;
  return useMemo(
    () =>
      storyTimeline(
        draft.lines,
        draft.globalSpeed,
        draft.output && verified
          ? {
              chapters: draft.outputChapters,
              duration: renderSeconds,
              failed: draft.outputFailedChapters,
              script: draft.outputScript,
              voices: timingContext(draft),
            }
          : undefined,
      ),
    [
      verified,
      draft.lines,
      draft.globalSpeed,
      draft.output,
      draft.outputChapters,
      draft.outputFailedChapters,
      draft.outputScript,
      renderSeconds,
      draft.cast,
      draft.voice,
      draft.language,
    ],
  );
}

const peaksCache = new Map<string, RenderPeaks>();
/** Each render gets a new file name, so keep only the last few outlines. */
export const PEAKS_CACHE_LIMIT = 4;
function cachePeaks(key: string, peaks: RenderPeaks) {
  peaksCache.delete(key);
  peaksCache.set(key, peaks);
  for (const old of peaksCache.keys()) {
    if (peaksCache.size <= PEAKS_CACHE_LIMIT) break;
    peaksCache.delete(old);
  }
}
/** Test seam: how many outlines are held. */
export const cachedPeakCount = () => peaksCache.size;

/**
 * The render's loudness outline from the backend (decoded there at a low
 * rate, so a long render costs the browser nothing), or null while loading,
 * on failure, or with no render. Cached per render and detail level.
 */
export function useRenderPeaks(output: string, seconds: number) {
  const buckets = peakBuckets(seconds);
  const key = output ? `${output}|${buckets}` : '';
  const [loaded, setLoaded] = useState<{ key: string; peaks: RenderPeaks } | null>(null);
  useEffect(() => {
    if (!key || peaksCache.has(key)) return;
    const controller = new AbortController();
    apiJson<RenderPeaks>(`/audio-peaks/${encodeURIComponent(output)}?buckets=${buckets}`, {
      signal: controller.signal,
    })
      .then((peaks) => {
        if (!Array.isArray(peaks?.peaks) || !(peaks.duration > 0)) return;
        cachePeaks(key, peaks);
        setLoaded({ key, peaks });
      })
      // The waveform is decoration: without it the clips still work.
      .catch(() => {});
    return () => controller.abort();
  }, [key, output, buckets]);
  if (!key) return null;
  return peaksCache.get(key) ?? (loaded?.key === key ? loaded.peaks : null);
}

/**
 * The track a line sits on. Lines with no (or a removed) speaker are read in
 * the default voice, which the script labels Narrator, so they share the
 * narrator's track when the cast has one.
 */
export function trackOf(cast: Draft['cast'], character?: string) {
  if (character && cast.some((member) => member.id === character)) return character;
  return cast.find(isNarrator)?.id ?? '';
}

// The script line last selected in the editor: M marks it, and mark steps start
// from it, when no measured render says which line the playhead is on.
let selectedLine: string | null = null;
export const selectedStoryLine = () => selectedLine;
export function noteSelectedStoryLine(id: string | null) {
  selectedLine = id;
}

/** Scroll a script line into view without taking focus, so editing keys keep working. */
export function revealStoryLine(id: string) {
  document
    .querySelector<HTMLElement>(`[data-line-id="${CSS.escape(id)}"]`)
    ?.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

/**
 * Select a script line and bring it into view: the caret goes to its text, or,
 * while editing is locked (a render running) and the text can't take focus,
 * to the line itself, so the inspector still follows the selection.
 */
export function focusStoryLine(id: string) {
  const block = document.querySelector<HTMLElement>(`[data-line-id="${CSS.escape(id)}"]`);
  if (!block) return;
  block.scrollIntoView({ block: 'center', behavior: 'smooth' });
  const text = block.querySelector('textarea');
  if (text && !text.disabled) {
    text.focus({ preventScroll: true });
    return;
  }
  if (!block.hasAttribute('tabindex')) block.tabIndex = -1;
  block.focus({ preventScroll: true });
}
