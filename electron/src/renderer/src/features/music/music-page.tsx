import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { Disc3Icon, MusicIcon, LoaderCircleIcon } from 'lucide-react';
import { useWorkspaceSidebarState } from '@/components/app-shell/use-workspace-sidebar';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { buttonVariants } from '@/components/ui/button';
import { Music, musicSession } from './music';
import { MusicGallery } from './music-gallery';

function MusicPage({ gallery = false }: { gallery?: boolean }) {
  const { t } = useTranslation();
  const { compact } = useWorkspaceSidebarState();
  const busy = musicSession.useBusy();
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1>
          {t('nav.music')} · {t(gallery ? 'nav.gallery' : 'music.make')}
        </h1>
        {gallery && busy && !compact && (
          <Link to="/music/create" className={buttonVariants({ variant: 'ghost', size: 'sm' })}>
            <LoaderCircleIcon className="motion-safe:animate-spin" />
            {t('sfx.generating')}
          </Link>
        )}
      </WorkspaceHeader>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-6">
        {compact && (
          <nav
            aria-label={t('nav.music')}
            className="mx-auto mb-6 flex max-w-4xl flex-wrap gap-1 border-b pb-3"
          >
            <Link
              to="/music/create"
              className={buttonVariants({ variant: gallery ? 'ghost' : 'secondary' })}
            >
              {busy ? <LoaderCircleIcon className="motion-safe:animate-spin" /> : <MusicIcon />}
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
