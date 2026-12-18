import './voice-cover.css';
import { memo, useId, type ReactNode } from 'react';

// A decorative print, stable across sorting. No audio is fetched to draw it.
const Ribbon = memo(function Ribbon({ id }: { id: string }) {
  const gradient = useId();
  let seed = 2166136261;
  for (const char of id) seed = Math.imul(seed ^ char.charCodeAt(0), 16777619) >>> 0;
  const a = 65 + (seed % 75);
  const b = 170 + ((seed >>> 8) % 70);
  const flip = seed & 1;
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 300 74"
      preserveAspectRatio="none"
      className="gallery-ribbon pointer-events-none absolute inset-x-0 top-2 h-10 w-full opacity-25 [mask-image:linear-gradient(to_right,transparent_12%,black_38%,black_62%,transparent_90%)]"
    >
      <defs>
        <linearGradient id={gradient}>
          <stop stopColor="currentColor" />
          <stop offset=".5" stopColor="var(--primary)" />
          <stop offset="1" stopColor="currentColor" />
        </linearGradient>
      </defs>
      <g
        transform={flip ? 'translate(0 74) scale(1 -1)' : undefined}
        fill="none"
        stroke={`url(#${gradient})`}
      >
        {Array.from({ length: 12 }, (_, i) => (
          <path
            key={i}
            opacity={0.22 + i * 0.028}
            strokeWidth="1.1"
            d={`M-10 ${36 + i * 4} C${a} ${-80 + 10 * i} ${b} ${155 - 14 * i} 310 ${12 + i * 4.8}`}
          />
        ))}
      </g>
    </svg>
  );
});

const colors = [
  'text-teal-700 dark:text-teal-300',
  'text-violet-700 dark:text-violet-300',
  'text-amber-700 dark:text-amber-300',
  'text-sky-700 dark:text-sky-300',
  'text-rose-700 dark:text-rose-300',
  'text-indigo-700 dark:text-indigo-300',
];

export function VoiceCover({ id, children }: { id: string; children: ReactNode }) {
  let index = 0;
  for (const char of id) index = (index * 31 + char.charCodeAt(0)) % colors.length;
  return (
    <div
      className={`gallery-cover relative isolate flex h-14 shrink-0 overflow-hidden items-center justify-between rounded-t-2xl bg-linear-to-b from-current/5 to-transparent px-4 ${colors[index]}`}
    >
      <Ribbon id={id} />
      <div className="relative flex w-full items-center justify-between [&>span>button]:size-9 [&>span>button]:rounded-full [&>span>button]:bg-card [&>span>button]:text-current [&>span>button]:shadow-sm [&>span>button:hover]:scale-105 [&>span>button_svg]:size-4 [&>button]:rounded-full [&>button]:bg-transparent [&>button]:text-foreground/75">
        {children}
      </div>
    </div>
  );
}

export const voiceCard =
  'gallery-voice group flex min-w-0 flex-col rounded-2xl bg-card/60 ring-1 ring-border/55 transition-colors hover:bg-card hover:ring-primary/35 focus-within:ring-primary/50';
