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
import type { MediaPlayerInstance } from '@/components/media-player';
import { requestPlaybackSeek, usePlaybackValue } from '@/lib/audio/playback-clock';
import { castColor } from './cast-color';
import { IconAction, InfoTip } from './story-chips';
import { TimelineTracks } from './story-timeline-tracks';
import { useSkimAudio, useSkimming } from './story-skim';
import {
  formatLineTime,
  type DropSlot,
  STORY_PLAYBACK,
  linesChangedSinceRender,
  timingContext,
} from './story-timeline-model';
import type { Draft, Line } from './longform-session';
import {
  focusStoryLine,
  HEIGHT_KEY,
  MAX_HEIGHT,
  MIN_HEIGHT,
  readHeight,
  readTimelineOpen,
  saveTimelineOpen,
  trackOf,
  useRenderPeaks,
  useStoryTimeline,
  ZOOM_LEVELS,
} from './story-timeline-data';
import { JUMP_BACK_SECONDS, lineStep, SHUTTLE_RATES, transportAction } from './story-timeline-keys';
import { useTimelineEdits } from './use-timeline-edits';

/**
 * The editor's bottom dock, laid out like an editing suite: the render's play
 * bar, then one track per speaker with each line as a clip. Clips sit where the
 * line plays in the last render (or at estimated positions before one exists);
 * the playhead follows playback, and clicking a clip selects its line and
 * moves the playhead there.
 */
export function StoryTimeline({
  playerRef,
  draft,
  src,
  actions,
  status,
  onMoveLine,
  onChangeLines,
}: {
  playerRef?: React.RefObject<MediaPlayerInstance | null>;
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
  // The dock stays as it was left (open or collapsed) across visits.
  const [open, setOpen] = useState(readTimelineOpen);
  useEffect(() => saveTimelineOpen(open), [open]);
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
  const fallbackPlayer = useRef<MediaPlayerInstance | null>(null);
  const player = playerRef ?? fallbackPlayer;
  const [skimming, toggleSkimming] = useSkimming();
  const shown = open && timeline.clips.length > 0;
  // Line steps need a render whose clips match its audio.
  const canStep = Boolean(src) && timeline.measured && timeline.clips.length > 0;
  const starts = useMemo(() => timeline.clips.map((clip) => clip.start), [timeline.clips]);
  const edits = useTimelineEdits({
    lines: draft.lines,
    clips: timeline.clips,
    src,
    time,
    canStep,
    player,
    onChangeLines,
  });
  const { range, marked } = edits;
  const view = useRef({ shown, toggleSkimming, canStep, starts, lines: draft.lines.length });
  // Reads refs only, so the key handler bound once still sees the latest clips.
  const stepLine = (direction: -1 | 1) => {
    const media = player.current;
    if (!media || !view.current.canStep) return;
    const next = lineStep(view.current.starts, media.currentTime, direction);
    if (next !== null) requestPlaybackSeek(STORY_PLAYBACK, next);
  };
  useEffect(() => {
    view.current = { shown, toggleSkimming, canStep, starts, lines: draft.lines.length };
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
        if (!view.current.lines) return;
        event.preventDefault();
        if (action === 'mark') edits.markLine();
        else edits.stepMark(action === 'previousMark' ? -1 : 1);
        return;
      }
      if (action === 'blade' || action === 'setIn' || action === 'setOut') {
        if (!view.current.shown || !view.current.canStep) return;
        event.preventDefault();
        if (action === 'blade') edits.blade();
        else edits.setRangeAt(action === 'setIn' ? 'in' : 'out');
        return;
      }
      if (action === 'clearRange') {
        event.preventDefault();
        edits.clearRange();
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
              onClick={() => edits.setRangeAt('in')}
            />
            <IconAction
              label={t('stories.setOut')}
              icon={BetweenVerticalEndIcon}
              variant={range.out !== null ? 'secondary' : 'ghost'}
              disabled={!canStep}
              onClick={() => edits.setRangeAt('out')}
            />
            {(range.in !== null || range.out !== null) && (
              <IconAction label={t('stories.clearRange')} icon={XIcon} onClick={edits.clearRange} />
            )}
            <IconAction
              label={t('stories.blade')}
              icon={ScissorsIcon}
              disabled={!canStep || !onChangeLines}
              onClick={edits.blade}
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
