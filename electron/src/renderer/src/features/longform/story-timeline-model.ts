import { AUDIOBOOK_WPM } from '@shared/utils/audiobookScript';
import { parseChapterBody, pauseMilliseconds } from '@shared/utils/longformParser';
import { TAGS } from '@shared/utils/constants';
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

/** Rough length of a voiced reaction such as `[laughter]` or `[sigh]`. */
export const REACTION_SECONDS = 0.8;
const REACTIONS = new Set(TAGS.map((tag) => tag.toLowerCase()));
const BRACKET = /\[[^\]]*\]/g;

/**
 * Seconds of one line, from what the render will actually voice (the parser's
 * spans): their words at the audiobook reading rate and effective speed, each
 * reaction tag the engine voices (`[laughter]`), plus the silence of its
 * `[pause …]` markers (which speed leaves alone, and which a render keeps even
 * in a line with nothing to say).
 */
export function estimateLineSeconds(line: Line, globalSpeed: number) {
  if (isChapterLine(line.text)) return 0;
  const speed = (line.speed && line.speed > 0 ? line.speed : globalSpeed) || 1;
  let spoken = 0;
  for (const span of parseChapterBody(line.text)) {
    let reactions = 0;
    // The parser has already removed the markup that isn't spoken; a bracket
    // left in the text is a voiced reaction or literal text (`[Appendix]`).
    const spokenText = span.text.replace(BRACKET, (tag) => {
      if (!REACTIONS.has(tag.toLowerCase())) return tag;
      reactions++;
      return ' ';
    });
    const words = spokenText.split(/\s+/).filter(Boolean).length;
    // `[slow]`/`[fast]` set their span's own speed in place of the line's.
    const spanSpeed = (span.speed && span.speed > 0 ? span.speed : speed) || 1;
    spoken += ((words / AUDIOBOOK_WPM) * 60 + reactions * REACTION_SECONDS) / spanSpeed;
  }
  return spoken + pauseMilliseconds(line.text) / 1000;
}

/** What a render's sound depends on beyond each line's text. */
export interface VoiceContext {
  cast: Draft['cast'];
  /** The book voice, used by lines with no voice of their own or their speaker's. */
  voice: string | null;
  /** The language the render speaks in; changing it re-times every line. */
  language?: string;
}

/**
 * The context of a draft's render, from the same fields the render request
 * sends. Every caller builds it here, so the saved key and the live comparison
 * can never disagree about what counts.
 */
export function timingContext(draft: Pick<Draft, 'cast' | 'voice' | 'language'>): VoiceContext {
  return { cast: draft.cast, voice: draft.voice, language: draft.language };
}

/** The voice a line renders with, as the render resolves it. */
function lineVoice(line: Line, voices: VoiceContext | undefined) {
  if (!voices) return '';
  return (
    line.profileId ||
    voices.cast.find((member) => member.id === line.character)?.profileId ||
    voices.voice ||
    ''
  );
}

/** A short fingerprint of what a line renders as: its text, speaker, voice and speed. */
function lineKey(line: Line, voices?: VoiceContext) {
  let hash = 0x811c9dc5;
  for (const value of [
    line.id,
    line.text,
    line.character ?? '',
    String(line.speed ?? ''),
    lineVoice(line, voices),
  ]) {
    for (let i = 0; i < value.length; i++) hash = Math.imul(hash ^ value.charCodeAt(i), 0x01000193);
    hash = Math.imul(hash ^ 0x1f, 0x01000193);
  }
  return (hash >>> 0).toString(36);
}

const KEY_PREFIX = 'story-timing:v4:';
/** Keys saved before v4 do not record which lines were headings or silent. */
const LEGACY_PREFIX = 'story-timing:v3:';

/** Ends the key of a line with nothing to say, and of a chapter heading, so a
 *  render remembers what each line was after it is edited or deleted. */
const SILENT_MARK = '~';
const HEADING_MARK = '#';

/** A line key without its kind mark. */
const bareKey = (key: string) =>
  key.endsWith(SILENT_MARK) || key.endsWith(HEADING_MARK) ? key.slice(0, -1) : key;

/** A saved key's parts, or null when it is from before keys existed. */
function parseKey(renderKey: string) {
  const legacy = renderKey.startsWith(LEGACY_PREFIX);
  if (!legacy && !renderKey.startsWith(KEY_PREFIX)) return null;
  const [speed = '', language = '', keys = ''] = renderKey
    .slice((legacy ? LEGACY_PREFIX : KEY_PREFIX).length)
    .split(':');
  return { legacy, speed, language, keys: keys ? keys.split(',') : [] };
}

/** Whether two saved keys describe the same script, whatever version saved them. */
function sameTimingKey(a: string, b: string) {
  const [x, y] = [parseKey(a), parseKey(b)];
  return (
    !!x &&
    !!y &&
    x.speed === y.speed &&
    x.language === y.language &&
    x.keys.map(bareKey).join(',') === y.keys.map(bareKey).join(',')
  );
}

/**
 * A fingerprint of everything that sets the timing: book speed, then each
 * line's key in order. Saved with a render, so the timeline only maps the
 * render's real durations onto the script it was made from, and the editor
 * can tell which lines changed since.
 */
export function storyTimingKey(lines: Line[], globalSpeed: number, voices?: VoiceContext) {
  return (
    KEY_PREFIX +
    globalSpeed +
    ':' +
    encodeURIComponent(voices?.language ?? '') +
    ':' +
    lines
      .map((line) => {
        if (isChapterLine(line.text)) return lineKey(line, voices) + HEADING_MARK;
        const silent = estimateLineSeconds(line, 1) === 0;
        return lineKey(line, voices) + (silent ? SILENT_MARK : '');
      })
      .join(',')
  );
}

/**
 * Ids of lines that would sound different from the render saved with
 * `renderKey`: edited, re-cast, re-timed or added since. Every line counts as
 * changed after a book speed change. Empty when there is no key to compare
 * (no render, or one saved before keys existed).
 */
export function linesChangedSinceRender(
  lines: Line[],
  globalSpeed: number,
  renderKey: string,
  voices?: VoiceContext,
) {
  const changed = new Set<string>();
  const parsed = parseKey(renderKey);
  if (!parsed) return changed;
  const rendered = new Set(parsed.keys.map(bareKey));
  const sameWhole =
    parsed.speed === String(globalSpeed) &&
    parsed.language === encodeURIComponent(voices?.language ?? '');
  for (const line of lines) {
    if (isChapterLine(line.text)) continue;
    if (!sameWhole || !rendered.has(lineKey(line, voices))) changed.add(line.id);
  }
  return changed;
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
/**
 * Spoken chapters, as line indexes: runs of lines between `# ` headings that
 * contain speech. A render makes one chapter per run, in this order.
 */
function spokenChapters(lines: Line[], estimates: number[]) {
  const groups: number[][] = [];
  let current: number[] = [];
  lines.forEach((line, index) => {
    if (isChapterLine(line.text)) {
      if (current.some((i) => estimates[i] > 0)) groups.push(current);
      current = [];
    } else current.push(index);
  });
  if (current.some((i) => estimates[i] > 0)) groups.push(current);
  return groups;
}

/**
 * Ids of spoken lines in chapters the last render failed, so they have no
 * audio. Chapters are rebuilt from the render's own key, which lists every line
 * it was made from in order, so a line keeps the chapter it was rendered in
 * when it moves. Lines edited or added since are not in the key (they show as
 * changed instead). When the chapters cannot be rebuilt (a key saved before
 * line kinds were recorded, missing a line) or do not match the render's, it
 * is unknown, and none are marked.
 */
export function linesInFailedChapters(
  lines: Line[],
  globalSpeed: number,
  renderKey: string,
  chapters: readonly AudiobookRenderChapter[] | undefined,
  voices?: VoiceContext,
) {
  const failed = new Set<string>();
  if (!chapters?.some((chapter) => chapter.status === 'failed')) return failed;
  const parsed = parseKey(renderKey);
  if (!parsed) return failed;
  const current = new Map(lines.map((line) => [lineKey(line, voices), line]));
  const rendered: Line[] = [];
  for (const key of parsed.keys) {
    const line = current.get(bareKey(key));
    if (line) rendered.push(line);
    // An older key does not say whether a line no longer in the script was a
    // heading, so the chapters cannot be rebuilt.
    else if (parsed.legacy) return failed;
    // Otherwise the line still counts as it did in the render.
    else
      rendered.push({
        id: '',
        text: key.endsWith(HEADING_MARK) ? '# x' : key.endsWith(SILENT_MARK) ? '' : 'x',
        profileId: null,
      });
  }
  const estimates = rendered.map((line) => estimateLineSeconds(line, globalSpeed));
  const groups = spokenChapters(rendered, estimates);
  if (groups.length !== chapters.length) return failed;
  groups.forEach((group, g) => {
    if (chapters[g].status !== 'failed') return;
    for (const i of group) if (estimates[i] > 0 && rendered[i].id) failed.add(rendered[i].id);
  });
  return failed;
}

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
    /** Who voices each line now, to compare with the render's key. */
    voices?: VoiceContext;
  },
): StoryTimeline {
  const estimates = lines.map((line) => estimateLineSeconds(line, globalSpeed));
  const groups = spokenChapters(lines, estimates);

  const scale = Array.from({ length: lines.length }, () => 1);
  let measured = false;
  // A render of an older version of the script can't place today's lines, and
  // one with no saved key (resumed, or from before keys existed) can't prove
  // it matches, so only a matching key lets real durations in.
  const sameScript =
    !!render?.script &&
    sameTimingKey(render.script, storyTimingKey(lines, globalSpeed, render.voices));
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

/** A render's loudness outline from /audio-peaks: `peaks` (0-100) evenly spread over `duration`. */
export interface RenderPeaks {
  duration: number;
  peaks: number[];
}

/** Peaks per second requested for a render: enough detail at the deepest zoom. */
export function peakBuckets(seconds: number) {
  return Math.max(200, Math.min(20000, Math.round(seconds * 20)));
}

/**
 * The outline of `[start, end)` of the render in `bins` columns, each the
 * loudest peak it covers, for drawing a clip's waveform.
 */
export function clipOutline(render: RenderPeaks, start: number, end: number, bins: number) {
  const { peaks, duration } = render;
  if (!peaks.length || duration <= 0 || end <= start || bins < 1) return [];
  const perSecond = peaks.length / duration;
  const from = Math.max(0, Math.floor(start * perSecond));
  const to = Math.min(peaks.length, Math.max(from + 1, Math.ceil(end * perSecond)));
  const count = Math.max(1, Math.min(bins, to - from));
  return Array.from({ length: count }, (_, i) => {
    let loudest = 0;
    const a = from + Math.floor((i * (to - from)) / count);
    const b = from + Math.floor(((i + 1) * (to - from)) / count);
    for (let k = a; k < Math.max(b, a + 1); k++) loudest = Math.max(loudest, peaks[k] ?? 0);
    return loudest;
  });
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

/** Where a dragged clip lands: right after one line, or before the first. */
export type DropSlot = { after: string } | { before: string };

/**
 * The slot a clip whose leading edge is dragged to `seconds` drops into on a
 * magnetic timeline: the other clips close the gap it left, and it goes after
 * the last one whose middle that edge has passed (so a drop just past a
 * chapter's last clip stays in that chapter), or before the first. A clip left
 * at its own start keeps its place, however long it is. Null when the clip
 * would land where it already is: the script keeps chapter headings between
 * lines and the timeline does not show them, so "after the previous line"
 * could still pull a chapter's first line back into the chapter before.
 */
export function dropSlot(clips: TimelineClip[], dragged: string, seconds: number): DropSlot | null {
  const others = clips.filter((clip) => clip.id !== dragged);
  if (!others.length) return null;
  const length = (clip: TimelineClip) => clip.end - clip.start;
  let at = 0;
  let landed = 0;
  for (const clip of others) {
    if (seconds < at + length(clip) / 2) break;
    landed += 1;
    at += length(clip);
  }
  if (landed === clips.findIndex((clip) => clip.id === dragged)) return null;
  return landed ? { after: others[landed - 1].id } : { before: others[0].id };
}

/** Clip positions once `dragged` drops into `slot`: the rest close up around it. */
export function magneticLayout(clips: TimelineClip[], dragged: string, slot: DropSlot | null) {
  const moving = clips.find((clip) => clip.id === dragged);
  if (!moving || !slot) return clips;
  const order = clips.filter((clip) => clip.id !== dragged);
  const anchor = order.findIndex(
    (clip) => clip.id === ('after' in slot ? slot.after : slot.before),
  );
  order.splice('after' in slot ? anchor + 1 : Math.max(anchor, 0), 0, moving);
  let at = 0;
  return order.map((clip) => {
    const placed = { ...clip, start: at, end: at + clip.end - clip.start };
    at = placed.end;
    return placed;
  });
}

/** The script with line `id` moved into `slot`. */
export function placeLine<T extends { id: string }>(lines: T[], id: string, slot: DropSlot): T[] {
  const moving = lines.find((line) => line.id === id);
  const target = 'after' in slot ? slot.after : slot.before;
  if (!moving || target === id) return lines;
  const rest = lines.filter((line) => line.id !== id);
  const anchor = rest.findIndex((line) => line.id === target);
  if (anchor < 0) return lines;
  rest.splice('after' in slot ? anchor + 1 : anchor, 0, moving);
  return rest.every((line, i) => line === lines[i]) ? lines : rest;
}

/** `M:SS`, or `H:MM:SS` from an hour on. */
/** A speed such as 1.25×, written with the app language's decimal mark (1,25×). */
export function formatSpeed(speed: number, language: string) {
  return (
    new Intl.NumberFormat(language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(
      speed,
    ) + '×'
  );
}

export function formatLineTime(seconds: number) {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}
