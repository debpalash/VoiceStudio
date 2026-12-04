// Adapted from T3 Code's settingsLayout and WorkspacePageContainer (MIT).
// See electron/T3CODE-LICENSE.txt.
import { createContext, useContext, type ReactNode } from 'react';
import { ChevronRightIcon, InfoIcon, type LucideIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';

/**
 * The current Settings page title (the breadcrumb). A section with the same
 * title keeps its heading for screen readers only, so the page never repeats
 * its name as a small heading right under the breadcrumb.
 */
export const SettingsPageTitleContext = createContext<string | null>(null);

/**
 * The heading of a step that hosts settings sections outside the Settings page
 * (the setup wizard). A section with that same title keeps its heading for
 * screen readers only, as under a page title, without changing how other
 * sections in the step lay out.
 */
export const SettingsStepTitleContext = createContext<string | null>(null);

export function SettingsContent({
  children,
  fullBleed = false,
}: {
  children: ReactNode;
  fullBleed?: boolean;
}) {
  return (
    <div
      className={cn(
        '@container min-h-0 min-w-0 flex-1',
        fullBleed ? 'overflow-hidden' : 'overflow-y-auto [scrollbar-gutter:stable]',
      )}
    >
      <div
        className={cn(
          'flex w-full min-w-0 flex-col',
          fullBleed
            ? 'h-full min-h-0'
            : 'mx-auto max-w-6xl gap-5 px-4 pt-4 pb-12 @xl:px-6 @4xl:px-10',
        )}
      >
        {children}
      </div>
    </div>
  );
}

export function SettingsSection({
  title,
  children,
  icon: Icon,
  contentVariant = 'rows',
  collapsible = false,
  defaultOpen = false,
  onCollapse,
}: {
  title: string;
  children: ReactNode;
  icon?: LucideIcon;
  contentVariant?: 'rows' | 'cards';
  collapsible?: boolean;
  defaultOpen?: boolean;
  onCollapse?: () => void;
}) {
  const pageTitle = useContext(SettingsPageTitleContext);
  const stepTitle = useContext(SettingsStepTitleContext);
  const repeatsPageTitle = pageTitle === title || stepTitle === title;
  // A section named like its page is that page's body: nothing to fold away.
  if (pageTitle !== null && collapsible && !repeatsPageTitle)
    return (
      <details
        data-slot="settings-disclosure"
        open={defaultOpen}
        onToggle={(event) => {
          if (event.target === event.currentTarget && !event.currentTarget.open) onCollapse?.();
        }}
        className="group/section min-w-0 border-b border-border/50 open:pb-2"
      >
        <summary className="flex min-h-12 cursor-pointer list-none items-center gap-2.5 rounded-md px-2 text-sm hover:bg-muted/30 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          {Icon && <Icon aria-hidden="true" className="size-4 text-muted-foreground" />}
          <h2 className="min-w-0 flex-1 font-medium">{title}</h2>
          <ChevronRightIcon
            aria-hidden="true"
            className="size-4 text-muted-foreground group-open/section:rotate-90"
          />
        </summary>
        <div className="mx-1 mb-1 min-w-0 divide-y divide-border/45 rounded-xl border border-border/50 bg-card px-1 py-1 @xl:mx-2 @xl:px-2">
          {children}
        </div>
      </details>
    );
  return (
    <section className="min-w-0 space-y-2.5">
      <h2
        className={
          repeatsPageTitle
            ? 'sr-only'
            : 'flex min-h-7 items-center gap-2 px-1 text-ui font-semibold text-foreground'
        }
      >
        {Icon && <Icon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />}
        {title}
      </h2>
      <div
        className={cn(
          contentVariant === 'rows'
            ? 'glass-panel rounded-panel border border-border bg-card [&>*+*]:border-t [&>*+*]:border-border/50'
            : 'grid grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))] gap-3',
        )}
      >
        {children}
      </div>
    </section>
  );
}

export function SettingsRow({
  className,
  id,
  title,
  titleHidden = false,
  description,
  descriptionOnDemand = false,
  children,
  variant = 'row',
  active = false,
}: {
  className?: string;
  id: string;
  title: ReactNode;
  titleHidden?: boolean;
  description?: ReactNode;
  descriptionOnDemand?: boolean;
  children: ReactNode;
  variant?: 'row' | 'card';
  active?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div
      data-slot="settings-row"
      data-active={active || undefined}
      className={cn(
        'px-3.5 py-2.5',
        variant === 'card' &&
          'glass-panel min-h-40 rounded-panel border border-border bg-card transition-[border-color,background-color,box-shadow] duration-200 hover:border-foreground/25 data-[active]:border-primary/60 data-[active]:bg-primary/[0.055] data-[active]:shadow-[0_0_0_1px_color-mix(in_oklab,var(--primary)_12%,transparent),0_12px_30px_-24px_var(--primary)] motion-reduce:transition-none',
        className,
      )}
    >
      <div
        className={cn(
          'flex min-w-0 flex-col items-stretch gap-2',
          variant === 'row'
            ? '@2xl:flex-row @2xl:items-center @2xl:justify-between @2xl:gap-x-8'
            : 'h-full',
        )}
      >
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-1.5">
          <h3
            tabIndex={-1}
            id={id}
            className={titleHidden ? 'sr-only' : 'min-h-5 text-sm font-medium tracking-[-0.005em]'}
          >
            {title}
          </h3>
          {description && descriptionOnDemand && (
            <details className="group/help contents">
              <summary
                className="grid size-6 cursor-pointer list-none place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-ring [&::-webkit-details-marker]:hidden"
                aria-labelledby={id + ' ' + id + '-help'}
              >
                <InfoIcon className="size-3.5" aria-hidden="true" />
                <span id={id + '-help'} className="sr-only">
                  {t('common.more_info')}
                </span>
              </summary>
              <div className="w-full pt-1 text-xs leading-5 text-muted-foreground">
                {description}
              </div>
            </details>
          )}
          {description && !descriptionOnDemand && (
            <div
              className={cn(
                'w-full text-xs leading-5 text-muted-foreground',
                variant === 'card' && '[overflow-wrap:anywhere]',
              )}
            >
              {description}
            </div>
          )}
        </div>
        <div
          role="group"
          aria-labelledby={id}
          className={cn(
            'flex min-w-0 max-w-full flex-wrap items-center gap-2 [&_input]:max-w-full [&_button]:max-w-full',
            variant === 'row' ? '@2xl:justify-end' : 'mt-auto justify-start',
          )}
        >
          {children}
        </div>
      </div>
    </div>
  );
}

export function SettingsRowsSkeleton({ label, rows = 2 }: { label: string; rows?: number }) {
  return (
    <div role="status" aria-label={label} className="divide-y divide-border/50">
      <span className="sr-only">{label}</span>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex min-h-14 items-center gap-6 px-4 py-3">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="h-3.5 w-full max-w-52 animate-pulse rounded bg-muted motion-reduce:animate-none" />
            <div className="h-2.5 w-full max-w-72 animate-pulse rounded bg-muted/70 motion-reduce:animate-none" />
          </div>
          <div className="h-7 w-20 shrink-0 animate-pulse rounded-lg bg-muted motion-reduce:animate-none" />
        </div>
      ))}
    </div>
  );
}
