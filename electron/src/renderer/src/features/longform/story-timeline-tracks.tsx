import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
} from 'react';
import { FlagIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { PlayRange } from './story-edit-tools';
import {
  clipOutline,
  dropSlot,
  formatLineTime,
  magneticLayout,
  type DropSlot,
  type RenderPeaks,
  type TimelineClip,
} from './story-timeline-model';

/** Width of the speaker-name column, in pixels. */
export const TRACK_LABEL_WIDTH = 112;
/** Lane width before the scroller is measured (and in environments without layout). */
const FALLBACK_LANES_WIDTH = 800;
/** A clip narrower than this shows only its colour: a cut-off "L…" says nothing. */
export const MIN_LABELLED_CLIP = 44;
/** Pointer travel before a press on a clip becomes a drag rather than a click. */
export const DRAG_THRESHOLD_PX = 4;
const RULER_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** A tick spacing that keeps a label every ~90 px. */
export function rulerStep(seconds: number, pixels: number) {
  const target = (seconds / Math.max(pixels, 1)) * 90;
  return RULER_STEPS.find((step) => step >= target) ?? 3600;
}

export interface TrackRow {
  id: string;
  name: string;
  color?: string;
}

type Drag = { id: string; slot: DropSlot | null };

/**
 * The scrolling body of the timeline: a ruler pinned to the top, speaker names
 * pinned to the left, and lanes that scroll both ways under them. Everything is
 * laid out in pixels from the measured width, so zooming widens the lanes and
 * clips too narrow to read drop their label instead of showing "L…".
 */
export function TimelineTracks({
  tracks,
  clips,
  total,
  zoom,
  height,
  time,
  canSeek,
  rowOf,
  textOf,
  onSeek,
  onClip,
  peaks,
  skimming = false,
  marked,
  range,
  onSkim,
  onMove,
}: {
  /** Lines flagged for review: their clips carry a flag. */
  marked?: ReadonlySet<string>;
  /** The in/out range, shaded across the ruler and lanes. */
  range?: PlayRange;
  /** Show the skimmer under the pointer and report its time. */
  skimming?: boolean;
  /** The skim position in seconds, or null when the pointer leaves the lanes. */
  onSkim?: (seconds: number | null) => void;
  /** Move a line by dragging its clip (or Alt+arrows); absent while editing is locked. */
  onMove?: (id: string, slot: DropSlot) => void;
  /** The render's loudness outline, drawn inside clips when they match the audio. */
  peaks?: RenderPeaks | null;
  tracks: TrackRow[];
  clips: TimelineClip[];
  total: number;
  zoom: number;
  height: number;
  /** Playhead position in seconds, or null to hide it. */
  time: number | null;
  canSeek: boolean;
  rowOf: (character?: string) => string;
  textOf: (id: string) => string;
  onSeek: (seconds: number) => void;
  onClip: (clip: TimelineClip) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState(TRACK_LABEL_WIDTH + FALLBACK_LANES_WIDTH);
  useLayoutEffect(() => {
    const node = scroller.current;
    if (!node) return;
    const measure = () => node.clientWidth > 0 && setViewport(node.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const lanes = Math.max(viewport - TRACK_LABEL_WIDTH, 120) * zoom;
  const step = rulerStep(total, lanes);
  const ticks = Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step);
  // A magnetic drag: the dragged clip takes its drop slot and the rest close up.
  const [drag, setDrag] = useState<Drag | null>(null);
  const dragId = drag?.id ?? null;
  const slotKey = drag?.slot ? JSON.stringify(drag.slot) : '';
  const shown = useMemo(
    () => (dragId && slotKey ? magneticLayout(clips, dragId, JSON.parse(slotKey)) : clips),
    [clips, dragId, slotKey],
  );
  const byTrack = useMemo(() => {
    const rows = new Map<string, TimelineClip[]>();
    for (const clip of shown) {
      const row = rowOf(clip.character);
      const list = rows.get(row);
      if (list) list.push(clip);
      else rows.set(row, [clip]);
    }
    return rows;
  }, [shown, rowOf]);

  // Keep the playhead in view while playing, like an editor's page-follow.
  useLayoutEffect(() => {
    const node = scroller.current;
    if (!node || time === null || zoom === 1) return;
    const x = (Math.min(time, total) / total) * lanes;
    const left = node.scrollLeft;
    const visible = node.clientWidth - TRACK_LABEL_WIDTH;
    if (x < left || x > left + visible - 24) node.scrollLeft = Math.max(0, x - visible / 4);
  }, [time, zoom, lanes, total]);

  // The lanes below don't depend on the playhead, so they are built once per
  // layout change instead of on every playback update; handlers read the
  // latest callbacks through a ref.
  const latest = useRef({ canSeek, onSeek, onClip, onMove, lanes, total, clips, onSkim });
  useLayoutEffect(() => {
    latest.current = { canSeek, onSeek, onClip, onMove, lanes, total, clips, onSkim };
  });
  // The press or drag in progress; a finished drag swallows the click it ends with.
  const pressing = useRef<(() => void) | null>(null);
  const justDragged = useRef(false);
  useEffect(() => () => pressing.current?.(), []);
  // One clip is in the Tab order at a time; arrows move along the story.
  const [active, setActive] = useState<string | null>(null);
  const tabStop = clips.some((clip) => clip.id === active) ? active : (clips[0]?.id ?? null);
  const order = useMemo(() => clips.map((clip) => clip.id), [clips]);
  const lanesBody = useMemo(() => {
    const px = (seconds: number) => (seconds / total) * lanes;
    const seekFromPointer = (event: MouseEvent<HTMLElement>) => {
      const now = latest.current;
      if (!now.canSeek) return;
      const box = event.currentTarget.getBoundingClientRect();
      now.onSeek(((event.clientX - box.left) / now.lanes) * now.total);
    };
    const moveFocus = (event: KeyboardEvent<HTMLButtonElement>, id: string) => {
      const index = order.indexOf(id);
      // Shift+↑/↓ jump between review marks (the window's handler).
      if (event.shiftKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) return;
      // Alt+arrows move the line itself one place along the story.
      const move = latest.current.onMove;
      if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
        event.preventDefault();
        if (!move) return;
        if (event.key === 'ArrowLeft' && index > 0) move(id, { before: order[index - 1] });
        if (event.key === 'ArrowRight' && index < order.length - 1)
          move(id, { after: order[index + 1] });
        return;
      }
      const next =
        event.key === 'ArrowRight' || event.key === 'ArrowDown'
          ? order[index + 1]
          : event.key === 'ArrowLeft' || event.key === 'ArrowUp'
            ? order[index - 1]
            : event.key === 'Home'
              ? order[0]
              : event.key === 'End'
                ? order[order.length - 1]
                : undefined;
      if (!['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp', 'Home', 'End'].includes(event.key))
        return;
      event.preventDefault();
      if (!next) return;
      setActive(next);
      scroller.current?.querySelector<HTMLElement>(`[data-clip-id="${CSS.escape(next)}"]`)?.focus();
    };
    const press = (event: PointerEvent<HTMLButtonElement>, clip: TimelineClip) => {
      if (event.button !== 0 || !latest.current.onMove) return;
      pressing.current?.();
      const pointer = event.pointerId;
      const x = event.clientX;
      let dragging = false;
      const secondsAt = (clientX: number) =>
        clip.start + ((clientX - x) / latest.current.lanes) * latest.current.total;
      const move = (e: globalThis.PointerEvent) => {
        if (e.pointerId !== pointer) return;
        if (!dragging && Math.abs(e.clientX - x) < DRAG_THRESHOLD_PX) return;
        dragging = true;
        const slot = dropSlot(latest.current.clips, clip.id, secondsAt(e.clientX));
        setDrag({ id: clip.id, slot });
      };
      const finish = (e?: globalThis.PointerEvent) => {
        if (e && e.pointerId !== pointer) return;
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', finish);
        window.removeEventListener('pointercancel', cancel);
        pressing.current = null;
        if (!dragging) return;
        justDragged.current = true;
        setTimeout(() => (justDragged.current = false));
        setDrag(null);
        if (e?.type !== 'pointerup') return;
        const slot = dropSlot(latest.current.clips, clip.id, secondsAt(e.clientX));
        if (slot) latest.current.onMove?.(clip.id, slot);
      };
      const cancel = (e: globalThis.PointerEvent) => finish(e);
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', finish);
      window.addEventListener('pointercancel', cancel);
      pressing.current = () => finish();
    };
    return { px, seekFromPointer, moveFocus, press };
  }, [lanes, total, order]);
  const { px, seekFromPointer } = lanesBody;

  const original = useMemo(() => new Map(clips.map((clip) => [clip.id, clip])), [clips]);
  const rows = useMemo(
    () => (
      <>
        {tracks.map((track) => {
          return (
            <div key={track.id} data-role={track.id} className="flex h-6 border-b border-border/20">
              <div
                className="group/role sticky left-0 z-10 flex shrink-0 items-center gap-1.5 border-e border-border/40 bg-card ps-2 pe-1 text-[11px] text-muted-foreground"
                style={{ width: TRACK_LABEL_WIDTH }}
              >
                <span
                  aria-hidden="true"
                  className="size-2 shrink-0 rounded-full bg-muted-foreground/40"
                  style={track.color ? { backgroundColor: track.color } : undefined}
                />
                <span dir="auto" className="min-w-0 flex-1 truncate">
                  {track.name}
                </span>
              </div>
              <div
                data-slot="timeline-track"
                className="relative"
                style={{ width: lanes }}
                onClick={seekFromPointer}
              >
                {(byTrack.get(track.id) ?? []).map((clip) => {
                  const text = textOf(clip.id);
                  const width = px(clip.end - clip.start);
                  const source = original.get(clip.id) ?? clip;
                  const dragging = clip.id === dragId;
                  return (
                    <button
                      key={clip.id}
                      type="button"
                      tabIndex={clip.id === tabStop ? 0 : -1}
                      data-slot="timeline-clip"
                      data-clip-id={clip.id}
                      data-dragging={dragging || undefined}
                      aria-label={text.slice(0, 80)}
                      title={text.slice(0, 160)}
                      className={cn(
                        'absolute inset-y-0.5 truncate rounded-[3px] border border-border/60 bg-muted-foreground/35 px-1 text-start text-[10px] leading-[18px] text-foreground/90 outline-none hover:brightness-125 focus-visible:ring-1 focus-visible:ring-ring',
                        onMove && 'cursor-grab active:cursor-grabbing',
                        dragging && 'z-10 border-dashed border-primary ring-1 ring-primary',
                        dragId && 'transition-[left] duration-100 ease-out',
                      )}
                      style={{
                        left: px(clip.start),
                        width: Math.max(width, 2),
                        ...(track.color
                          ? {
                              backgroundColor: `color-mix(in srgb, ${track.color} 45%, transparent)`,
                            }
                          : {}),
                      }}
                      onPointerDown={(event) => lanesBody.press(event, source)}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (justDragged.current) return;
                        setActive(clip.id);
                        latest.current.onClip(source);
                      }}
                      onKeyDown={(event) => lanesBody.moveFocus(event, clip.id)}
                    >
                      {marked?.has(clip.id) && (
                        <FlagIcon
                          aria-hidden="true"
                          data-slot="clip-mark"
                          className="pointer-events-none absolute top-0 left-0 z-10 size-2.5 fill-primary text-primary"
                        />
                      )}
                      {peaks && width >= 6 && (
                        <ClipWave
                          values={clipOutline(
                            peaks,
                            source.start,
                            source.end,
                            Math.floor(width / 2),
                          )}
                        />
                      )}
                      {width >= MIN_LABELLED_CLIP ? <span className="relative">{text}</span> : null}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
      </>
    ),
    [tracks, byTrack, lanes, peaks, textOf, tabStop, lanesBody, original, dragId, onMove],
  );

  // The skimmer: a line under the pointer showing (and, with audio, sounding) that moment.
  const [skim, setSkim] = useState<number | null>(null);
  const skimAt = (event: PointerEvent<HTMLDivElement>) => {
    if (!skimming || dragId || event.pointerType === 'touch') return;
    const box = event.currentTarget.getBoundingClientRect();
    // The speaker names stay pinned at the scroller's left edge while the lanes
    // scroll under them, so pointing at a name is never a moment in the story.
    const view = scroller.current?.getBoundingClientRect();
    const overNames = view ? event.clientX < view.left + TRACK_LABEL_WIDTH : false;
    const x = event.clientX - box.left - TRACK_LABEL_WIDTH;
    const seconds = !overNames && x >= 0 && x <= lanes ? (x / lanes) * total : null;
    setSkim(seconds);
    onSkim?.(seconds);
  };
  const endSkim = () => {
    setSkim(null);
    onSkim?.(null);
  };
  useEffect(() => {
    if (!skimming) setSkim(null);
  }, [skimming]);
  // A clip drag takes over the pointer; the skimmer would otherwise stay frozen
  // where the drag began.
  useEffect(() => {
    if (!dragId) return;
    setSkim(null);
    latest.current.onSkim?.(null);
  }, [dragId]);

  return (
    <div
      ref={scroller}
      // Time runs left to right in every language (as in editing suites), so
      // positions, sticky columns and scrolling share one direction; names
      // inside keep their own direction.
      dir="ltr"
      data-slot="timeline-scroller"
      className="studio-scrollbar relative overflow-auto overscroll-contain"
      style={{ maxHeight: height }}
    >
      <div
        className="relative"
        style={{ width: TRACK_LABEL_WIDTH + lanes }}
        onPointerMove={skimAt}
        onPointerLeave={endSkim}
      >
        <div className="sticky top-0 z-20 flex h-5 border-b border-border/40 bg-card">
          <div
            className="sticky left-0 z-10 shrink-0 border-e border-border/40 bg-card"
            style={{ width: TRACK_LABEL_WIDTH }}
          />
          <div
            data-slot="timeline-ruler"
            className={canSeek ? 'relative cursor-pointer' : 'relative'}
            style={{ width: lanes }}
            onClick={seekFromPointer}
          >
            {ticks.map((tick) => (
              <span
                key={tick}
                className="absolute inset-y-0 border-s border-border/50 ps-1 font-mono text-[10px] leading-5 tabular-nums text-muted-foreground/70"
                style={{ left: px(tick) }}
              >
                {formatLineTime(tick)}
              </span>
            ))}
          </div>
        </div>
        {rows}
        {range && (range.in !== null || range.out !== null) && (
          <span
            aria-hidden="true"
            data-slot="timeline-range"
            className="pointer-events-none absolute top-0 bottom-0 z-20 border-x-2 border-amber-400 bg-amber-400/10"
            style={{
              left: TRACK_LABEL_WIDTH + px(range.in ?? 0),
              width: px((range.out ?? total) - (range.in ?? 0)),
            }}
          />
        )}
        {time !== null && (
          <span
            aria-hidden="true"
            data-slot="timeline-playhead"
            className="pointer-events-none absolute top-0 bottom-0 z-30 w-px bg-primary shadow-[0_0_0_1px_color-mix(in_srgb,var(--primary)_30%,transparent)]"
            style={{ left: TRACK_LABEL_WIDTH + px(Math.min(time, total)) }}
          />
        )}
        {skim !== null && (
          <span
            aria-hidden="true"
            data-slot="timeline-skimmer"
            className="pointer-events-none absolute top-0 bottom-0 z-30 w-px bg-destructive"
            style={{ left: TRACK_LABEL_WIDTH + px(skim) }}
          >
            <span className="absolute top-0 left-1 rounded-sm bg-destructive px-1 font-mono text-[9px] leading-4 text-white tabular-nums">
              {formatLineTime(skim)}
            </span>
          </span>
        )}
      </div>
    </div>
  );
}

/** A clip's slice of the render waveform, mirrored around the middle like an editor's clip. */
function ClipWave({ values }: { values: number[] }) {
  if (!values.length) return null;
  const d = values
    .map((value, i) => {
      const half = Math.max(1, value) / 2;
      return `M${i + 0.5} ${50 - half}V${50 + half}`;
    })
    .join('');
  return (
    <svg
      aria-hidden="true"
      data-slot="clip-wave"
      className="pointer-events-none absolute inset-0 size-full text-foreground/45"
      viewBox={`0 0 ${values.length} 100`}
      preserveAspectRatio="none"
    >
      <path d={d} stroke="currentColor" strokeWidth={1} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
