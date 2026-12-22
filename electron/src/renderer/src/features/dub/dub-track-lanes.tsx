import { HeadphonesIcon, Volume2Icon, VolumeXIcon } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { usePlaybackClock } from '@/lib/audio/playback-clock';
import { cn } from '@/lib/utils';
import {
  defaultMix,
  LANE_GUTTER,
  LANES,
  laneAudible,
  lanesReplacePreview,
  renderedClips,
  retimed,
  toggleLane,
  type LaneClip,
  type LaneId,
  type LaneMix,
  type LaneStatus,
} from './dub-lanes';
import { useTimelineWaveform } from './timeline-paint';
import { useDubLanePlayback } from './use-dub-lane-playback';

const NO_ONSETS: number[] = [];
const NO_PEAKS: number[] = [];
const noop = () => {};

export type TrackLanesProps = {
  /** Audio per lane; a lane without a URL has nothing to play yet. */
  sources: Partial<Record<LaneId, string>>;
  master: RefObject<HTMLMediaElement | null>;
  /** Changes whenever the preview player is replaced. */
  masterRevision: string;
  /** Whether the preview shows the dubbed language of the dubbed lane. */
  previewIsDub: boolean;
  /** Whether the dubbed preview mixes the background in, and how loud (1 = as recorded). */
  previewHasBackground: boolean;
  backgroundLevel: number;
  sourceDuration: number;
  /** Loudness of the separated voice, when the app already has it. */
  peaks?: number[];
  clips: LaneClip[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onPlayClip: (id: string) => void;
  playbackSource: string;
};

type LaneLoad = { url: string; failed: boolean; duration: number };

/** Original voice, dubbed voice and background, under the timeline's cue track. */
export function DubTrackLanes({
  sources,
  master,
  masterRevision,
  previewIsDub,
  previewHasBackground,
  backgroundLevel,
  sourceDuration,
  peaks = NO_PEAKS,
  clips,
  selectedId,
  onSelect,
  onPlayClip,
  playbackSource,
  duration,
  width,
  viewport,
}: TrackLanesProps & {
  duration: number;
  width: string;
  viewport: RefObject<HTMLDivElement | null>;
}) {
  const { t } = useTranslation();
  // Until the user changes it, the mix follows what the preview contains.
  const [chosen, setChosen] = useState<LaneMix>();
  const contained = defaultMix(previewIsDub, previewHasBackground);
  const mix = chosen ?? contained;
  const [loads, setLoads] = useState<Partial<Record<LaneId, LaneLoad>>>({});
  const players = useRef<Partial<Record<LaneId, HTMLAudioElement | null>>>({});
  const loadOf = (lane: LaneId) => (loads[lane]?.url === sources[lane] ? loads[lane] : undefined);

  const dubLength = loadOf('dubbed')?.duration ?? 0;
  const shifted = retimed(dubLength, sourceDuration);
  const status = Object.fromEntries(
    LANES.map((lane): [LaneId, LaneStatus] => {
      const load = loadOf(lane);
      if (!sources[lane] || load?.failed) return [lane, 'missing'];
      if (shifted && previewIsDub !== (lane === 'dubbed')) return [lane, 'timing'];
      return [lane, load ? 'ready' : 'loading'];
    }),
  ) as Record<LaneId, LaneStatus>;
  const flags = (test: (lane: LaneId) => boolean) =>
    Object.fromEntries(LANES.map((lane) => [lane, test(lane)])) as Record<LaneId, boolean>;
  const decision = lanesReplacePreview(mix, status);
  const { sync, failed } = useDubLanePlayback({
    master,
    players,
    replace: decision === 'replace',
    ready: flags((lane) => status[lane] === 'ready'),
    audible: flags((lane) => laneAudible(mix, lane, status)),
    extra: flags((lane) => decision !== 'loading' && contained.muted.includes(lane)),
    backgroundGain: previewIsDub ? backgroundLevel : 1,
    revision: masterRevision,
  });
  // The preview stays the sound; its own lanes cannot be changed until the rest can play.
  const previewPlays =
    failed || (decision === 'keep' && LANES.some((lane) => status[lane] === 'ready'));

  const names: Record<LaneId, string> = {
    original: t('dubTracks.original'),
    dubbed: t('dubTracks.dubbed'),
    background: t('dubTracks.background'),
  };
  const reasons: Record<LaneId, string> = {
    original: t('dubTracks.no_voice'),
    dubbed: t('dubTracks.no_dub'),
    background: t('dubTracks.no_background'),
  };

  return (
    <div data-slot="dub-track-lanes" style={{ width }} className="mt-0.5">
      {/* The playhead ends with the lanes; the note below them is not on the time axis. */}
      <div className="relative">
        {LANES.map((lane) => (
          // Time runs left to right, so the name column stays on the left in every language.
          <div
            key={lane}
            dir="ltr"
            data-lane={lane}
            data-status={status[lane]}
            className="mt-0.5 flex h-6 items-center"
          >
            <div
              className="sticky left-0 z-[3] flex h-full shrink-0 items-center gap-0.5 bg-card pe-1 text-[10px] text-muted-foreground"
              style={{ width: LANE_GUTTER }}
            >
              <span dir="auto" title={names[lane]} className="min-w-0 flex-1 truncate font-medium">
                {names[lane]}
              </span>
              {(
                [
                  ['muted', t('player.mute'), mix.muted.includes(lane) ? VolumeXIcon : Volume2Icon],
                  ['solo', t('dubTracks.solo'), HeadphonesIcon],
                ] as const
              ).map(([kind, label, Icon]) => (
                <Button
                  key={kind}
                  size="icon-xs"
                  variant={mix[kind].includes(lane) ? 'secondary' : 'ghost'}
                  aria-pressed={mix[kind].includes(lane)}
                  aria-label={`${label} · ${names[lane]}`}
                  title={label}
                  disabled={
                    status[lane] !== 'ready' || (previewPlays && !contained.muted.includes(lane))
                  }
                  onClick={() => setChosen(toggleLane(mix, kind, lane))}
                >
                  <Icon />
                </Button>
              ))}
            </div>
            <div
              className={cn(
                'relative h-full min-w-0 flex-1 rounded-md border border-border/50 bg-muted/20',
                status[lane] === 'ready' && 'overflow-hidden',
                status[lane] === 'ready' && !laneAudible(mix, lane, status) && 'opacity-40',
                status[lane] !== 'ready' && 'border-dashed',
              )}
            >
              {(status[lane] === 'missing' || status[lane] === 'timing') && (
                <span
                  role="status"
                  dir="auto"
                  className="absolute inset-0 truncate px-2 text-[10px] leading-[22px] text-muted-foreground"
                >
                  {status[lane] === 'timing' ? t('dubTracks.other_timing') : reasons[lane]}
                </span>
              )}
              {status[lane] === 'ready' && lane === 'original' && (
                <LaneWave peaks={peaks} duration={duration} sourceDuration={sourceDuration} />
              )}
              {status[lane] === 'ready' && lane === 'background' && (
                <span
                  aria-hidden="true"
                  className="absolute inset-y-1.5 left-0 rounded-sm bg-muted-foreground/25"
                  style={{ width: `${Math.min(1, sourceDuration / duration || 1) * 100}%` }}
                />
              )}
              {status[lane] === 'ready' && lane === 'dubbed' && (
                <ClipLane
                  label={names.dubbed}
                  clips={clips}
                  duration={duration}
                  viewport={viewport}
                  selectedId={selectedId}
                  onSelect={onSelect}
                  onPlayClip={onPlayClip}
                />
              )}
            </div>
            {sources[lane] && (
              <audio
                key={sources[lane]}
                data-lane-audio={lane}
                src={sources[lane]}
                preload="metadata"
                ref={(element) => {
                  players.current[lane] = element;
                }}
                onLoadedMetadata={(event) => {
                  const length = event.currentTarget.duration;
                  setLoads((value) => ({
                    ...value,
                    [lane]: {
                      url: sources[lane]!,
                      failed: false,
                      duration: Number.isFinite(length) ? length : 0,
                    },
                  }));
                }}
                onCanPlay={() => sync.current()}
                onError={() =>
                  setLoads((value) => ({
                    ...value,
                    [lane]: { url: sources[lane]!, failed: true, duration: 0 },
                  }))
                }
              />
            )}
          </div>
        ))}
        <div
          className="pointer-events-none absolute inset-y-0 right-0 z-[2]"
          style={{ left: LANE_GUTTER }}
        >
          <Playhead source={playbackSource} duration={duration} />
        </div>
      </div>
      <p className="sticky left-0 mt-0.5 w-fit text-[10px] text-muted-foreground">
        {previewPlays && <span role="status">{t('dubTracks.preview_plays')} </span>}
        {t('dubTracks.listen_only')}
      </p>
    </div>
  );
}

/** Its own component so the clock does not re-render the lanes. */
function Playhead({ source, duration }: { source: string; duration: number }) {
  const playback = usePlaybackClock(source);
  if (!(playback.duration > 0)) return null;
  return (
    <span
      aria-hidden="true"
      className="absolute inset-y-0 w-px bg-primary"
      style={{ left: `${(Math.min(playback.time, duration) / duration) * 100}%` }}
    />
  );
}

/** Painted from the peaks the timeline already has; no audio is decoded here. */
function LaneWave({
  peaks,
  duration,
  sourceDuration,
}: {
  peaks: number[];
  duration: number;
  sourceDuration: number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useTimelineWaveform({
    host,
    onsets: NO_ONSETS,
    peaks,
    duration,
    editDuration: sourceDuration || duration,
    onWidth: noop,
  });
  return (
    <div ref={host} className="absolute inset-0">
      <canvas
        ref={canvas}
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 size-full text-muted-foreground"
      />
    </div>
  );
}

/** One clip per dubbed line. All are painted; only usable ones become elements. */
function ClipLane({
  label,
  clips,
  duration,
  viewport,
  selectedId,
  onSelect,
  onPlayClip,
}: {
  label: string;
  clips: LaneClip[];
  duration: number;
  viewport: RefObject<HTMLDivElement | null>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onPlayClip: (id: string) => void;
}) {
  const { t } = useTranslation();
  const host = useRef<HTMLDivElement>(null);
  const elements = useRef(new Map<string, HTMLButtonElement>());
  const [focusId, setFocusId] = useState<string | null>(null);
  const [view, setView] = useState({ from: 0, to: duration, secondsPerPixel: duration / 1000 });

  useEffect(() => {
    const scroller = viewport.current;
    const measure = () => {
      const lane = host.current?.getBoundingClientRect();
      const shown = scroller?.getBoundingClientRect();
      if (!lane?.width || !shown) {
        setView({ from: 0, to: duration, secondsPerPixel: duration / 1000 });
        return;
      }
      const perPixel = duration / lane.width;
      const from = (shown.left - lane.left) * perPixel;
      // Half a screen either side, so scrolling never shows an empty edge.
      const span = shown.width * perPixel;
      setView({ from: from - span / 2, to: from + span * 1.5, secondsPerPixel: perPixel });
    };
    measure();
    scroller?.addEventListener('scroll', measure, { passive: true });
    const observer = new ResizeObserver(measure);
    if (host.current) observer.observe(host.current);
    return () => {
      scroller?.removeEventListener('scroll', measure);
      observer.disconnect();
    };
  }, [duration, viewport]);

  const path = useMemo(
    () => clips.map((c) => `M${c.start} 0.15H${c.end}V0.85H${c.start}Z`).join(''),
    [clips],
  );
  const current =
    clips.find((clip) => clip.id === focusId)?.id ??
    clips.find((clip) => clip.id === selectedId)?.id ??
    clips[0]?.id;

  const choose = (clip: LaneClip) => {
    setFocusId(clip.id);
    onSelect(clip.id);
    requestAnimationFrame(() => {
      const element = elements.current.get(clip.id);
      element?.focus({ preventScroll: true });
      element?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    });
  };

  return (
    <div
      ref={host}
      role="listbox"
      aria-label={label}
      aria-orientation="horizontal"
      className="absolute inset-0"
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const box = event.currentTarget.getBoundingClientRect();
        if (!(box.width > 0)) return;
        const time = ((event.clientX - box.left) / box.width) * duration;
        const hit = clips.find((clip) => time >= clip.start && time <= clip.end);
        if (hit) choose(hit);
      }}
    >
      <svg
        aria-hidden="true"
        viewBox={`0 0 ${duration} 1`}
        preserveAspectRatio="none"
        className="pointer-events-none absolute inset-0 size-full text-primary/30"
      >
        <path d={path} fill="currentColor" />
      </svg>
      {renderedClips(clips, view, [current, selectedId]).map((clip) => (
        <button
          key={clip.id}
          type="button"
          role="option"
          data-lane-clip={clip.id}
          ref={(element) => {
            if (element) elements.current.set(clip.id, element);
            else elements.current.delete(clip.id);
          }}
          tabIndex={clip.id === current ? 0 : -1}
          aria-selected={clip.id === selectedId}
          aria-posinset={clips.indexOf(clip) + 1}
          aria-setsize={clips.length}
          aria-label={`${t('clone.text_label')} ${clip.index + 1}`}
          className={cn(
            'absolute inset-y-0.5 min-w-0 overflow-hidden rounded-sm border border-primary/40 bg-primary/20 text-[10px] outline-none focus-visible:ring-2 focus-visible:ring-ring',
            clip.id === selectedId && 'border-primary bg-primary/40',
          )}
          style={{
            left: `${(clip.start / duration) * 100}%`,
            width: `${((clip.end - clip.start) / duration) * 100}%`,
          }}
          onClick={() => choose(clip)}
          onDoubleClick={() => onPlayClip(clip.id)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              onSelect(clip.id);
              onPlayClip(clip.id);
              return;
            }
            const at = clips.indexOf(clip);
            const next =
              event.key === 'ArrowLeft'
                ? clips[at - 1]
                : event.key === 'ArrowRight'
                  ? clips[at + 1]
                  : event.key === 'Home'
                    ? clips[0]
                    : event.key === 'End'
                      ? clips.at(-1)
                      : undefined;
            if (!next) return;
            event.preventDefault();
            event.stopPropagation();
            choose(next);
          }}
        >
          {clip.end - clip.start >= 18 * view.secondsPerPixel && clip.index + 1}
        </button>
      ))}
    </div>
  );
}
