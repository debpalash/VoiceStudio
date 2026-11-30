import { useContext, useId, useState, type ReactNode } from 'react';
import { ChevronRightIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SettingsPageTitleContext } from '../settings-layout';
import { ModelBrandMark } from './model-brand';
import { cn } from '@/lib/utils';
import type { ListRank } from './linking';
import './model-row.css';

/** One engine (or standalone model) on a Settings -> Models family page. */
export interface FamilyItem {
  key: string;
  brandId?: string;
  /** Anchor id of the row heading (Settings search and deep links focus it). */
  anchorId: string;
  name: string;
  shortName?: string;
  summary?: ReactNode;
  summaryInDetails?: boolean;
  badges?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  headerActions?: ReactNode;
  /** Always-visible blocks under the row: failures, access help. */
  notices?: ReactNode;
  /** Expandable details: hosted models, setup snippet, docs, engine test. */
  body?: ReactNode;
  defaultOpen?: boolean;
  jobActive?: boolean;
  search: readonly (string | null | undefined)[];
  /** Search text of hosted models; a match opens the row. */
  childSearch?: readonly (readonly (string | null | undefined)[])[];
  hosted?: { repo: string; content: ReactNode }[];
  rank: ListRank;
  /** Can never run on this device: listed under the folded group. */
  folded?: boolean;
  /** A model row with install actions only; hidden where the model store is shown. */
  installOnly?: boolean;
}

export function FamilyRow({
  item,
  forceOpen = false,
  query = '',
}: {
  item: FamilyItem;
  forceOpen?: boolean;
  query?: string;
}) {
  // null until the user toggles: the default then follows late-arriving data
  // (the active engine's models load after the engine list).
  const [override, setOverride] = useState<{ query: string; open: boolean }>();
  const openState = override?.query === query ? override.open : null;
  const setOpen = (open: boolean) => setOverride({ query, open });
  const panelId = useId();
  const browsing = useContext(SettingsPageTitleContext) !== null;
  const { t } = useTranslation();
  const expandable = browsing || Boolean(item.body);
  const brandId = item.brandId ?? item.key.slice(item.key.indexOf(':') + 1);
  const name = item.name || brandId;
  const content = (
    <>
      {item.hosted?.map(({ content }) => content)}
      {item.body}
    </>
  );

  const open =
    expandable &&
    (openState ??
      (forceOpen ||
        (item.jobActive && (!browsing || Boolean(item.hosted?.length))) ||
        (!browsing && Boolean(item.defaultOpen))));
  if (browsing) {
    const shortName = item.shortName || name.split(' (')[0];
    const qualifier =
      name === shortName ? '' : name.slice(name.indexOf(' (') + 2).replace(/\)$/, '');
    return (
      <div
        data-slot="model-row"
        data-active={item.rank.active || undefined}
        className={cn('min-w-0 [zoom:1.1]', open && 'bg-muted/30')}
      >
        <div className="model-row-header relative grid min-h-10 min-w-0 items-center gap-x-2.5 gap-y-1 px-3 py-1.5 hover:bg-muted/35 @xl:px-4">
          <ModelBrandMark id={brandId} />
          <h3
            id={item.anchorId}
            tabIndex={-1}
            aria-label={name}
            className="col-start-2 row-start-1 min-w-0 outline-none"
          >
            <button
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              aria-label={name}
              aria-describedby={item.rank.active ? panelId + '-status' : undefined}
              className={cn(
                'block max-w-full text-start text-sm font-medium outline-none after:absolute after:inset-0',
                open ? 'whitespace-normal [overflow-wrap:anywhere]' : 'truncate',
              )}
              onClick={() => setOpen(!open)}
            >
              {shortName}
            </button>
          </h3>
          {item.rank.active && (
            <span
              id={panelId + '-status'}
              className="col-start-3 row-start-1 flex items-center gap-1.5 text-xs text-muted-foreground"
            >
              <span className="size-1.5 rounded-full bg-primary" />
              {t('modelSettings.selected')}
            </span>
          )}
          {item.headerActions && (
            <div className="model-row-header-actions relative z-[1] flex min-w-0 flex-wrap items-center justify-end gap-1.5 empty:hidden">
              {item.headerActions}
            </div>
          )}
          <ChevronRightIcon
            aria-hidden="true"
            className={cn(
              'pointer-events-none col-start-5 row-start-1 size-4 shrink-0 text-muted-foreground',
              open && 'rotate-90',
            )}
          />
        </div>
        {item.notices && <div className="space-y-1 px-4 pb-2">{item.notices}</div>}
        <div
          hidden={!open}
          id={panelId}
          className="min-w-0 ps-3 pe-3 pb-2 @sm:ps-[3.35rem] @xl:ps-[3.6rem] @xl:pe-4"
        >
          {(open || openState !== null) && (
            <>
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1">
                <div className="min-w-0 flex-[1_1_20rem] space-y-1">
                  {qualifier &&
                    (item.summaryInDetails ||
                      !(typeof item.summary === 'string' && item.summary.includes(qualifier))) && (
                      <p className="text-[13px] leading-5 text-foreground/85">{qualifier}</p>
                    )}
                  {!item.summaryInDetails && item.summary && item.summary !== name && (
                    <div className="max-w-prose text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">
                      {item.summary}
                    </div>
                  )}
                  <div className="model-row-facts flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground">
                    {item.badges}
                    {item.meta}
                  </div>
                </div>
                {item.actions && (
                  <div
                    role="group"
                    aria-labelledby={item.anchorId}
                    className="flex min-w-0 max-w-full flex-wrap items-center gap-2 empty:hidden @2xl:max-w-[55%]"
                  >
                    {item.actions}
                  </div>
                )}
              </div>
              {Boolean(item.hosted?.length) && (
                <div className="mt-2 divide-y divide-border/45 border-t border-border/50">
                  {item.hosted?.map(({ content }) => content)}
                </div>
              )}
              {item.body && <div>{item.body}</div>}
            </>
          )}
        </div>
      </div>
    );
  }
  return (
    <div
      data-slot="model-row"
      data-active={item.rank.active || undefined}
      className="relative px-3 py-2 transition-colors duration-150 hover:bg-muted/25 data-[active]:bg-primary/[0.035] @xl:px-4"
    >
      {item.rank.active && (
        <span
          aria-hidden="true"
          className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-primary"
        />
      )}
      <div className="flex min-w-0 flex-col gap-2 @2xl:flex-row @2xl:flex-wrap @2xl:items-center @2xl:gap-x-3">
        <div className="flex min-w-0 flex-1 items-start gap-1.5 @2xl:basis-56">
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              onClick={() => setOpen(!open)}
              className="-m-1 mt-px grid size-6 shrink-0 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              aria-labelledby={item.anchorId}
            >
              <ChevronRightIcon
                aria-hidden="true"
                className={cn(
                  'size-4 transition-transform duration-150 motion-reduce:transition-none',
                  open && 'rotate-90',
                )}
              />
            </button>
          ) : (
            <span aria-hidden="true" className="size-4 shrink-0" />
          )}
          <ModelBrandMark id={brandId} />
          <div className="min-w-0 flex-1 space-y-0.5">
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              <h3
                id={item.anchorId}
                title={item.name}
                tabIndex={-1}
                className="min-w-0 text-sm font-medium tracking-[-0.005em] outline-none [overflow-wrap:anywhere]"
              >
                {name}
              </h3>
              {item.badges}
            </div>
            {item.summary && (
              <div
                className="line-clamp-1 text-xs leading-[1.45] text-muted-foreground [overflow-wrap:anywhere]"
                title={typeof item.summary === 'string' ? item.summary : undefined}
              >
                {item.summary}
              </div>
            )}
          </div>
        </div>
        <div
          role="group"
          aria-labelledby={item.anchorId}
          className="flex min-w-0 max-w-full flex-wrap items-center gap-2 pl-6 @2xl:justify-end @2xl:pl-0 [&_button]:max-w-full"
        >
          {item.meta}
          {item.headerActions}
          {item.actions}
        </div>
      </div>
      {item.notices && <div className="mt-2 flex flex-wrap gap-2 pl-6">{item.notices}</div>}
      {expandable && (
        <div
          id={panelId}
          hidden={!open}
          className="mt-2 ml-2 space-y-2 border-l border-border/60 pl-4 @xl:ml-2.5"
        >
          {open && content}
        </div>
      )}
    </div>
  );
}
