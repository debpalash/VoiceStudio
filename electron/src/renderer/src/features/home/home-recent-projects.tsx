import { ArrowRightIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { LongformProject } from '@/features/longform/project-library';
import { projectDisplayName, type DubProject } from '@/features/projects/project-format';
import { HomeFeatureBadge } from './home-feature-icon';
import { HomeSectionHeader } from './home-section-header';

export type HomeRecentProject =
  | { kind: 'dub'; project: DubProject }
  | { kind: 'longform'; project: LongformProject };

export function HomeRecentProjects({
  items,
  onOpen,
}: {
  items: readonly HomeRecentProject[];
  onOpen: (item: HomeRecentProject) => void | Promise<void>;
}) {
  const { t } = useTranslation();
  if (!items.length) return null;
  return (
    <section className="home-section" aria-labelledby="home-projects">
      <HomeSectionHeader id="home-projects" title={t('projects.title')} allTo="/projects" />
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,220px),1fr))] gap-2">
        {items.map((item) => {
          const destination =
            item.kind === 'dub'
              ? '/dub'
              : item.project.mode === 'stories'
                ? '/stories'
                : '/audiobook';
          const label =
            item.kind === 'dub'
              ? t('projects.dub_projects')
              : t(item.project.mode === 'stories' ? 'nav.stories' : 'audiobook.title');
          return (
            <button
              key={item.kind + ':' + item.project.id}
              type="button"
              className="home-destination home-tile group studio-panel text-left"
              onClick={() => void onOpen(item)}
            >
              <HomeFeatureBadge destination={destination} size="sm" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium" title={item.project.name}>
                  {item.kind === 'dub' ? projectDisplayName(item.project.name) : item.project.name}
                </span>
                <span className="mt-0.5 block truncate text-xs text-muted-foreground">{label}</span>
              </span>
              <ArrowRightIcon className="home-destination-arrow" aria-hidden="true" />
            </button>
          );
        })}
      </div>
    </section>
  );
}
