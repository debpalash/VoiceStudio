import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';

/** Above this many cues in reach, only grabbable cues get an element of their own. */
export const TIMELINE_ELEMENT_LIMIT = 120;
/** Narrower cues cannot start a drag (see DubTimeline's `begin`), so they lose nothing painted. */
export const GRAB_MIN_PX = 16;
/** A click this close to a cue selects it; at fit-all zoom cues can be under a pixel. */
const HIT_PX = 3;
/** Cues sit inset this far from the track's top and bottom; clicks there scrub. */
const CUE_INSET_PX = 4;

type Span = { id: string; start: number; end: number };
/** Speaker lanes and, in pixels, where the first starts and how tall each is. */
export type TrackLanes = {
  count: number;
  laneOf: ReadonlyMap<string, number>;
  top?: number;
  laneHeight?: number;
};

/**
 * Indexes of the cues that render as elements. Every cue used to be an element,
 * so a long dub mounted thousands of them on each visit to Dubbing. Within the
 * visible stretch (plus a viewport either side) all cues stay elements until
 * there are more than TIMELINE_ELEMENT_LIMIT; past that, only cues wide enough
 * to drag do, and the rest are painted. `keep` (focus, selection, a live drag)
 * always renders so keyboard focus and editing never land on a painted cue.
 */
export function timelineElementIndexes(
  segments: readonly Span[],
  {
    duration,
    width,
    viewStart,
    viewEnd,
    keep,
  }: {
    duration: number;
    width: number;
    viewStart: number;
    viewEnd: number;
    keep: ReadonlySet<string>;
  },
): number[] {
  const pad = Math.max(0, viewEnd - viewStart);
  const from = viewStart - pad;
  const to = viewEnd + pad;
  const near: number[] = [];
  segments.forEach((segment, index) => {
    if (segment.end >= from && segment.start <= to) near.push(index);
  });
  const shown =
    near.length <= TIMELINE_ELEMENT_LIMIT
      ? near
      : near.filter((index) => {
          const segment = segments[index];
          return ((segment.end - segment.start) / duration) * width >= GRAB_MIN_PX;
        });
  const indexes = new Set(shown);
  segments.forEach((segment, index) => {
    if (keep.has(segment.id)) indexes.add(index);
  });
  return [...indexes].sort((a, b) => a - b);
}

/**
 * The cue under a point on the track: the one containing it, else the nearest
 * within HIT_PX. Every cue counts, painted or not, so a double-click still finds
 * a sub-pixel cue after the first click turned it into an element.
 */
export function cueAtPoint(
  segments: readonly Span[],
  {
    x,
    y,
    width,
    height,
    duration,
    lanes,
  }: {
    x: number;
    y: number;
    width: number;
    height: number;
    duration: number;
    /** Speaker lanes: only cues in the lane under the point count. */
    lanes?: TrackLanes;
  },
): number | null {
  const count = Math.max(1, lanes?.count ?? 1);
  const top = lanes?.top ?? 0;
  const laneHeight = lanes?.laneHeight ?? height / count;
  const lane = Math.floor((y - top) / laneHeight);
  if (y < top || lane >= count) return null;
  const within = y - top - lane * laneHeight;
  if (width <= 0 || within < CUE_INSET_PX || within > laneHeight - CUE_INSET_PX) return null;
  const time = (x / width) * duration;
  const tolerance = (HIT_PX / width) * duration;
  let best: number | null = null;
  let bestDistance = Infinity;
  for (let index = 0; index < segments.length; index += 1) {
    if (count > 1 && (lanes?.laneOf.get(segments[index].id) ?? 0) !== lane) continue;
    const { start, end } = segments[index];
    const distance = time < start ? start - time : time > end ? time - end : 0;
    if (distance <= tolerance && distance < bestDistance) {
      best = index;
      bestDistance = distance;
    }
  }
  return best;
}

/** Redraws `draw` on resize and theme changes, sizing `canvas` to `host` at device pixels. */
function useCanvasLayer(
  canvas: RefObject<HTMLCanvasElement | null>,
  host: RefObject<HTMLElement | null>,
  draw: (
    canvas: HTMLCanvasElement,
    context: CanvasRenderingContext2D | null,
    dpr: number,
    width: number,
  ) => void,
  deps: readonly unknown[],
) {
  useEffect(() => {
    const element = canvas.current;
    const container = host.current;
    if (!element || !container) return;
    const paint = () => {
      const width = container.clientWidth;
      const height = container.clientHeight;
      const dpr = window.devicePixelRatio || 1;
      element.width = Math.min(8192, Math.max(1, Math.round(width * dpr)));
      element.height = Math.max(1, Math.round(height * dpr));
      element.style.width = `${width}px`;
      element.style.height = `${height}px`;
      const context = element.getContext('2d');
      context?.clearRect(0, 0, element.width, element.height);
      draw(element, context, dpr, width);
    };
    paint();
    const observer = new ResizeObserver(paint);
    observer.observe(container);
    const themeObserver = new MutationObserver(paint);
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'data-theme', 'style'],
    });
    return () => {
      observer.disconnect();
      themeObserver.disconnect();
    };
  }, deps); // The caller lists draw's inputs.
}

/** Waveform peaks and onset ticks behind the cues; reports the track width. */
export function useTimelineWaveform({
  host,
  onsets,
  peaks,
  duration,
  editDuration,
  onWidth,
  band,
}: {
  /** Height of the waveform strip in CSS pixels; the whole canvas when absent. */
  band?: number;
  host: RefObject<HTMLElement | null>;
  onsets: number[];
  peaks: number[];
  duration: number;
  editDuration: number;
  onWidth: (width: number) => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useCanvasLayer(
    canvas,
    host,
    (element, context, dpr, width) => {
      onWidth(width);
      if (!context) return;
      const color = getComputedStyle(element).color;
      const strip = band ? band * dpr : element.height;
      if (peaks.length) {
        const middle = strip / 2;
        const step = (element.width * (editDuration / duration)) / peaks.length;
        context.fillStyle = color;
        context.globalAlpha = 0.7;
        for (let index = 0; index < peaks.length; index += 1) {
          const amplitude = Math.min(1, Math.max(0.02, peaks[index])) * strip * 0.44;
          context.fillRect(
            index * step,
            middle - amplitude,
            Math.max(1, step * 0.65),
            amplitude * 2,
          );
        }
        context.globalAlpha = 1;
      }
      context.strokeStyle = color;
      context.lineWidth = dpr;
      context.beginPath();
      for (const onset of onsets) {
        if (onset < 0 || onset > duration) continue;
        const x = Math.round((onset / duration) * element.width) + 0.5;
        // Short ticks along the strip's foot: speech starts that edits snap to.
        context.moveTo(x, strip - 5 * dpr);
        context.lineTo(x, strip);
      }
      context.stroke();
    },
    [band, duration, editDuration, onsets, peaks],
  );
  return canvas;
}

/** Which cues render as elements, and a canvas that paints the rest. */
export function usePaintedCues({
  host,
  viewport,
  segments,
  duration,
  trackWidth,
  keep,
  overlaps,
  issues,
  ready,
  lanes,
}: {
  lanes?: TrackLanes;
  host: RefObject<HTMLElement | null>;
  viewport: RefObject<HTMLElement | null>;
  segments: readonly Span[];
  duration: number;
  trackWidth: number;
  keep: readonly (string | null | undefined)[];
  overlaps: ReadonlySet<string>;
  issues?: ReadonlyMap<string, 'error' | 'warning'>;
  ready?: ReadonlySet<string>;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const palette = useRef<HTMLSpanElement>(null);
  const [scroll, setScroll] = useState<{ left: number; width: number } | null>(null);
  const keepKey = keep.filter(Boolean).join('\n');
  // Scrolling changes the view every frame but rarely which cues are elements;
  // reuse the last array then, so `painted` and the canvas don't rebuild.
  const lastIndexes = useRef<number[]>([]);
  const elementIndexes = useMemo(() => {
    const width = Math.max(1, trackWidth);
    // Until the viewport has a size (first frame, hidden), treat all of it as in view.
    const view = scroll && scroll.width > 0 ? scroll : null;
    const next = timelineElementIndexes(segments, {
      duration,
      width,
      viewStart: view ? (view.left / width) * duration : 0,
      viewEnd: view ? ((view.left + view.width) / width) * duration : duration,
      keep: new Set(keepKey.split('\n').filter(Boolean)),
    });
    const last = lastIndexes.current;
    if (next.length === last.length && next.every((index, i) => index === last[i])) return last;
    lastIndexes.current = next;
    return next;
  }, [duration, keepKey, scroll, segments, trackWidth]);
  const painted = useMemo(() => {
    const elements = new Set(elementIndexes);
    return segments.flatMap((_, index) => (elements.has(index) ? [] : [index]));
  }, [segments, elementIndexes]);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    let frame = 0;
    const read = () => {
      frame = 0;
      setScroll((current) =>
        current?.left === element.scrollLeft && current.width === element.clientWidth
          ? current
          : { left: element.scrollLeft, width: element.clientWidth },
      );
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(read);
    };
    read();
    element.addEventListener('scroll', schedule, { passive: true });
    const observer = new ResizeObserver(schedule);
    observer.observe(element);
    return () => {
      element.removeEventListener('scroll', schedule);
      observer.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [viewport]);

  useCanvasLayer(
    canvas,
    host,
    (element, context, dpr) => {
      if (!context || !painted.length || !palette.current) return;
      const colors: Record<string, string> = {};
      for (const swatch of palette.current.children)
        colors[(swatch as HTMLElement).dataset.tone ?? ''] = getComputedStyle(swatch).color;
      const inset = CUE_INSET_PX * dpr;
      const count = Math.max(1, lanes?.count ?? 1);
      const laneHeight = (lanes?.laneHeight ?? element.height / dpr / count) * dpr;
      const laneStart = (lanes?.top ?? 0) * dpr;
      for (const index of painted) {
        const segment = segments[index];
        // Same precedence as an element cue's classes: overlap, issue, ready, plain.
        const tone = overlaps.has(segment.id)
          ? 'overlap'
          : (issues?.get(segment.id) ?? (ready?.has(segment.id) ? 'ready' : 'cue'));
        context.fillStyle = colors[tone] ?? colors.cue;
        const x = (segment.start / duration) * element.width;
        const w = ((segment.end - segment.start) / duration) * element.width;
        const top = laneStart + (lanes?.laneOf.get(segment.id) ?? 0) * laneHeight;
        context.fillRect(x, top + inset, Math.max(1, w - dpr), Math.max(1, laneHeight - inset * 2));
      }
    },
    [duration, issues, lanes, overlaps, painted, ready, segments],
  );

  return { canvas, palette, elementIndexes };
}
