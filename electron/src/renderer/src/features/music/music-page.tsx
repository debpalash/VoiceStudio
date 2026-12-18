import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { Disc3Icon, MusicIcon } from 'lucide-react';
import { useWorkspaceSidebarState } from '@/components/app-shell/use-workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { buttonVariants } from '@/components/ui/button';
import { Music } from './music';
import { MusicGallery } from './music-gallery';

function MusicPage({ gallery = false }: { gallery?: boolean }) {
  const { t } = useTranslation();
  const { compact } = useWorkspaceSidebarState();

  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1>
          {t('nav.music')} · {t(gallery ? 'nav.gallery' : 'music.make')}
        </h1>
      </WorkspaceHeader>
      <div className="studio-scrollbar min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
        {compact && (
          <nav
            aria-label={t('nav.music')}
            className="mx-auto mb-5 flex max-w-4xl flex-wrap gap-1 rounded-xl border border-border/50 bg-muted/30 p-1 [&>a]:flex-1 [&>a]:whitespace-normal"
          >
            <Link
              to="/music/create"
              className={buttonVariants({ variant: gallery ? 'ghost' : 'secondary' })}
            >
              <MusicIcon />
              {t('music.make')}
            </Link>
            <Link
              to="/music/gallery"
              className={buttonVariants({ variant: gallery ? 'secondary' : 'ghost' })}
            >
              <Disc3Icon />
              {t('nav.gallery')}
            </Link>
          </nav>
        )}
        {gallery ? <MusicGallery /> : <Music />}
      </div>
    </div>
  );
}
export function MakeMusicPage() {
  return <MusicPage />;
}
export function MusicGalleryPage() {
  return <MusicPage gallery />;
}
