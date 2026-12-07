import { useEffect, useState, type ReactNode } from 'react';
import { XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from './ui/button';
import { Dialog, DialogClose, DialogContent, DialogTitle, DialogTrigger } from './ui/dialog';
import { MarkdownLite } from './markdown-lite';
import { ExternalLink } from './external-link';

function ReleaseNotes({ version }: { version: string }) {
  const { t } = useTranslation();
  const [notes, setNotes] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    // The local changelog is a separate asset, loaded only when the dialog opens.
    void import('../../../../../CHANGELOG.md?raw')
      .then(({ default: changelog }) => {
        const section = changelog
          .split(/^## /m)
          .slice(1)
          .find((entry) => entry.startsWith(`[${version}]`));
        if (active) setNotes(section?.slice(section.indexOf('\n') + 1).trim() ?? '');
      })
      .catch(() => {
        if (active) setNotes('');
      });
    return () => {
      active = false;
    };
  }, [version]);

  if (notes === null) return <p role="status">{t('common.loading')}</p>;
  if (notes) return <MarkdownLite text={notes} />;
  const releaseTag = /^\d+\.\d+\.\d+(-beta\.\d+)?$/.test(version);
  const releases = 'https://github.com/VoiceStudio-Labs/VoiceStudio/releases';
  return (
    <div className="space-y-3">
      <p>{t('updates.none')}</p>
      <ExternalLink href={releaseTag ? `${releases}/tag/v${version}` : releases}>
        {t(releaseTag ? 'update.view_release' : 'updates.open_releases')}
      </ExternalLink>
    </div>
  );
}

export function ReleaseNotesDialog({
  version,
  className,
  children,
}: {
  version: string;
  className: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <Dialog>
      <DialogTrigger render={<Button variant="link" size="sm" className={className} />}>
        {children}
      </DialogTrigger>
      <DialogContent
        showCloseButton={false}
        className="max-h-[85dvh] grid-rows-[auto_minmax(0,1fr)] gap-0 overflow-hidden p-0 sm:max-w-xl"
      >
        <div className="flex items-center justify-between gap-3 border-b border-border/60 px-5 py-3">
          <DialogTitle className="text-base">{t('updates.notes_for', { version })}</DialogTitle>
          <DialogClose
            render={<Button size="icon-sm" variant="ghost" aria-label={t('common.close')} />}
          >
            <XIcon aria-hidden="true" />
          </DialogClose>
        </div>
        <div
          tabIndex={0}
          className="min-h-0 overflow-y-auto overscroll-contain px-5 py-4 text-sm leading-relaxed text-muted-foreground"
        >
          <ReleaseNotes key={version} version={version} />
        </div>
      </DialogContent>
    </Dialog>
  );
}
