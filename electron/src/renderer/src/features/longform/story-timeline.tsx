import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import {
  AudioWaveformIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  FoldHorizontalIcon,
  BetweenVerticalEndIcon,
  BetweenVerticalStartIcon,
  ScanLineIcon,
  ScissorsIcon,
  XIcon,
  SkipBackIcon,
  SkipForwardIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from 'lucide-react';
import { WaveformPlayer } from '@/components/waveform-player';
import { apiJson } from '@/lib/api/client';
import type { MediaPlayerInstance } from '@/components/media-player';
import { requestPlaybackSeek, usePlaybackValue } from '@/lib/audio/playback-clock';
import { castColor, isNarrator } from './cast-color';
import { IconAction, InfoTip } from './story-chips';
import { TimelineTracks } from './story-timeline-tracks';
import { useSkimAudio, useSkimming } from './story-skim';
import {
  clipAt,
  formatLineTime,
  type DropSlot,
  STORY_PLAYBACK,
  storyTimeline,
  type StoryTimeline as Timeline,
  linesChangedSinceRender,
  timingContext,
  peakBuckets,
  type RenderPeaks,
} from './story-timeline-model';
import { getLongformResultState, type Draft, type Line } from './longform-session';
import {
  bladeIndex,
  nextMarked,
  setRangeEnd,
  splitStoryLine,
  toggleMark,
  type PlayRange,
} from './story-edit-tools';

const ZOOM_LEVELS = [1, 1.5, 2, 3, 4, 6, 8, 12, 16, 24, 32] as const;
const HEIGHT_KEY = 'voicestudio.stories.timelineHeight';
const MIN_HEIGHT = 72;
const MAX_HEIGHT = 480;
const DEFAULT_HEIGHT = 224;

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

export type TransportAction =
  | 'toggle'
  | 'pause'
  | 'back'
  | 'forward'
  | 'start'
  | 'end'
  | 'skim'
  | 'fit'
  | 'previousLine'
  | 'nextLine'
  | 'mark'
  | 'previousMark'
  | 'nextMark'
  | 'setIn'
  | 'setOut'
  | 'clearRange'
  | 'blade';

/**
 * The editing-suite key for a keydown, or null. Keys typed into a field, or
 * with a modifier held, stay with the field and the app.
 */
export function transportAction(event: {
  key: string;
  target: EventTarget | null;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey?: boolean;
}): TransportAction | null {
  const target = event.target as HTMLElement | null;
  if (target?.closest?.('input, textarea, select, [contenteditable=""], [contenteditable="true"]'))
    return null;
  // Matched by physical key: on macOS, Option+X types a symbol instead of x.
  const code = (event as { code?: string }).code;
  const letter = code?.startsWith('Key') ? code.slice(3).toLowerCase() : event.key.toLowerCase();
  // Final Cut's Option+X clears the range; Ctrl/⌘+B blades at the playhead.
  if (event.altKey && !event.ctrlKey && !event.metaKey && letter === 'x') return 'clearRange';
  if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && letter === 'b')
    return 'blade';
  if (event.altKey || event.ctrlKey || event.metaKey) return null;
  // A focused button or link already acts on Space.
  if (event.key === ' ' && target?.closest?.('button, a, [role="button"], [role="slider"]'))
    return null;
  // Letters by physical key too, so J/K/L, S, M, I and O work on any keyboard layout.
  switch (letter) {
    case ' ':
      return 'toggle';
    case 'k':
      return 'pause';
    case 'j':
      return 'back';
    case 'l':
      return 'forward';
    case 'home':
      return 'start';
    case 'end':
      return 'end';
    // Final Cut's keys: S turns skimming on or off, Shift+Z fits the story.
    case 's':
      return event.shiftKey ? null : 'skim';
    case 'z':
      return event.shiftKey ? 'fit' : null;
    // ↑/↓ step between edit points (here, line starts), as in Final Cut.
    case 'arrowup':
      return event.shiftKey ? 'previousMark' : 'previousLine';
    case 'arrowdown':
      return event.shiftKey ? 'nextMark' : 'nextLine';
    // M marks the line for review; I and O set the in and out points.
    case 'm':
      return event.shiftKey ? null : 'mark';
    case 'i':
      return event.shiftKey ? null : 'setIn';
    case 'o':
      return event.shiftKey ? null : 'setOut';
    default:
      return null;
  }
}

/** How far into a line ↑ still counts as its start, so ↑ there goes back one more. */
const LINE_START_SLACK = 0.25;
/**
 * The line start ↑ or ↓ moves the playhead to from `time`, or null at either
 * end. Starts are sorted and deduplicated so stacked clips count once.
 */
export function lineStep(starts: readonly number[], time: number, direction: -1 | 1) {
  const sorted = [...new Set(starts)].sort((a, b) => a - b);
  if (direction > 0) return sorted.find((start) => start > time + 0.01) ?? null;
  // The line the playhead is in; right at its start, ↑ goes to the one before.
  // Only that line's start gets the slack, so a short line before it is kept.
  let current = -1;
  for (let i = 0; i < sorted.length && sorted[i] <= time + 0.01; i++) current = i;
  if (current < 0) return null;
  if (time - sorted[current] > LINE_START_SLACK) return sorted[current];
  return current > 0 ? sorted[current - 1] : null;
}

/** Playback speeds L steps through while playing, as in editing suites. */
const SHUTTLE_RATES = [1, 1.5, 2] as const;
const JUMP_BACK_SECONDS = 5;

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

/**
 * The editor's bottom dock, laid out like an editing suite: the render's play
 * bar, then one track per speaker with each line as a clip. Clips sit where the
 * line plays in the last render (or at estimated positions before one exists);
 * the playhead follows playback, and clicking a clip selects its line and
 * moves the playhead there.
 */
export function StoryTimeline({
  draft,
  src,
  actions,
  status,
  onMoveLine,
  onChangeLines,
}: {
  draft: Draft;
  /** Replace the script's lines (blade, marks); absent while editing is locked. */
  onChangeLines?: (lines: Line[]) => void;
  /** Move a line by dragging its clip; absent while editing is locked. */
  onMoveLine?: (id: string, slot: DropSlot) => void;
  /** The last render's audio URL, when there is one. */
  src: string | null;
  /** Render actions (download, cue sheet) shown in the header. */
  actions?: ReactNode;
  /** What the play bar is playing (the last completed render, partial-render notes). */
  status?: ReactNode;
}) {
  const { t } = useTranslation();
  const timeline = useStoryTimeline(draft);
  const changed = useMemo(
    () =>
      draft.output
        ? linesChangedSinceRender(
            draft.lines,
            draft.globalSpeed,
            draft.outputScript,
            timingContext(draft),
          ).size
        : 0,
    [
      draft.output,
      draft.lines,
      draft.globalSpeed,
      draft.outputScript,
      draft.cast,
      draft.voice,
      draft.language,
    ],
  );
  const time = usePlaybackValue(STORY_PLAYBACK, (clock) => clock.time);
  const renderSeconds = usePlaybackValue(STORY_PLAYBACK, (clock) => clock.duration);
  const [open, setOpen] = useState(true);
  const [zoomIndex, setZoomIndex] = useState(0);
  const zoom = ZOOM_LEVELS[zoomIndex];
  const total = Math.max(timeline.total, 1);

  const rowOf = useCallback((character?: string) => trackOf(draft.cast, character), [draft.cast]);
  const tracks = useMemo(() => {
    const used = new Set(timeline.clips.map((clip) => trackOf(draft.cast, clip.character)));
    const rows = draft.cast
      .filter((member) => used.has(member.id))
      .map((member) => ({
        id: member.id,
        name: member.name,
        color: castColor(draft.cast, member.id),
      }));
    if (used.has('')) rows.push({ id: '', name: t('stories.speakerNone'), color: undefined });
    return rows;
  }, [draft.cast, timeline.clips, t]);
  const lineText = useMemo(
    () => new Map(draft.lines.map((line) => [line.id, line.text])),
    [draft.lines],
  );
  const textOf = useCallback((id: string) => lineText.get(id) ?? '', [lineText]);

  // Editing-suite keys for the render: Space plays or pauses, J jumps back,
  // K pauses, L plays (again for faster), Home/End go to either end.
  const player = useRef<MediaPlayerInstance | null>(null);
  const [skimming, toggleSkimming] = useSkimming();
  const shown = open && timeline.clips.length > 0;
  // Line steps need a render whose clips match its audio.
  const canStep = Boolean(src) && timeline.measured && timeline.clips.length > 0;
  const starts = useMemo(() => timeline.clips.map((clip) => clip.start), [timeline.clips]);
  const [range, setRange] = useState<PlayRange>({ in: null, out: null });
  // A new render has different timings: its range starts empty.
  useEffect(() => setRange({ in: null, out: null }), [src]);
  const edit = {
    lines: draft.lines,
    clips: timeline.clips,
    onChangeLines,
    range,
  };
  const view = useRef({ shown, toggleSkimming, canStep, starts, edit });
  /** The line edits act on: the one under the playhead, else the selected line. */
  const currentLine = () => {
    const media = player.current;
    const { clips } = view.current.edit;
    if (media && view.current.canStep) return clipAt(clips, media.currentTime)?.id ?? null;
    return selectedStoryLine();
  };
  const markLine = () => {
    const { lines, onChangeLines: change } = view.current.edit;
    const id = currentLine();
    if (change && id) change(toggleMark(lines, id));
  };
  const blade = () => {
    const media = player.current;
    const { lines, clips, onChangeLines: change } = view.current.edit;
    if (!media || !change || !view.current.canStep) return;
    const clip = clipAt(clips, media.currentTime);
    const line = clip && lines.find((l) => l.id === clip.id);
    if (!clip || !line) return;
    const fraction = (media.currentTime - clip.start) / Math.max(clip.end - clip.start, 0.001);
    const next = splitStoryLine(lines, clip.id, bladeIndex(line.text, fraction));
    if (next) change(next);
  };
  // The last mark jumped to, and the playhead then: a mark in a chapter that
  // failed to render has no clip and doesn't move the playhead, so the next
  // jump starts from the mark itself rather than the line under the playhead.
  const markCursor = useRef<{ id: string; at: number[] } | null>(null);
  const stepMark = (direction: -1 | 1) => {
    const { lines, clips } = view.current.edit;
    const now = player.current?.currentTime ?? 0;
    const cursor = markCursor.current;
    const from =
      cursor && cursor.at.some((t) => Math.abs(t - now) < 0.05) ? cursor.id : currentLine();
    const target = nextMarked(lines, from, direction);
    if (!target) return;
    noteSelectedStoryLine(target.id);
    revealStoryLine(target.id);
    const clip = view.current.canStep && clips.find((c) => c.id === target.id);
    if (clip) requestPlaybackSeek(STORY_PLAYBACK, clip.start);
    markCursor.current = { id: target.id, at: clip ? [now, clip.start] : [now] };
  };
  const setRangeAt = (end: 'in' | 'out') => {
    const media = player.current;
    if (media && view.current.canStep) setRange((r) => setRangeEnd(r, end, media.currentTime));
  };
  // Reads refs only, so the key handler bound once still sees the latest clips.
  const stepLine = (direction: -1 | 1) => {
    const media = player.current;
    if (!media || !view.current.canStep) return;
    const next = lineStep(view.current.starts, media.currentTime, direction);
    if (next !== null) requestPlaybackSeek(STORY_PLAYBACK, next);
  };
  useEffect(() => {
    view.current = { shown, toggleSkimming, canStep, starts, edit };
  });
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      // Another control (a tab list's Home/End) already used this key.
      if (event.defaultPrevented) return;
      const action = transportAction(event);
      if (action === 'skim' || action === 'fit') {
        if (!view.current.shown) return;
        event.preventDefault();
        if (action === 'skim') view.current.toggleSkimming();
        else setZoomIndex(0);
        return;
      }
      if (action === 'mark' || action === 'previousMark' || action === 'nextMark') {
        if (!view.current.edit.lines.length) return;
        event.preventDefault();
        if (action === 'mark') markLine();
        else stepMark(action === 'previousMark' ? -1 : 1);
        return;
      }
      if (action === 'blade' || action === 'setIn' || action === 'setOut') {
        if (!view.current.shown || !view.current.canStep) return;
        event.preventDefault();
        if (action === 'blade') blade();
        else setRangeAt(action === 'setIn' ? 'in' : 'out');
        return;
      }
      if (action === 'clearRange') {
        event.preventDefault();
        setRange({ in: null, out: null });
        return;
      }
      if (action === 'previousLine' || action === 'nextLine') {
        // Without a measured render the arrows keep scrolling the page.
        if (!view.current.shown || !view.current.canStep) return;
        event.preventDefault();
        stepLine(action === 'previousLine' ? -1 : 1);
        return;
      }
      const media = player.current;
      if (!action || !media) return;
      event.preventDefault();
      if (action === 'toggle') {
        if (media.paused) void media.play().catch(() => {});
        else void media.pause();
      } else if (action === 'pause') {
        void media.pause();
        media.playbackRate = 1;
      } else if (action === 'back') {
        media.currentTime = Math.max(0, media.currentTime - JUMP_BACK_SECONDS);
      } else if (action === 'forward') {
        if (media.paused) {
          media.playbackRate = 1;
          void media.play().catch(() => {});
        } else {
          const next = SHUTTLE_RATES.find((rate) => rate > media.playbackRate);
          media.playbackRate = next ?? SHUTTLE_RATES[SHUTTLE_RATES.length - 1];
        }
      } else if (action === 'start') {
        media.currentTime = 0;
      } else if (Number.isFinite(media.duration)) {
        media.currentTime = media.duration;
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // However playback starts (Space, L, the play button), from outside the range
  // it starts at the range's start: the in point, or 0 with only an out point.
  useEffect(() => {
    const media = player.current as (MediaPlayerInstance & EventTarget) | null;
    if (!media?.addEventListener) return;
    const onPlay = () => {
      const { in: from, out: to } = view.current.edit.range;
      const now = media.currentTime;
      if ((from !== null && now < from) || (to !== null && now >= to))
        media.currentTime = from ?? 0;
    };
    media.addEventListener('play', onPlay);
    return () => media.removeEventListener('play', onPlay);
  }, [src]);
  // Playback stops at the out point, as editing suites play a marked range.
  useEffect(() => {
    const media = player.current;
    if (range.out !== null && media && !media.paused && time >= range.out) void media.pause();
  }, [time, range.out]);
  const marked = useMemo(
    () => new Set(draft.lines.filter((line) => line.marked).map((line) => line.id)),
    [draft.lines],
  );

  const peaks = useRenderPeaks(timeline.measured ? draft.output : '', timeline.total);

  const [height, setHeight] = useState(readHeight);
  const resize = (next: number) => {
    const clamped = Math.round(Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, next)));
    setHeight(clamped);
    try {
      localStorage.setItem(HEIGHT_KEY, String(clamped));
    } catch {
      // Private mode or a full quota: the size still applies for this session.
    }
  };
  // The drag in progress: pointer capture keeps moves on the handle, and
  // release, cancel, lost capture or unmount all end it.
  const endDrag = useRef<(() => void) | null>(null);
  useEffect(() => () => endDrag.current?.(), []);
  const startResize = (event: PointerEvent<HTMLElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    endDrag.current?.();
    const handle = event.currentTarget;
    const pointer = event.pointerId;
    const origin = event.clientY;
    const from = height;
    const move = (e: globalThis.PointerEvent) => {
      if (e.pointerId === pointer) resize(from + (origin - e.clientY));
    };
    // Only this drag's pointer ends it: a second finger or pen lifting off the
    // handle must not stop the first one's resize.
    const stop = (e?: Event) => {
      if (e && 'pointerId' in e && (e as globalThis.PointerEvent).pointerId !== pointer) return;
      handle.removeEventListener('pointermove', move);
      for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'] as const)
        handle.removeEventListener(type, stop);
      if (handle.hasPointerCapture?.(pointer)) handle.releasePointerCapture(pointer);
      endDrag.current = null;
    };
    handle.setPointerCapture?.(pointer);
    handle.addEventListener('pointermove', move);
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'] as const)
      handle.addEventListener(type, stop);
    endDrag.current = () => stop();
  };

  // Seeking by position needs clips that match the audio: with estimates, a
  // point on the lanes is not that moment of the render.
  const canSeek = Boolean(src) && timeline.measured;
  const seek = (seconds: number) => {
    if (canSeek) requestPlaybackSeek(STORY_PLAYBACK, Math.max(0, Math.min(seconds, total)));
  };
  const skimAudio = useSkimAudio(canSeek ? src : null);
  const onSkim = (seconds: number | null) => {
    // While the render plays, the skimmer only shows where you point.
    if (seconds === null || !player.current?.paused) skimAudio.stop();
    else skimAudio.skim(seconds);
  };

  const zoomBy = (delta: number) =>
    setZoomIndex((index) => Math.max(0, Math.min(ZOOM_LEVELS.length - 1, index + delta)));
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLInputElement)
      return;
    if (event.key === '+' || event.key === '=') zoomBy(1);
    else if (event.key === '-') zoomBy(-1);
    else return;
    event.preventDefault();
  };

  if (!timeline.clips.length && !src) return null;
  return (
    <section
      data-slot="story-timeline"
      aria-label={t('stories.timeline')}
      onKeyDown={onKeyDown}
      className="overflow-hidden border-t border-border/70 bg-card"
    >
      <div className="flex h-9 items-center gap-1.5 border-b border-border/50 px-1.5">
        <IconAction
          label={t(open ? 'stories.hideTimeline' : 'stories.showTimeline')}
          icon={open ? ChevronDownIcon : ChevronUpIcon}
          onClick={() => setOpen((value) => !value)}
        />
        <AudioWaveformIcon className="size-3.5 text-primary" aria-hidden="true" />
        <span className="text-xs font-medium">{t('stories.timeline')}</span>
        <span
          data-slot="timeline-clock"
          className="ms-1 rounded bg-background/60 px-2 py-0.5 font-mono text-[13px] tabular-nums text-foreground"
        >
          {formatLineTime(src ? time : 0)} /{' '}
          {formatLineTime(
            src && !timeline.measured && renderSeconds > 0 ? renderSeconds : timeline.total,
          )}
        </span>
        {!timeline.measured && <InfoTip text={t('stories.timelineEstimate')} />}
        {src && <InfoTip text={t('stories.transportKeys')} />}
        <InfoTip text={t('stories.editKeys')} />
        {changed > 0 && (
          <span
            data-slot="timeline-changed"
            className="ms-1 flex items-center gap-1 text-[11px] text-amber-500"
          >
            <span aria-hidden="true" className="size-1.5 rounded-full bg-amber-500" />
            {t('stories.changedSinceRender', { count: changed })}
          </span>
        )}
        <span className="flex-1" />
        {src && (
          <>
            <IconAction
              label={t('stories.setIn')}
              icon={BetweenVerticalStartIcon}
              variant={range.in !== null ? 'secondary' : 'ghost'}
              disabled={!canStep}
              onClick={() => setRangeAt('in')}
            />
            <IconAction
              label={t('stories.setOut')}
              icon={BetweenVerticalEndIcon}
              variant={range.out !== null ? 'secondary' : 'ghost'}
              disabled={!canStep}
              onClick={() => setRangeAt('out')}
            />
            {(range.in !== null || range.out !== null) && (
              <IconAction
                label={t('stories.clearRange')}
                icon={XIcon}
                onClick={() => setRange({ in: null, out: null })}
              />
            )}
            <IconAction
              label={t('stories.blade')}
              icon={ScissorsIcon}
              disabled={!canStep || !onChangeLines}
              onClick={blade}
            />
            <IconAction
              label={t('stories.previousLine')}
              icon={SkipBackIcon}
              disabled={!canStep}
              onClick={() => stepLine(-1)}
            />
            <IconAction
              label={t('stories.nextLine')}
              icon={SkipForwardIcon}
              disabled={!canStep}
              onClick={() => stepLine(1)}
            />
          </>
        )}
        {open && (
          <>
            <IconAction
              label={t(skimming ? 'stories.skimOff' : 'stories.skimOn')}
              icon={ScanLineIcon}
              variant={skimming ? 'secondary' : 'ghost'}
              onClick={toggleSkimming}
            />
            <IconAction
              label={t('stories.fitTimeline')}
              icon={FoldHorizontalIcon}
              disabled={zoomIndex === 0}
              onClick={() => setZoomIndex(0)}
            />
            <IconAction
              label={t('trimmer.zoom_out')}
              icon={ZoomOutIcon}
              disabled={zoomIndex === 0}
              onClick={() => zoomBy(-1)}
            />
            <IconAction
              label={t('trimmer.zoom_in')}
              icon={ZoomInIcon}
              disabled={zoomIndex === ZOOM_LEVELS.length - 1}
              onClick={() => zoomBy(1)}
            />
          </>
        )}
        {actions}
      </div>
      {src && (
        <div className="border-b border-border/40 px-2 py-1">
          {status}
          <WaveformPlayer
            showWaveform={false}
            src={src}
            source={STORY_PLAYBACK}
            playerRef={player}
          />
        </div>
      )}
      {shown && (
        <>
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label={t('stories.resizeTimeline')}
            aria-valuemin={MIN_HEIGHT}
            aria-valuemax={MAX_HEIGHT}
            aria-valuenow={height}
            tabIndex={0}
            data-slot="timeline-resize"
            className="h-1.5 cursor-row-resize border-b border-border/40 bg-muted/30 outline-none hover:bg-primary/30 focus-visible:bg-primary/40"
            onPointerDown={startResize}
            onKeyDown={(event) => {
              if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
              event.preventDefault();
              resize(height + (event.key === 'ArrowUp' ? 24 : -24));
            }}
          />
          <TimelineTracks
            tracks={tracks}
            clips={timeline.clips}
            total={total}
            zoom={zoom}
            height={height}
            time={canSeek ? time : null}
            canSeek={canSeek}
            rowOf={rowOf}
            textOf={textOf}
            peaks={peaks}
            skimming={skimming}
            marked={marked}
            range={range}
            onSkim={onSkim}
            onMove={onMoveLine}
            onSeek={seek}
            onClip={(clip) => {
              // Estimated positions don't match the audio, so only select the line.
              if (timeline.measured) seek(clip.start);
              focusStoryLine(clip.id);
            }}
          />
        </>
      )}
    </section>
  );
}
