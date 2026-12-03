import { useMemo, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react';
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
import { cn } from '@/lib/utils';
import { castColor, isNarrator } from './cast-color';
import { IconAction, InfoTip } from './story-chips';
import {
  formatLineTime,
  STORY_PLAYBACK,
  storyTimeline,
  type StoryTimeline as Timeline,
} from './story-timeline-model';
import type { Draft } from './longform-session';

const ZOOM_LEVELS = [1, 1.5, 2, 3, 4, 6, 8, 12, 16] as const;
const RULER_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** The script laid out in time, shared by the gutter timecodes and the timeline dock. */
export function useStoryTimeline(draft: Draft): Timeline {
  const renderSeconds = usePlaybackValue(STORY_PLAYBACK, (clock) => clock.duration);
  return useMemo(
    () =>
      storyTimeline(
        draft.lines,
        draft.globalSpeed,
        draft.output ? { chapters: draft.outputChapters, duration: renderSeconds } : undefined,
      ),
    [draft.lines, draft.globalSpeed, draft.output, draft.outputChapters, renderSeconds],
  );
}

/** A tick spacing that keeps roughly a dozen labels across the visible width. */
export function rulerStep(visibleSeconds: number) {
  return RULER_STEPS.find((step) => visibleSeconds / step <= 12) ?? 3600;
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

  const rowOf = (character?: string) => trackOf(draft.cast, character);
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

  const step = rulerStep(total / zoom);
  const ticks = Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step);
  const percent = (seconds: number) => `${(seconds / total) * 100}%`;

  const seek = (seconds: number) => {
    if (src) requestPlaybackSeek(STORY_PLAYBACK, Math.max(0, Math.min(seconds, total)));
  };
  const seekFromPointer = (event: MouseEvent<HTMLElement>) => {
    const box = event.currentTarget.getBoundingClientRect();
    if (box.width > 0) seek(((event.clientX - box.left) / box.width) * total);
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
        <div className="flex max-h-44 overflow-y-auto">
          <div className="w-28 shrink-0 border-e border-border/40 bg-card">
            <div className="h-5 border-b border-border/40" />
            {tracks.map((track) => (
              <div
                key={track.id}
                className="flex h-6 items-center gap-1.5 truncate px-2 text-[11px] text-muted-foreground"
              >
                <span
                  aria-hidden="true"
                  className="size-2 shrink-0 rounded-full bg-muted-foreground/40"
                  style={track.color ? { backgroundColor: track.color } : undefined}
                />
                <span className="truncate">{track.name}</span>
              </div>
            ))}
          </div>
          <div className="studio-scrollbar min-w-0 flex-1 overflow-x-auto">
            <div className="relative" style={{ width: `${zoom * 100}%` }}>
              <div
                data-slot="timeline-ruler"
                className={cn('relative h-5 border-b border-border/40', src && 'cursor-pointer')}
                onClick={seekFromPointer}
              >
                {ticks.map((tick) => (
                  <span
                    key={tick}
                    className="absolute inset-y-0 border-s border-border/50 ps-1 font-mono text-[10px] leading-5 tabular-nums text-muted-foreground/70"
                    style={{ left: percent(tick) }}
                  >
                    {formatLineTime(tick)}
                  </span>
                ))}
              </div>
              {tracks.map((track) => (
                <div
                  key={track.id}
                  data-slot="timeline-track"
                  className="relative h-6 border-b border-border/20"
                  onClick={src ? seekFromPointer : undefined}
                >
                  {timeline.clips
                    .filter((clip) => rowOf(clip.character) === track.id)
                    .map((clip) => {
                      const text = lineText.get(clip.id) ?? '';
                      return (
                        <button
                          key={clip.id}
                          type="button"
                          tabIndex={-1}
                          data-slot="timeline-clip"
                          aria-label={text.slice(0, 80)}
                          title={text.slice(0, 160)}
                          className="absolute inset-y-0.5 min-w-1 truncate rounded-sm border border-black/20 bg-muted-foreground/35 px-1 text-start text-[10px] leading-5 text-foreground/90 outline-none hover:brightness-125 focus-visible:ring-1 focus-visible:ring-ring"
                          style={{
                            left: percent(clip.start),
                            width: percent(clip.end - clip.start),
                            ...(track.color
                              ? {
                                  backgroundColor: `color-mix(in srgb, ${track.color} 45%, transparent)`,
                                }
                              : {}),
                          }}
                          onClick={(event) => {
                            event.stopPropagation();
                            seek(clip.start);
                            focusStoryLine(clip.id);
                          }}
                        >
                          {text}
                        </button>
                      );
                    })}
                </div>
              ))}
              {src && (
                <span
                  aria-hidden="true"
                  data-slot="timeline-playhead"
                  className="pointer-events-none absolute inset-y-0 w-px bg-primary shadow-[0_0_0_1px_color-mix(in_srgb,var(--primary)_30%,transparent)]"
                  style={{ left: percent(Math.min(time, total)) }}
                />
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
