import type { ReactNode } from 'react';

/** Decorative contours, independent of the microphone and audio preview. */
export function VoiceStrip({ children }: { children: ReactNode }) {
  return (
    <div className="relative isolate flex min-w-0 shrink-0 items-center justify-between gap-2 overflow-hidden rounded-2xl border border-primary/15 bg-linear-to-r from-primary/10 via-primary/5 to-card px-3 py-1.5">
      <svg
        aria-hidden="true"
        viewBox="0 0 320 68"
        preserveAspectRatio="none"
        className="pointer-events-none absolute inset-y-0 end-0 -z-10 h-full w-2/3 text-primary/15 [mask-image:linear-gradient(to_right,transparent,black_55%,transparent)]"
      >
        {Array.from({ length: 13 }, (_, i) => (
          <path
            key={i}
            d={`M0 ${20 + i * 2} C90 ${116 - i * 6} 106 ${-66 + i * 8} 175 ${18 + i * 3} S258 ${72 - i * 8} 320 33`}
            fill="none"
            stroke="currentColor"
          />
        ))}
      </svg>
      {children}
    </div>
  );
}
