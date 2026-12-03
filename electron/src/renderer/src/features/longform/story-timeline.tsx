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
  ZoomInIcon,
  ZoomOutIcon,
} from 'lucide-react';
import { WaveformPlayer } from '@/components/waveform-player';
import { requestPlaybackSeek, usePlaybackValue } from '@/lib/audio/playback-clock';
import { castColor, isNarrator } from './cast-color';
import { IconAction, InfoTip } from './story-chips';
import { TimelineTracks } from './story-timeline-tracks';
import {
  formatLineTime,
  STORY_PLAYBACK,
  storyTimeline,
  type StoryTimeline as Timeline,
} from './story-timeline-model';
import type { Draft } from './longform-session';

const ZOOM_LEVELS = [1, 1.5, 2, 3, 4, 6, 8, 12, 16, 24, 32] as const;
const HEIGHT_KEY = 'voicestudio.stories.timelineHeight';
const MIN_HEIGHT = 72;
const MAX_HEIGHT = 480;
const DEFAULT_HEIGHT = 176;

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
  return useMemo(
    () =>
      storyTimeline(
        draft.lines,
        draft.globalSpeed,
        draft.output
          ? {
              chapters: draft.outputChapters,
              duration: renderSeconds,
              failed: draft.outputFailedChapters,
              script: draft.outputScript,
            }
          : undefined,
      ),
    [
      draft.lines,
      draft.globalSpeed,
      draft.output,
      draft.outputChapters,
      draft.outputFailedChapters,
      draft.outputScript,
      renderSeconds,
    ],
  );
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

/** Move the caret to a script line and bring it into view. */
export function focusStoryLine(id: string) {
  const block = document.querySelector<HTMLElement>(`[data-line-id="${CSS.escape(id)}"]`);
  block?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  block?.querySelector('textarea')?.focus({ preventScroll: true });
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
}: {
  draft: Draft;
  /** The last render's audio URL, when there is one. */
  src: string | null;
  /** Render actions (download, cue sheet) shown in the header. */
  actions?: ReactNode;
  /** What the play bar is playing (the last completed render, partial-render notes). */
  status?: ReactNode;
}) {
  const { t } = useTranslation();
  const timeline = useStoryTimeline(draft);
  const time = usePlaybackValue(STORY_PLAYBACK, (clock) => clock.time);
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
    const stop = () => {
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
    endDrag.current = stop;
  };

  const seek = (seconds: number) => {
    if (src) requestPlaybackSeek(STORY_PLAYBACK, Math.max(0, Math.min(seconds, total)));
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
      className="overflow-hidden rounded-xl border border-border/70 bg-card/95 shadow-lg backdrop-blur-lg"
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
          className="ms-1 font-mono text-[11px] tabular-nums text-muted-foreground"
        >
          {formatLineTime(src ? time : 0)} / {formatLineTime(timeline.total)}
        </span>
        {!timeline.measured && <InfoTip text={t('stories.timelineEstimate')} />}
        <span className="flex-1" />
        {open && (
          <>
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
          <WaveformPlayer showWaveform={false} src={src} source={STORY_PLAYBACK} />
        </div>
      )}
      {open && timeline.clips.length > 0 && (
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
            time={src ? time : null}
            canSeek={Boolean(src)}
            rowOf={rowOf}
            textOf={textOf}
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
