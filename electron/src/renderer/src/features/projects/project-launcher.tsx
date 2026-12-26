import { Link } from '@tanstack/react-router';
import { ArrowUpRightIcon, AudioLinesIcon, BookOpenIcon, FilmIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { setDubNewProjectOpen } from '../dub/dub-new-project';

const workspaces = [
  { to: '/dub', label: 'nav.dub', description: 'homeUi.dub', icon: FilmIcon, color: '#44244a' },
  {
    to: '/stories',
    label: 'nav.stories',
    description: 'homeUi.stories',
    icon: AudioLinesIcon,
    color: '#192e52',
  },
  {
    to: '/audiobook',
    label: 'projects.audiobook',
    description: 'homeUi.audiobook',
    icon: BookOpenIcon,
    color: '#103a39',
  },
] as const;

function Cover({ to }: { to: (typeof workspaces)[number]['to'] }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 260 104"
      preserveAspectRatio="xMidYMax slice"
      className="absolute inset-x-0 top-0 h-24 w-full motion-safe:transition-transform motion-safe:duration-300 motion-safe:group-hover:scale-105"
    >
      {to === '/dub' ? (
        <>
          <circle cx="190" cy="60" r="54" fill="#dd598a" />
          <circle cx="190" cy="60" r="39" fill="#ff906a" />
          <circle cx="190" cy="60" r="25" fill="#ffda9e" />
          <path fill="#873d70" d="M0 74L80 48L134 73L160 62L210 78L260 46V104H0Z" />
          <path fill="#602c58" d="M0 70L50 57L118 86L156 81L200 92L260 69V104H0Z" />
          <path fill="#44244a" d="M0 87Q48 70 115 95T260 81V104H0Z" />
        </>
      ) : to === '/stories' ? (
        <>
          <circle cx="190" cy="53" r="39" fill="#9d94ff" />
          <circle cx="204" cy="40" r="34" fill="#192e52" />
          {[...Array(19)].map((_, i) => (
            <path
              key={i}
              fill="none"
              stroke={i < 9 ? '#82d4ff' : '#9d94ff'}
              strokeWidth="1.3"
              d={`M-10 ${64 + i} C100 ${134 - i * 6} 99 ${-60 + i * 9} 169 ${44 + i * 2} S246 ${48 - i * 3} 280 ${35 + i * 3}`}
            />
          ))}
        </>
      ) : (
        <g stroke="#92e6bb" strokeWidth="1.5" fill="none">
          <circle cx="155" cy="43" r="24" stroke="none" fill="#ffdb97" />
          {[...Array(13)].map((_, i) => (
            <path
              key={i}
              d={`M38 ${84 - i * 3} Q105 ${78 - i * 6} 154 96 Q202 ${75 - i * 6} 270 ${82 - i * 4}`}
            />
          ))}
        </g>
      )}
    </svg>
  );
}

export function ProjectLauncher() {
  const { t } = useTranslation();
  return (
    <section className="mb-8 space-y-3">
      <h2 className="text-lg font-semibold tracking-tight">{t('homeUi.startCreating')}</h2>
      <div className="grid gap-3 @min-[34rem]/library:grid-cols-3">
        {workspaces.map(({ to, label, description, icon: Icon, color }) => (
          <Link
            key={to}
            to={to}
            // An open dub stays open until the user answers "New project" there.
            onClick={(event) => {
              // A modified click opens a new window and leaves this one alone.
              const here = !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);
              if (to === '/dub' && here) setDubNewProjectOpen(true);
            }}
            aria-label={`${t(label)} — ${t(description)}`}
            className="group relative isolate overflow-hidden rounded-2xl p-4 text-white ring-1 ring-white/10 ring-inset hover:ring-white/40 focus-visible:outline-2 focus-visible:outline-ring"
            style={{ backgroundColor: color }}
          >
            <div className="absolute inset-0 -z-10 @max-[34rem]/library:left-1/2">
              <Cover to={to} />
            </div>
            <div className="flex items-center gap-2 @min-[34rem]/library:mt-20">
              <Icon className="size-4 shrink-0" />
              <span className="text-base font-semibold">{t(label)}</span>
              <ArrowUpRightIcon className="ml-auto size-4 shrink-0 @max-[34rem]/library:hidden" />
            </div>
            <p className="mt-1 text-xs leading-relaxed text-white/75 @max-[34rem]/library:hidden">
              {t(description)}
            </p>
          </Link>
        ))}
      </div>
    </section>
  );
}
