// Genre names and section tags are literal English model inputs.
export const presets = [
  {
    genre: 'Jazz',
    bpm: 86,
    ink: '#ffcf86',
    paper: '#913c43',
    prompt:
      'Instrumental, warm electric piano, upright bass and brushed drums. A relaxed jazz trio at 86 BPM. Start with a four-bar piano motif and end on a soft chord.',
  },
  {
    genre: 'Synthwave',
    bpm: 112,
    ink: '#ff90ce',
    paper: '#4737a2',
    prompt:
      'Retro synthwave at 112 BPM. Pulsing analog bass, bright arpeggios and gated snare. Build toward a wide, soaring hook.',
  },
  {
    genre: 'Ambient',
    bpm: 68,
    ink: '#9af4eb',
    paper: '#16637c',
    prompt:
      'Dreamy ambient music at 68 BPM. Layer soft felt piano over ocean sounds, slowly shifting pads and distant chimes. Fade gently into silence.',
  },
  {
    genre: 'Soul',
    bpm: 96,
    ink: '#ffda7b',
    paper: '#92511e',
    prompt:
      'Vintage soul at 96 BPM, syncopated bass, tight rhythm guitar and a mellow horn section. Bring the band together for a joyful final refrain.',
  },
];

export function MusicPresets({
  prompt,
  choose,
}: {
  prompt: string;
  choose: (text: string) => void;
}) {
  return (
    <div className="grid grid-cols-2 gap-3 @min-[36rem]:grid-cols-4">
      {presets.map(({ genre, bpm, ink, paper, prompt: text }) => (
        <button
          key={genre}
          type="button"
          aria-pressed={prompt === text}
          onClick={() => choose(text)}
          className="group relative isolate flex h-24 flex-col items-start justify-end overflow-hidden rounded-xl p-3 text-white outline-offset-4 aria-pressed:ring-2 aria-pressed:ring-primary aria-pressed:ring-offset-2 aria-pressed:ring-offset-background"
          style={{ background: paper }}
        >
          <svg
            viewBox="0 0 180 96"
            preserveAspectRatio="xMidYMid slice"
            aria-hidden="true"
            className="absolute inset-0 -z-20 size-full motion-safe:transition-transform motion-safe:duration-500 group-hover:scale-110"
            fill={ink}
          >
            {genre === 'Jazz' && (
              <>
                <circle cx="128" cy="42" r="32" />
                {Array.from({ length: 12 }, (_, i) => (
                  <path
                    key={i}
                    fill="none"
                    stroke="#311e37"
                    strokeWidth="4"
                    d={`M-10 ${12 + i * 7} Q55 ${-22 + i * 11} 82 ${48 + i * 5} T190 ${25 + i * 6}`}
                  />
                ))}
              </>
            )}
            {genre === 'Synthwave' && (
              <>
                <circle cx="121" cy="45" r="36" />
                {Array.from({ length: 9 }, (_, i) => (
                  <path key={i} stroke={paper} strokeWidth={1 + i / 2} d={`M80 ${31 + i * 6}h82`} />
                ))}
                <path fill="#231959" d="M0 45L44 31L87 65L144 46L152 50L180 19V96H0Z" />
                {Array.from({ length: 12 }, (_, i) => (
                  <path
                    key={i}
                    stroke={ink}
                    opacity=".6"
                    d={`M120 65L${i * 25 - 60} 100 M0 ${66 + i * i}h180`}
                  />
                ))}
              </>
            )}
            {genre === 'Ambient' &&
              Array.from({ length: 26 }, (_, i) => (
                <path
                  key={i}
                  stroke={ink}
                  strokeWidth="1.2"
                  fill="none"
                  d={`M-10 ${i * 4} C50 ${120 - i * 3} 90 ${-60 + i * 7} 135 ${23 + i * 2} S180 ${-30 + i * 6} 210 50`}
                />
              ))}
            {genre === 'Soul' && (
              <>
                <circle fill="#361c28" cx="140" cy="38" r="71" />
                {Array.from({ length: 14 }, (_, i) => (
                  <circle
                    key={i}
                    fill="none"
                    stroke={ink}
                    opacity=".55"
                    cx="140"
                    cy="38"
                    r={23 + i * 3.5}
                  />
                ))}
                <circle cx="140" cy="38" r="20" />
                <circle fill="#361c28" cx="140" cy="38" r="4" />
              </>
            )}
          </svg>
          <span className="absolute inset-0 -z-10 bg-linear-to-tr from-black/85 via-black/30 to-transparent" />
          <span className="font-semibold tracking-tight">{genre}</span>
          <span className="font-mono text-[11px] tracking-wide">{bpm} BPM</span>
        </button>
      ))}
    </div>
  );
}
