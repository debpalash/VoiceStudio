import { GlobeIcon, MarsIcon, VenusIcon, WindIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { AU, CA, CN, GB, IN, JP, KR, PT, RU, US } from 'country-flag-icons/react/3x2';
import type { Archetype } from '@shared/api/archetypes-types';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { detailLabel } from '../design/detail-labels';

const flags: Record<string, typeof AU> = {
  'american accent': US,
  'australian accent': AU,
  'british accent': GB,
  'canadian accent': CA,
  'chinese accent': CN,
  'indian accent': IN,
  'japanese accent': JP,
  'korean accent': KR,
  'portuguese accent': PT,
  'russian accent': RU,
};

export function VoiceTraits({ item }: { item: Archetype }) {
  const { t } = useTranslation();
  const { gender, accent, age, pitch, whisper, lang } = item.facets;
  const dialect = item.attrs.ChineseDialect;
  const Flag = accent && flags[accent];
  const Gender = gender === 'female' ? VenusIcon : gender === 'male' ? MarsIcon : null;
  const region = accent
    ? detailLabel(t, accent)
    : dialect && dialect !== 'Auto'
      ? detailLabel(t, dialect)
      : lang || item.language;
  const details =
    [gender, age, pitch, whisper ? 'whisper' : null, accent]
      .map((value) => value && detailLabel(t, value))
      .filter(Boolean)
      .join(' · ') || item.instruct;
  return (
    <Tooltip>
      <TooltipTrigger
        render={<button type="button" />}
        aria-label={details}
        className="mt-1 flex max-w-full flex-wrap items-center gap-2 self-start rounded-md text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
      >
        {Gender && <Gender aria-hidden="true" className="size-4 text-foreground/85" />}
        {whisper && <WindIcon aria-hidden="true" className="size-3.5" />}
        {region && (
          <span className="inline-flex items-center gap-1.5">
            {Flag ? (
              <Flag aria-hidden="true" className="w-4 rounded-[2px]" />
            ) : (
              <GlobeIcon aria-hidden="true" className="size-3.5" />
            )}
            {region}
          </span>
        )}
        {!region && !Gender && !whisper && details}
      </TooltipTrigger>
      <TooltipContent>{details}</TooltipContent>
    </Tooltip>
  );
}
