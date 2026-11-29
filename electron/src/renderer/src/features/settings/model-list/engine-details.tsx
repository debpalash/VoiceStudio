import { useContext, type ReactNode } from 'react';
import { SettingsPageTitleContext } from '../settings-layout';
import { useTranslation } from 'react-i18next';
import { BookOpenIcon, ChevronRightIcon, SlidersHorizontalIcon } from 'lucide-react';
import { ExternalLink } from '@/components/external-link';

/** Setup help shown when an engine row is expanded. */
export function EngineDetails({
  setupSummary,
  detail,
  snippet,
  docsUrl,
  tools,
}: {
  setupSummary?: string | null;
  detail?: string | null;
  snippet?: string | null;
  docsUrl?: string | null;
  tools?: ReactNode;
}) {
  const { t } = useTranslation();
  const browsing = useContext(SettingsPageTitleContext) !== null;
  if (!(browsing && setupSummary) && !detail && !snippet && !docsUrl && !tools) return null;
  const controls = (
    <>
      {tools}
      {docsUrl && (
        <ExternalLink href={docsUrl}>
          <BookOpenIcon />
          {t('common.learn_more')}
        </ExternalLink>
      )}
    </>
  );
  const instructions = (
    <>
      {browsing && setupSummary && (
        <p className="text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">
          {setupSummary}
        </p>
      )}
      {detail && (
        <p className="text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{detail}</p>
      )}
      {snippet && (
        <code className="block w-fit max-w-full overflow-x-auto rounded-md bg-muted/55 px-2 py-1 font-mono text-xs">
          {snippet}
        </code>
      )}
      <div className="flex min-w-0 flex-wrap items-center gap-2">{controls}</div>
    </>
  );
  if (!browsing) return <div className="space-y-1 py-0.5">{instructions}</div>;
  return (
    <details className="group/tools">
      <summary className="flex min-h-7 w-fit max-w-full cursor-pointer list-none items-center gap-1.5 rounded-md text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
        <SlidersHorizontalIcon aria-hidden="true" className="size-3.5" />
        {t('profileIdentity.details')}
        <ChevronRightIcon aria-hidden="true" className="size-3.5 group-open/tools:rotate-90" />
      </summary>
      <div className="space-y-2 border-s-2 border-border/60 ps-3 py-1">{instructions}</div>
    </details>
  );
}

/** "2 of 7 installed" for engines that host several models. */
export function ModelCount({ installed, total }: { installed: number; total: number }) {
  const { t } = useTranslation();
  return (
    <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
      {t('modelSettings.modelsInstalled', { installed, count: total })}
    </span>
  );
}
