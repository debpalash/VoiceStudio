import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Archetype } from '@shared/api/archetypes-types';
import { useLanguageName } from '@/lib/use-language-name';
import { detailLabel } from '@/features/design/detail-labels';
import { cn } from '@/lib/utils';

/** Crown, face, chin, neck, shoulders and chest: cool at the ends, warm in the middle. */
const BLENDS = [
  ['#b48fc9', '#f07a7a', '#f7e04b', '#f39a4a', '#a884bd', '#8f9fa6'],
  ['#7fa8e8', '#8f86ec', '#f4a6d8', '#b58af0', '#6f9fe0', '#8fb3c9'],
  ['#5fc3b8', '#7fd08a', '#f5ea6a', '#a9d468', '#4fb0b8', '#86a9a6'],
  ['#f09ac0', '#f5826a', '#fbc95c', '#f28a5c', '#d982b4', '#b59aa8'],
  ['#8d8df0', '#5fb4f0', '#8ff0d8', '#5cc4e0', '#8a86dc', '#8c9cc0'],
  ['#e0a07a', '#ec6f8c', '#ffb36b', '#e87a6a', '#b77fa8', '#a3949c'],
  ['#6fb8d8', '#f0a37a', '#ffe27a', '#e8b46a', '#6aa6c4', '#93a8ac'],
  ['#c78fe0', '#e87ac0', '#ffc2a0', '#e58aa8', '#9a86d8', '#9d98b8'],
] as const;

const BODY =
  'M42 48 L42 57 C42 64 33 67 25 70.5 C14 75 10 81 10 91 L10 102 L90 102 L90 91 C90 81 86 75 75 70.5 C67 67 58 64 58 57 L58 48 Z';
const HEAD =
  'M50 9 C60.5 9 66.5 17 66.5 27 C66.5 41 58.5 55 50 55 C41.5 55 33.5 41 33.5 27 C33.5 17 39.5 9 50 9 Z';

// Long hair in two layers: the length falls behind the neck, the parting frames the face.
const HAIR_BACK =
  'M50 4 C66 4 73 14 73 28 C73 42 72 52 77 66 C71 72 61 72 57 68 L43 68 C39 72 29 72 23 66 C28 52 27 42 27 28 C27 14 34 4 50 4 Z';
const HAIR_FRONT =
  'M50 4 C65 4 72.5 14 72 29 C72 36 70 42 67 46 C67.5 34 63 23 53 15 C46 24 37 30 33.5 45 C29.5 41 28 36 28 29 C27.5 14 35 4 50 4 Z';

/**
 * A faceless head and shoulders in a colour blend that stays with the voice
 * wherever it appears. Plain gradients, no blur filter: a long list draws many.
 */
export function VoiceAvatar({
  id,
  gender,
  className,
}: {
  id: string;
  gender?: string | null;
  className?: string;
}) {
  const key = useId();
  let hash = 0;
  for (const char of id) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  const [crown, face, chin, neck, shoulder, chest] = BLENDS[hash % BLENDS.length];
  // The light falls from either side, so voices sharing a blend still differ.
  const side = (hash >>> 8) & 1 ? 0.82 : 0.18;
  const hair = gender === 'female';
  const paint = (name: string) => `url(#${key}${name})`;
  return (
    <span
      aria-hidden="true"
      className={cn(
        'block size-10 shrink-0 overflow-hidden rounded-full bg-white ring-1 ring-foreground/10 dark:bg-white/10',
        className,
      )}
    >
      <svg viewBox="0 0 100 100" className="size-full">
        <defs>
          <linearGradient id={key + 'body'} x1="0" y1="0" x2="0" y2="1">
            <stop offset=".1" stopColor={neck} />
            <stop offset=".42" stopColor={shoulder} />
            <stop offset="1" stopColor={chest} />
          </linearGradient>
          <radialGradient id={key + 'glow'} cx={side} cy=".45" r=".5">
            <stop stopColor={chin} stopOpacity=".6" />
            <stop offset="1" stopColor={chin} stopOpacity="0" />
          </radialGradient>
          <linearGradient id={key + 'head'} x1="0" y1="0" x2="0" y2="1">
            {/* Under hair the face starts warm, so the two stay apart. */}
            <stop stopColor={hair ? face : crown} />
            <stop offset=".45" stopColor={face} />
            <stop offset=".72" stopColor={neck} />
            <stop offset="1" stopColor={chin} />
          </linearGradient>
          <radialGradient id={key + 'rim'} cx=".5" cy=".42" r=".6">
            <stop offset=".55" stopColor={chin} stopOpacity="0" />
            <stop offset="1" stopColor={chin} stopOpacity=".75" />
          </radialGradient>
          {hair && (
            <>
              {/* Placed on the canvas, not per path, so both layers melt into one. */}
              <linearGradient
                id={key + 'hair'}
                gradientUnits="userSpaceOnUse"
                x1="50"
                y1="4"
                x2="50"
                y2="72"
              >
                <stop stopColor={`color-mix(in oklab, ${crown}, ${shoulder} 30%)`} />
                <stop offset=".45" stopColor={shoulder} />
                <stop offset=".75" stopColor={face} />
                <stop offset="1" stopColor={neck} />
              </linearGradient>
              <radialGradient
                id={key + 'shine'}
                gradientUnits="userSpaceOnUse"
                cx={side * 100}
                cy="30"
                r="34"
              >
                <stop stopColor={chin} stopOpacity=".7" />
                <stop offset="1" stopColor={chin} stopOpacity="0" />
              </radialGradient>
            </>
          )}
        </defs>
        {hair && <path d={HAIR_BACK} fill={paint('hair')} />}
        {hair && <path d={HAIR_BACK} fill={paint('shine')} />}
        <path d={BODY} fill={paint('body')} />
        <path d={BODY} fill={paint('glow')} />
        <path d={HEAD} fill={paint('head')} />
        <path d={HEAD} fill={paint('rim')} />
        {hair && <path d={HAIR_FRONT} fill={paint('hair')} />}
        {hair && <path d={HAIR_FRONT} fill={paint('shine')} />}
      </svg>
    </span>
  );
}

const BARE_PITCH = new Set(['very low pitch', 'moderate pitch', 'very high pitch']);

/** Everything the voice is, in words: gender, age, pitch, whisper, accent, language. */
export function VoiceDetails({ voice, className }: { voice: Archetype; className?: string }) {
  const { t } = useTranslation();
  const languageName = useLanguageName();
  const { gender, age, pitch, whisper, accent, lang } = voice.facets;
  const details = [gender, age, pitch, whisper ? 'whisper' : null, accent]
    .filter((value): value is string => Boolean(value) && value !== 'Auto')
    .map((value) =>
      // These labels are a bare "Medium" or "Very low" outside the pitch filter.
      BARE_PITCH.has(value)
        ? `${t('clone.cat_Pitch')}: ${detailLabel(t, value)}`
        : detailLabel(t, value),
    );
  const language = lang || voice.language;
  if (!accent && language && language !== 'Auto') details.push(languageName(language));
  return (
    <p className={cn('text-xs text-muted-foreground first-letter:uppercase', className)}>
      {details.join(' · ')}
    </p>
  );
}
