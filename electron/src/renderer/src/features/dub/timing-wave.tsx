import { memo } from 'react';

/**
 * The source audio along one Timeline-view block: time runs down, loudness
 * runs across, so a line's words and silences show where its edges should sit.
 */
export const TimingWave = memo(function TimingWave({
  peaks,
  start,
  end,
  duration,
}: {
  /** Loudness 0–1, evenly spaced over `duration`. */
  peaks: readonly number[];
  start: number;
  end: number;
  duration: number;
}) {
  if (!peaks.length || !(duration > 0) || !(end > start)) return null;
  const first = Math.max(0, Math.floor((start / duration) * peaks.length));
  const last = Math.min(peaks.length, Math.ceil((end / duration) * peaks.length));
  const slice = peaks.slice(first, last);
  if (!slice.length) return null;
  // One horizontal stroke per sample, centred, in a 1-wide box stretched to the block.
  const path = slice
    .map((peak, index) => {
      const half = Math.min(1, Math.max(0.03, peak)) / 2;
      return `M${(0.5 - half).toFixed(3)} ${index + 0.5}H${(0.5 + half).toFixed(3)}`;
    })
    .join('');
  return (
    <svg
      aria-hidden="true"
      data-slot="timing-wave"
      viewBox={`0 0 1 ${slice.length}`}
      preserveAspectRatio="none"
      className="pointer-events-none h-full w-5 shrink-0 text-foreground/35"
    >
      <path
        d={path}
        stroke="currentColor"
        strokeWidth={0.7}
        vectorEffect="non-scaling-stroke"
        fill="none"
      />
    </svg>
  );
});
