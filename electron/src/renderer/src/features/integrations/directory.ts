import {
  INTEGRATION_CATALOG,
  integrationSlug,
  type IntegrationCatalogEntry,
} from '@shared/config/integration-catalog';
import { CONNECTORS } from './connectors';
import { integrationPriority } from './connectors/priority';
import { integrationSetup } from './setup-registry';

export interface DirectoryEntry extends IntegrationCatalogEntry {
  slug: string;
  /** 1-based rank among the top 50, when ranked. */
  priority?: number;
}

/**
 * Every visible directory entry: catalog rows plus connectors (a connector's
 * own name, URL, logo and category win over a catalog row with the same slug),
 * kept only when the setup registry can actually connect it. Ranked entries
 * come first in rank order, then the rest alphabetically.
 */
function build(): DirectoryEntry[] {
  const bySlug = new Map<string, DirectoryEntry>();
  for (const entry of INTEGRATION_CATALOG) {
    const slug = integrationSlug(entry.name);
    bySlug.set(slug, { ...entry, slug });
  }
  for (const connector of CONNECTORS) {
    const slug = integrationSlug(connector.name);
    bySlug.set(slug, {
      name: connector.name,
      url: connector.url,
      logoUrl: connector.logo,
      category: connector.category,
      featured: bySlug.get(slug)?.featured ?? false,
      slug,
    });
  }
  const visible = [...bySlug.values()]
    .filter((entry) => integrationSetup(entry.slug))
    .map((entry) => ({ ...entry, priority: integrationPriority(entry.slug) }));
  return visible.sort(
    (a, b) =>
      (a.priority ?? Infinity) - (b.priority ?? Infinity) ||
      a.name.localeCompare(b.name, 'en', { sensitivity: 'base' }),
  );
}

let cache: DirectoryEntry[] | undefined;

export function directoryEntries(): readonly DirectoryEntry[] {
  cache ??= build();
  return cache;
}

export function directoryEntry(slug: string): DirectoryEntry | undefined {
  return directoryEntries().find((entry) => entry.slug === slug);
}
