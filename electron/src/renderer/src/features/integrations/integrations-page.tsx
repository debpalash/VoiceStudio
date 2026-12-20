import { VirtualGrid } from '@/components/virtual-list';
import { runRendererTask } from '@/lib/global-error-recovery';
// @ts-expect-error shared JSX component has no declaration file
import SearchableSelect from '@shared/components/SearchableSelect';
import {
  BadgeCheckIcon,
  ChevronRightIcon,
  SearchIcon,
  SlidersHorizontalIcon,
  XIcon,
} from 'lucide-react';
import { memo, useDeferredValue, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { directoryEntries, type DirectoryEntry } from './directory';
import { integrationSetup } from './setup-registry';
import { INTEGRATION_CATEGORIES, integrationCategoryKey } from './integration-categories';
import './integrations-page.css';

interface CardEntry extends DirectoryEntry {
  capabilities: string[];
}

// Built once: the directory is static, so a keystroke only re-filters.
let cardEntries: CardEntry[] | undefined;
function entriesWithCapabilities(): CardEntry[] {
  cardEntries ??= directoryEntries().map((entry) => ({
    ...entry,
    capabilities: (integrationSetup(entry.slug)?.capabilities ?? []).map(
      (capability) => `integrationCatalog.capability.${capability}`,
    ),
  }));
  return cardEntries;
}

const cardKey = (entry: CardEntry) => entry.slug;
// Keep the keyboard-focused row mounted, with no additional pinned cards.
const pinnedKeys = [] as const;

const IntegrationCard = memo(function IntegrationCard({
  entry,
  onOpen,
}: {
  entry: CardEntry;
  onOpen: (slug: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      aria-label={entry.name}
      onClick={() => onOpen(entry.slug)}
      className="integration-card"
    >
      <span className="integration-logo">
        <img src={entry.logoUrl} alt="" loading="lazy" decoding="async" />
      </span>
      <div className="min-w-0">
        <h3>{entry.name}</h3>
        <p>
          {entry.capabilities.length
            ? entry.capabilities.map((key) => t(key)).join(' · ')
            : t(integrationCategoryKey(entry.category))}
        </p>
        {entry.featured && (
          <span className="integration-badge--featured">{t('integrationCatalog.featured')}</span>
        )}
      </div>
      <ChevronRightIcon aria-hidden="true" className="size-4 rtl:rotate-180" />
    </button>
  );
});

export function IntegrationsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<string | null>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const resetSearch = () => {
    setQuery('');
    if (scroll.current) scroll.current.scrollTop = 0;
    search.current?.focus();
  };
  const deferredQuery = useDeferredValue(query);
  // Every logo opens its in-app page; vendor websites are only on its Website card.
  const openIntegration = useMemo(
    () => (slug: string) =>
      runRendererTask('Open integration', () =>
        navigate({ to: '/integrations/$slug', params: { slug } }),
      ),
    [navigate],
  );
  const entries = useMemo(entriesWithCapabilities, []);
  const categories = useMemo(
    () => INTEGRATION_CATEGORIES.filter((id) => entries.some((entry) => entry.category === id)),
    [entries],
  );
  // Lower-cased search text per entry; rebuilt only when the language changes.
  const haystacks = useMemo(
    () =>
      new Map(
        entries.map((entry) => [
          entry.slug,
          `${entry.name} ${entry.url} ${entry.capabilities.map((key) => t(key)).join(' ')} ${entry.category ? t(integrationCategoryKey(entry.category)) : ''}`.toLocaleLowerCase(),
        ]),
      ),
    [entries, t],
  );
  const needle = deferredQuery.trim().toLocaleLowerCase();
  const filtered = useMemo(
    () =>
      entries.filter(
        (entry) =>
          (!needle || haystacks.get(entry.slug)?.includes(needle)) &&
          (!category || entry.category === category),
      ),
    [entries, haystacks, needle, category],
  );
  // Ranked entries lead in their own section only on the unfiltered view.
  const sections = useMemo(() => {
    if (needle || category) return [{ id: 'results', heading: null, entries: filtered }];
    const top = filtered.filter((entry) => entry.priority !== undefined);
    const rest = filtered.filter((entry) => entry.priority === undefined);
    return [
      { id: 'top', heading: 'integrationCatalog.topHeading', entries: top },
      { id: 'all', heading: 'integrationCatalog.allHeading', entries: rest },
    ].filter((section) => section.entries.length > 0);
  }, [filtered, needle, category]);
  return (
    <div className="integrations-page">
      <WorkspaceHeader>
        <h1 className="text-sm font-medium">{t('integrationCatalog.title')}</h1>
      </WorkspaceHeader>
      <div className="integrations-content studio-scrollbar" ref={scroll}>
        <div className="integrations-container">
          <div className="integrations-toolbar">
            <div className="integrations-search">
              <SearchIcon aria-hidden="true" />
              <Input
                ref={search}
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  if (scroll.current) scroll.current.scrollTop = 0;
                }}
                placeholder={t('common.search')}
                aria-label={t('common.search')}
              />
              {query && filtered.length > 0 && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t('languagePicker.clearSearch')}
                  onClick={resetSearch}
                >
                  <XIcon />
                </Button>
              )}
            </div>
            <div className="integrations-category">
              <SearchableSelect
                menuPortal
                ariaLabel={t('integrationCatalog.categoryFilter')}
                value={category ?? 'all'}
                options={[
                  { value: 'all', label: t('integrationCatalog.category.all') },
                  ...categories.map((id) => ({ value: id, label: t(integrationCategoryKey(id)) })),
                ]}
                buttonClassName="rounded-lg border border-border bg-card px-3 h-9 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
                renderValue={({ label }: { label: string }) => (
                  <span className="flex min-w-0 items-center gap-2">
                    <SlidersHorizontalIcon
                      aria-hidden="true"
                      className="size-3.5 shrink-0 text-muted-foreground"
                    />
                    <span className="truncate">{label}</span>
                  </span>
                )}
                onChange={(id: string) => {
                  setCategory(id === 'all' ? null : id);
                  if (scroll.current) scroll.current.scrollTop = 0;
                }}
              />
            </div>
          </div>
          <div className="integrations-summary">
            <BadgeCheckIcon aria-hidden="true" className="size-4 text-primary" />
            {t('integrationCatalog.worksWith')}
            <span role="status">{filtered.length.toLocaleString()}</span>
          </div>
          <div>
            {sections.map((section) => (
              <section
                key={section.id}
                className="integrations-section"
                aria-labelledby={section.heading ? `integrations-${section.id}` : undefined}
              >
                {section.heading && (
                  <div className="integrations-section-heading">
                    <h2 id={`integrations-${section.id}`}>{t(section.heading)}</h2>
                    <span>{section.entries.length}</span>
                  </div>
                )}
                <VirtualGrid
                  items={section.entries}
                  aria-label={t(section.heading ?? 'integrationCatalog.title')}
                  scrollRef={scroll}
                  minCardWidth={236}
                  gap={10}
                  threshold={12}
                  estimateRowSize={82}
                  pinnedKeys={pinnedKeys}
                  getKey={cardKey}
                  renderCard={(entry) => <IntegrationCard entry={entry} onOpen={openIntegration} />}
                />
              </section>
            ))}
            {filtered.length === 0 && (
              <div className="integrations-empty">
                <SearchIcon aria-hidden="true" className="size-6 text-primary" />
                <p>{t('common.no_matches')}</p>
                <Button variant="outline" size="sm" onClick={resetSearch}>
                  {t('languagePicker.clearSearch')}
                </Button>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
