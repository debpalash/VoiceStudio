import { ListFilterIcon, XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { FACETS } from '@shared/components/gallery/facets';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Button, buttonVariants } from '@/components/ui/button';
import { useLanguageName } from '@/lib/use-language-name';
import { detailLabel } from '@/features/design/detail-labels';
import { cn } from '@/lib/utils';

export type VoiceFacets = Record<string, string>;

const GROUPS = [
  ['gender', 'clone.cat_Gender'],
  ['age', 'clone.cat_Age'],
  ['pitch', 'clone.cat_Pitch'],
  ['accent', 'clone.cat_AccentDialect'],
  ['lang', 'clone.language'],
] as const;

/** One value per characteristic; choosing the active one again clears it. */
export function toggleFacet(facets: VoiceFacets, key: string, value: string): VoiceFacets {
  const { [key]: current, ...rest } = facets;
  return current === value ? rest : { ...rest, [key]: value };
}

function useFacetLabel() {
  const { t } = useTranslation();
  const languageName = useLanguageName();
  return (key: string, value: string) =>
    key === 'whisper'
      ? t('clone.opt_whisper')
      : key === 'lang'
        ? languageName(value)
        : detailLabel(t, value);
}

function FacetLabel({ children }: { children: string }) {
  return <span className="inline-block first-letter:uppercase">{children}</span>;
}

/** Filter button and panel for the characteristics gallery voices carry. */
export function VoiceFilters({
  facets,
  onChange,
}: {
  facets: VoiceFacets;
  onChange: (facets: VoiceFacets) => void;
}) {
  const { t } = useTranslation();
  const label = useFacetLabel();
  const count = Object.keys(facets).length;
  const option = (key: string, value: string) => (
    <Button
      key={value}
      size="xs"
      variant={facets[key] === value ? 'default' : 'outline'}
      className="rounded-full font-normal"
      aria-pressed={facets[key] === value}
      onClick={() => onChange(toggleFacet(facets, key, value))}
    >
      <FacetLabel>{label(key, value)}</FacetLabel>
    </Button>
  );
  return (
    <Popover>
      <PopoverTrigger
        aria-label={t('gallery.filters')}
        title={t('gallery.filters')}
        className={cn(
          buttonVariants({ variant: 'ghost', size: 'icon' }),
          'relative shrink-0 data-popup-open:bg-accent',
        )}
      >
        <ListFilterIcon />
        {count > 0 && (
          <span className="absolute -end-0.5 -top-0.5 grid size-4 place-items-center rounded-full bg-primary text-[10px] text-primary-foreground tabular-nums">
            {count}
          </span>
        )}
      </PopoverTrigger>
      <PopoverContent
        align="end"
        aria-label={t('gallery.filters')}
        className="flex max-h-[min(34rem,var(--available-height))] w-[min(22rem,calc(100vw-24px))] flex-col bg-popover!"
      >
        <div className="flex h-11 shrink-0 items-center justify-between border-b border-border/60 px-3">
          <h3 className="text-sm font-medium">{t('gallery.filters')}</h3>
          {count > 0 && (
            <Button size="xs" variant="ghost" onClick={() => onChange({})}>
              {t('gallery.reset')}
            </Button>
          )}
        </div>
        <div className="studio-scrollbar min-h-0 space-y-3 overflow-y-auto p-3">
          {GROUPS.map(([key, title]) => (
            <div key={key} role="group" aria-label={t(title)}>
              <p className="mb-1.5 text-xs font-medium text-muted-foreground">{t(title)}</p>
              <div className="flex flex-wrap gap-1.5">
                {FACETS[key].map((value) => option(key, value))}
              </div>
            </div>
          ))}
          <div role="group" aria-label={t('clone.cat_Style')}>
            <p className="mb-1.5 text-xs font-medium text-muted-foreground">
              {t('clone.cat_Style')}
            </p>
            {option('whisper', 'true')}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** The filters in effect, each removable without reopening the panel. */
export function ActiveVoiceFilters({
  facets,
  onChange,
}: {
  facets: VoiceFacets;
  onChange: (facets: VoiceFacets) => void;
}) {
  const { t } = useTranslation();
  const label = useFacetLabel();
  const active = Object.entries(facets);
  if (!active.length) return null;
  return (
    <div className="flex flex-wrap gap-1">
      {active.map(([key, value]) => (
        <Button
          key={key}
          size="xs"
          variant="secondary"
          className="rounded-full font-normal"
          aria-label={t('common.remove', { term: label(key, value) })}
          onClick={() => onChange(toggleFacet(facets, key, value))}
        >
          <FacetLabel>{label(key, value)}</FacetLabel>
          <XIcon />
        </Button>
      ))}
    </div>
  );
}
