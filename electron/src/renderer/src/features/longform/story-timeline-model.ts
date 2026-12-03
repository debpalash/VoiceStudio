import { scriptStats } from '@shared/utils/audiobookScript';
import { pauseMilliseconds } from '@shared/utils/longformParser';
import { isChapterLine } from '@shared/utils/storyExport';
import type { AudiobookRenderChapter, Draft } from './longform-session';

type Line = Draft['lines'][number];

/** The playback source the Stories render player publishes its clock on. */
export const STORY_PLAYBACK = 'longform-stories';

export interface TimelineClip {
  id: string;
  character?: string;
  start: number;
  end: number;
}

export interface StoryTimeline {
  clips: TimelineClip[];
  /** Start of every line (headings included), indexed like `lines`. */
  starts: number[];
  total: number;
  /** Positions come from a finished render's real durations, not only word estimates. */
  measured: boolean;
}

/**
 * Seconds of one line: its words at the audiobook reading rate and effective
 * speed, plus the silence of its `[pause …]` markers (which speed leaves alone,
 * and which a render keeps even in a line with nothing to say).
 */
export function estimateLineSeconds(line: Line, globalSpeed: number) {
  if (isChapterLine(line.text)) return 0;
  const speed = (line.speed && line.speed > 0 ? line.speed : globalSpeed) || 1;
  return scriptStats(line.text).runtimeSec / speed + pauseMilliseconds(line.text) / 1000;
}

/**
 * A fingerprint of everything that sets the timing: line order, text, speaker
 * and speed. Saved with a render, so the timeline only maps the render's real
 * durations onto the script it was made from.
 */
export function storyTimingKey(lines: Line[], globalSpeed: number) {
  let hash = 0x811c9dc5;
  const add = (value: string) => {
    for (let i = 0; i < value.length; i++) hash = Math.imul(hash ^ value.charCodeAt(i), 0x01000193);
    hash = Math.imul(hash ^ 0x1f, 0x01000193);
  };
  add(String(globalSpeed));
  for (const line of lines) {
    add(line.id);
    add(line.text);
    add(line.character ?? '');
    add(String(line.speed ?? ''));
  }
  return `story-timing:${lines.length}:${(hash >>> 0).toString(36)}`;
}

function chapterSeconds(chapter: AudiobookRenderChapter) {
  if (Number.isFinite(chapter.duration_ms) && Number(chapter.duration_ms) > 0)
    return Number(chapter.duration_ms) / 1000;
  if (Number.isFinite(chapter.duration_s) && Number(chapter.duration_s) > 0)
    return Number(chapter.duration_s);
  return 0;
}

/**
 * Lay the script out in time. Every line gets an estimated length; when a
 * render is available its real durations rescale the estimates so the clips
 * and timecodes line up with the audio:
 *
 * - per chapter, when the render reports one duration per spoken chapter (a
 *   render splits at `# ` headings and skips chapters with nothing to say, as
 *   storyToSpans does);
 * - otherwise across the whole story, when the audio's total length is known.
 *
 * Without a render the layout is the word-rate estimate.
 */
export function storyTimeline(
  lines: Line[],
  globalSpeed: number,
  render?: {
    chapters?: AudiobookRenderChapter[];
    duration?: number;
    /** Chapters the render skipped after failing. */
    failed?: number;
    /** storyTimingKey of the script the render was made from ('' when unknown). */
    script?: string;
  },
): StoryTimeline {
  const estimates = lines.map((line) => estimateLineSeconds(line, globalSpeed));
  // Spoken chapters: runs of lines between headings that contain speech.
  const groups: number[][] = [];
  let current: number[] = [];
  lines.forEach((line, index) => {
    if (isChapterLine(line.text)) {
      if (current.some((i) => estimates[i] > 0)) groups.push(current);
      current = [];
    } else current.push(index);
  });
  if (current.some((i) => estimates[i] > 0)) groups.push(current);

  const scale = Array.from({ length: lines.length }, () => 1);
  let measured = false;
  // A render of an older version of the script can't place today's lines.
  const sameScript = !render?.script || render.script === storyTimingKey(lines, globalSpeed);
  const chapters = sameScript ? (render?.chapters ?? []) : [];
  // A failed chapter is missing from the audio: its lines take no time.
  const failed = chapters.map((chapter) => chapter.status === 'failed');
  const rendered = chapters.map(chapterSeconds);
  if (
    rendered.length === groups.length &&
    groups.length > 0 &&
    rendered.every((s, g) => s > 0 || failed[g])
  ) {
    groups.forEach((group, g) => {
      const estimated = group.reduce((sum, i) => sum + estimates[i], 0);
      for (const i of group) scale[i] = failed[g] ? 0 : estimated > 0 ? rendered[g] / estimated : 1;
    });
    measured = true;
  } else if (sameScript && !render?.failed && render?.duration && render.duration > 0) {
    const estimated = estimates.reduce((sum, s) => sum + s, 0);
    if (estimated > 0) scale.fill(render.duration / estimated);
    measured = estimated > 0;
  }

  const starts: number[] = [];
  const clips: TimelineClip[] = [];
  let at = 0;
  lines.forEach((line, index) => {
    starts.push(at);
    const length = estimates[index] * scale[index];
    if (length > 0)
      clips.push({ id: line.id, character: line.character, start: at, end: at + length });
    at += length;
  });
  return { clips, starts, total: at, measured };
}

/** The clip playing at `time`, or null between and after clips. */
export function clipAt(clips: TimelineClip[], time: number) {
  let low = 0;
  let high = clips.length - 1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    const clip = clips[mid];
    if (time < clip.start) high = mid - 1;
    else if (time >= clip.end) low = mid + 1;
    else return clip;
  }
  return null;
}

/** `M:SS`, or `H:MM:SS` from an hour on. */
export function formatLineTime(seconds: number) {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}
