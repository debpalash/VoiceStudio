import { Link } from '@tanstack/react-router';
import { CompassIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { buttonVariants } from '@/components/ui/button';

/** Shown for an address no workspace owns, instead of silently landing on Home. */
export function NotFoundPage() {
  const { t } = useTranslation();
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1>{t('app.not_found_title')}</h1>
      </WorkspaceHeader>
      <div className="grid min-h-0 flex-1 place-items-center overflow-auto p-6">
        <div className="studio-panel flex max-w-sm flex-col items-center gap-5 p-8 text-center">
          <CompassIcon className="size-14 rounded-2xl bg-primary/10 p-3 text-primary" aria-hidden="true" />
          <p className="text-sm leading-relaxed text-balance text-muted-foreground">{t('app.not_found_body')}</p>
          <Link to="/" className={buttonVariants({ variant: 'default' })}>
            {t('nav.home')}
          </Link>
        </div>
      </div>
    </div>
  );
}
