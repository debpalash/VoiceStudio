import { runRendererTask } from '@/lib/global-error-recovery';
import { ChevronRightIcon, SearchIcon } from 'lucide-react';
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

const IntegrationCard = memo(function IntegrationCard({
  entry,
  onOpen,
}: {
  entry: CardEntry;
  onOpen: (slug: string) => void;
}) {
  const { t } = useTranslation();
  return (
    // content-visibility: auto skips off-screen cards, which empties a name
    // taken from their contents, so name the button explicitly.
    <button
      type="button"
      aria-label={entry.name}
      onClick={() => onOpen(entry.slug)}
      className="integration-card"
    >
      <div className="integration-card-top">
        <img src={entry.logoUrl} alt="" loading="lazy" decoding="async" />
        <ChevronRightIcon aria-hidden="true" />
      </div>
      <div className="integration-card-title">
        <h3>{entry.name}</h3>
        <span className="integration-badge integration-badge--works">
          {t('integrationCatalog.worksWith')}
        </span>
        {entry.featured && (
          <span className="integration-badge integration-badge--featured">
            {t('integrationCatalog.featured')}
          </span>
        )}
      </div>
      {entry.capabilities.length > 0 && (
        <p className="integration-card-capabilities">
          {entry.capabilities.map((key) => t(key)).join(' · ')}
        </p>
      )}
      <span className="integration-card-url" title={entry.url}>
        {new URL(entry.url).hostname}
      </span>
    </button>
  );
});

export function IntegrationsPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState<string | null>(null);
  const search = useRef<HTMLInputElement>(null);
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
      <div className="integrations-content">
        <div className="integrations-container">
          <div className="integrations-toolbar">
            <label className="integrations-search">
              <SearchIcon aria-hidden="true" />
              <Input
                ref={search}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t('common.search')}
                aria-label={t('common.search')}
              />
            </label>
            <div
              className="integrations-filters"
              role="group"
              aria-label={t('integrationCatalog.categoryFilter')}
            >
              <button
                type="button"
                aria-pressed={category === null}
                onClick={() => setCategory(null)}
              >
                {t('integrationCatalog.category.all')}
              </button>
              {categories.map((id) => (
                <button
                  type="button"
                  key={id}
                  aria-pressed={category === id}
                  onClick={() => setCategory(category === id ? null : id)}
                >
                  {t(integrationCategoryKey(id))}
                </button>
              ))}
            </div>
          </div>

          <div aria-live="polite">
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
                <div className="integrations-grid">
                  {section.entries.map((entry) => (
                    <IntegrationCard key={entry.slug} entry={entry} onOpen={openIntegration} />
                  ))}
                </div>
              </section>
            ))}
            {filtered.length === 0 && (
              <div className="integrations-empty">
                <SearchIcon aria-hidden="true" className="size-6 text-primary" />
                <p>{t('common.no_matches')}</p>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setQuery('');
                    search.current?.focus();
                  }}
                >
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
