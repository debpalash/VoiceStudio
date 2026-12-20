import { GlobeIcon, MarsIcon, VenusIcon, WindIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { AU, CA, CN, GB, IN, JP, KR, PT, RU, US } from 'country-flag-icons/react/1x1';
import type { CommunityItem } from '@shared/api/community-types';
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

function trait(value: unknown) {
  return typeof value === 'string' && value !== 'Auto' ? value : '';
}

export function VoiceTraits({
  item,
  compact = false,
}: {
  item: Archetype | CommunityItem;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const gender = trait(item.facets?.gender);
  const accent = trait(item.facets?.accent);
  const age = trait(item.facets?.age);
  const pitch = trait(item.facets?.pitch);
  const lang = trait(item.facets?.lang);
  const whisper = item.facets?.whisper === true;
  const dialect = trait(item.attrs?.ChineseDialect);
  const Flag = Object.hasOwn(flags, accent) ? flags[accent] : undefined;
  const Gender = gender === 'female' ? VenusIcon : gender === 'male' ? MarsIcon : null;
  const region = accent
    ? detailLabel(t, accent)
    : dialect
      ? detailLabel(t, dialect)
      : lang || item.language;
  const details =
    [gender, age, pitch, whisper ? 'whisper' : null, accent || dialect]
      .map((value) => value && detailLabel(t, value))
      .filter(Boolean)
      .join(' · ') ||
    item.instruct ||
    '';
  const description =
    !accent && region && !details.includes(region)
      ? [details, region].filter(Boolean).join(' · ')
      : details;
  return (
    <Tooltip>
      <TooltipTrigger
        render={<button type="button" />}
        aria-label={description}
        className={`flex max-w-full flex-wrap items-center self-start rounded-md text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring ${compact ? 'min-h-6 gap-1.5' : 'mt-2 gap-2'}`}
      >
        {compact ? (
          <>
            {Gender && <Gender aria-hidden="true" className="size-4" />}
            {whisper && <WindIcon aria-hidden="true" className="size-4" />}
            {region}
          </>
        ) : (
          <>
            {Gender && (
              <span
                className={`grid size-6 place-items-center rounded-full bg-linear-to-br from-current/20 to-current/5 ring-1 ring-inset ring-current/20 ${gender === 'female' ? 'text-fuchsia-700 dark:text-fuchsia-300' : 'text-sky-700 dark:text-sky-300'}`}
              >
                <Gender aria-hidden="true" strokeWidth={2.4} className="size-4" />
              </span>
            )}
            {whisper && (
              <WindIcon
                aria-hidden="true"
                className="size-6 rounded-full bg-teal-500/10 p-1 text-teal-700 ring-1 ring-inset ring-current/20 dark:text-teal-300"
              />
            )}
            {region && (
              <span className="inline-flex items-center gap-2">
                {Flag ? (
                  <span className="relative size-5 shrink-0 overflow-hidden rounded-full shadow-sm ring-1 ring-foreground/20">
                    <Flag aria-hidden="true" className="size-full" />
                    <span
                      aria-hidden="true"
                      className="absolute inset-0 rounded-full bg-linear-to-br from-white/25 via-transparent to-black/15 ring-1 ring-inset ring-white/20"
                    />
                  </span>
                ) : (
                  <GlobeIcon
                    aria-hidden="true"
                    className="size-5 text-teal-700 dark:text-teal-300"
                  />
                )}
                {region}
              </span>
            )}
          </>
        )}
        {!region && !Gender && !whisper && details}
      </TooltipTrigger>
      <TooltipContent>{description}</TooltipContent>
    </Tooltip>
  );
}
