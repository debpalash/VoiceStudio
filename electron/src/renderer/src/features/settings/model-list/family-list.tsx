import { useContext, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRightIcon, type LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ModelSearch } from './model-search';
import { modelBrand } from './model-brand-info';
import { describeError } from '@/lib/api/client';
import { useModelCatalogue } from '../model-catalogue-query';
import { SettingsActionError } from '../settings-action-error';
import { SettingsPageTitleContext, SettingsRowsSkeleton } from '../settings-layout';
import { matchesQuery, normalizeQuery, sortByRank } from './linking';
import { FamilyRow, type FamilyItem } from './family-row';
import { ModelStoreShownContext } from './model-store-context';

/** Model rows and their download controls come from the catalogue; say when it failed. */
function CatalogueError() {
  const { t } = useTranslation();
  const catalogue = useModelCatalogue();
  if (!catalogue.isError) return null;
  return (
    <SettingsActionError
      className="m-4"
      title={t('modelSettings.failed')}
      detail={describeError(catalogue.error)}
      action={
        <Button size="xs" variant="ghost" onClick={() => void catalogue.refetch()}>
          {t('backend.retry')}
        </Button>
      }
    />
  );
}

/**
 * The single list of a Settings -> Models family: every engine and standalone
 * model, each with its install and select actions on the row.
 */
export function FamilyList({
  title,
  icon: Icon,
  items: allItems,
  header,
  error,
  footer,
}: {
  title: string;
  icon?: LucideIcon;
  /** Undefined while loading. */
  items?: FamilyItem[];
  header?: ReactNode;
  error?: ReactNode;
  footer?: ReactNode;
}) {
  const { t } = useTranslation();
  const storeShown = useContext(ModelStoreShownContext);
  const items = storeShown ? allItems?.filter((item) => !item.installOnly) : allItems;
  const pageTitle = useContext(SettingsPageTitleContext);
  const browsing = pageTitle !== null;
  const [availableOnly, setAvailableOnly] = useState(false);
  const availableCount = items?.filter((item) => item.rank.ready).length ?? 0;
  const [query, setQuery] = useState('');
  const needle = normalizeQuery(query);
  const names = new Map<string, number>();
  for (const item of items ?? []) {
    const base = item.name?.split(' (')[0];
    if (base) names.set(base, (names.get(base) ?? 0) + 1);
  }
  const visible = items
    ? sortByRank(
        items.flatMap((original) => {
          if (availableOnly && !original.rank.ready) return [];
          const [base, qualifier] = original.name?.split(' (') ?? [];
          const item =
            qualifier && (names.get(base) ?? 0) > 1
              ? { ...original, shortName: base + ' (' + qualifier.split(/[,)]/)[0] + ')' }
              : original;
          const fields = [
            ...item.search,
            modelBrand(item.brandId ?? item.key.split(':')[1] ?? item.key)[0],
          ];
          const ownMatch = matchesQuery(fields, needle);
          if (!needle) return [{ ...item, childHit: false }];
          const children = item.childSearch ?? [];
          const hits = children.map(
            (child) =>
              matchesQuery(child, needle) ||
              (!ownMatch && matchesQuery([...fields, ...child], needle)),
          );
          const childHit = hits.includes(true);
          if (!ownMatch && !childHit) return [];
          const hosted = childHit ? item.hosted?.filter((_, index) => hits[index]) : item.hosted;
          return [{ ...item, hosted, childHit }];
        }),
      )
    : undefined;
  const main = visible?.filter((item) => needle || !item.folded) ?? [];
  const folded = visible?.filter((item) => !needle && item.folded) ?? [];
  const searchable = Boolean(query || items?.length);
  return (
    <section className="min-w-0 space-y-2.5">
      <div className="flex min-h-7 flex-wrap items-center justify-between gap-x-3 gap-y-2 px-1">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="flex items-center gap-2 text-sm font-normal tracking-[-0.005em] text-foreground/80">
            {Icon && <Icon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />}
            <span className={pageTitle === title ? 'sr-only' : undefined}>{title}</span>
            {items && (
              <span aria-live="polite" className="text-xs tabular-nums text-muted-foreground">
                {needle || availableOnly ? `${visible?.length ?? 0} / ` : ''}
                {items.length}
              </span>
            )}
          </h2>
          {browsing &&
            (availableOnly || (availableCount > 0 && availableCount < (items?.length ?? 0))) && (
              <Button
                size="xs"
                variant="ghost"
                aria-pressed={availableOnly}
                onClick={() => setAvailableOnly(!availableOnly)}
                className="rounded-full border border-border/60 px-2.5 text-xs text-muted-foreground aria-pressed:border-primary/40 aria-pressed:bg-primary/10 aria-pressed:text-foreground"
              >
                {t('modelSettings.available')}
                <span aria-hidden="true" className="tabular-nums">
                  {availableCount}
                </span>
              </Button>
            )}
        </div>
        {searchable && (
          <div className="w-full @lg:w-64">
            <ModelSearch value={query} onChange={setQuery} />
          </div>
        )}
      </div>
      <div className="glass-panel overflow-hidden rounded-panel border border-border bg-card [&>*+*]:border-t [&>*+*]:border-border/50">
        <CatalogueError />
        {header}
        {error ??
          (!visible ? (
            <SettingsRowsSkeleton label={t('preferences.loading')} rows={3} />
          ) : (
            <>
              {main.map((item) => (
                <FamilyRow key={item.key} item={item} forceOpen={item.childHit} query={needle} />
              ))}
              {folded.length > 0 && (
                <details className="group/folded">
                  <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset [&::-webkit-details-marker]:hidden">
                    <ChevronRightIcon
                      aria-hidden="true"
                      className="size-4 transition-transform duration-150 group-open/folded:rotate-90 motion-reduce:transition-none"
                    />
                    {t('modelSettings.unavailable')} ({folded.length})
                  </summary>
                  <div className="border-t border-border/50 [&>*+*]:border-t [&>*+*]:border-border/50">
                    {folded.map((item) => (
                      <FamilyRow
                        key={item.key}
                        item={item}
                        forceOpen={item.childHit}
                        query={needle}
                      />
                    ))}
                  </div>
                </details>
              )}
              {visible.length === 0 && (
                <p role="status" className="px-4 py-6 text-center text-sm text-muted-foreground">
                  {needle || availableOnly ? t('preferences.no_matches') : t('modelSettings.empty')}
                </p>
              )}
            </>
          ))}
        {footer}
      </div>
    </section>
  );
}
