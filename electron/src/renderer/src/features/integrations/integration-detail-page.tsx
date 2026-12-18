import { useMemo, useState, type ReactNode } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { integrationSetup, type IntegrationSetup, type SetupBlock } from './setup-registry';
import { integrationCategoryKey } from './integration-categories';
import { IntegrationDetailColumns } from './integration-detail-layout';
import { saveLocalFile } from '@/lib/local-export';
import { describeError } from '@/lib/api/client';
import {
  ArrowLeftIcon,
  BlocksIcon,
  BookOpenIcon,
  CircleCheckIcon,
  ChevronRightIcon,
  CopyIcon,
  DownloadIcon,
  ExternalLinkIcon,
} from 'lucide-react';
import { Link, useParams } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { getBridge, platformFamily } from '@/components/bridge';
import type { IntegrationCatalogEntry } from '@shared/config/integration-catalog';
import { directoryEntry } from './directory';
import './integrations-page.css';

function openExternal(url: string) {
  const bridge = getBridge();
  if (bridge) void bridge.files.openExternal(url);
  else window.open(url, '_blank', 'noopener,noreferrer');
}

function CopyButton({ text, destination }: { text: string; destination?: string }) {
  const { t } = useTranslation();
  const label = destination ? `${t('network.copy_link')} · ${destination}` : undefined;
  return (
    <Button
      size={destination ? 'icon-sm' : 'xs'}
      variant="ghost"
      title={label}
      aria-label={label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          toast.success(t('transcriptions.copied'));
        } catch {
          toast.error(t('transcriptions.copy_failed'));
        }
      }}
    >
      <CopyIcon aria-hidden="true" />
      {!destination && t('transcriptions.copy')}
    </Button>
  );
}

function SetupBlockView({ block }: { block: SetupBlock }) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const headingId = `setup-${block.id}`;
  const codeId = `code-${block.id}`;
  const [expanded, setExpanded] = useState(() => block.text.trimEnd().split('\n').length <= 8);
  // A block may be explanation only (steps or a hint, nothing to copy).
  const hasCode = block.text.trim().length > 0;
  return (
    <section className="integration-setup-block space-y-2" aria-labelledby={headingId}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <h4 id={headingId}>
          {hasCode ? (
            <button
              type="button"
              aria-expanded={expanded}
              aria-controls={codeId}
              className="inline-flex min-h-8 items-center gap-2 rounded-sm text-start focus-visible:outline-ring"
              onClick={() => setExpanded(!expanded)}
            >
              <ChevronRightIcon
                aria-hidden="true"
                className={expanded ? 'size-4 rotate-90' : 'size-4'}
              />
              {t(block.titleKey)}
            </button>
          ) : (
            t(block.titleKey)
          )}
        </h4>
        {hasCode && (
          <div className="flex flex-wrap items-center gap-1">
            <CopyButton text={block.text} />
            {block.download && (
              <Button
                size="xs"
                variant="outline"
                disabled={saving}
                aria-busy={saving}
                onClick={async () => {
                  setSaving(true);
                  try {
                    const result = await saveLocalFile(
                      new Blob([block.text], { type: block.download!.type }),
                      block.download!.file,
                    );
                    if (!result.canceled) toast.success(t('nav.saved'));
                  } catch (error) {
                    toast.error(t('clone.download_failed', { message: describeError(error) }));
                  } finally {
                    setSaving(false);
                  }
                }}
              >
                <DownloadIcon aria-hidden="true" />
                {t('clone.download')}
              </Button>
            )}
          </div>
        )}
      </div>
      {block.hintKey && <p>{t(block.hintKey, block.hintValues)}</p>}
      {block.steps && block.steps.length > 0 && (
        <ol className="list-decimal space-y-1 ps-5">
          {block.steps.map((step) => (
            <li key={step.key}>{t(step.key, step.values)}</li>
          ))}
        </ol>
      )}
      {hasCode && (
        <pre
          id={codeId}
          hidden={!expanded}
          tabIndex={0}
          aria-labelledby={headingId}
          role="group"
          className="max-h-80 overflow-auto rounded-lg bg-muted/40 p-4 text-xs"
          data-language={block.language}
        >
          <code>{block.text}</code>
        </pre>
      )}
      {block.notes?.map((note) => (
        <p key={note.key}>{t(note.key, note.values)}</p>
      ))}
    </section>
  );
}

function DetailHero({
  entry,
  setup,
  status,
  action,
}: {
  entry: IntegrationCatalogEntry;
  setup: IntegrationSetup | undefined;
  status?: ReactNode;
  action?: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <section className="integration-detail-hero" aria-labelledby="integration-detail-name">
      <div className="integration-detail-logo">
        <img src={entry.logoUrl} alt="" />
      </div>
      <div className="integration-detail-hero-copy">
        <p className="integration-detail-kicker">
          <BlocksIcon aria-hidden="true" />
          {t(integrationCategoryKey(entry.category))}
        </p>
        <div className="integration-detail-title-row">
          <h1 id="integration-detail-name">{entry.name}</h1>
          {entry.featured && (
            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
              {t('integrationCatalog.featured')}
            </span>
          )}
          {status}
        </div>
        <p className="integration-detail-tagline">
          {t(setup ? setup.taglineKey : 'integrationCatalog.externalHint')}
        </p>
      </div>
      {(action || setup) && (
        <div className="integration-detail-hero-actions">
          {action}
          {setup && (
            <div className="flex min-w-0 items-center gap-1">
              <a
                href={setup.docs}
                target="_blank"
                rel="noopener noreferrer"
                title={setup.docs}
                className="integration-docs-link"
              >
                <BookOpenIcon aria-hidden="true" />
                {t('common.learn_more')} · {new URL(setup.docs).hostname}
              </a>
              <CopyButton text={setup.docs} destination={t('common.learn_more')} />
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export function IntegrationDetailPage() {
  const { t } = useTranslation();
  const { slug } = useParams({ strict: false });
  const backend = useBackendStatus();
  const setup = integrationSetup(slug ?? '');
  const blocks = useMemo(
    () => setup?.blocks(backend.baseUrl, platformFamily()) ?? null,
    [setup, backend.baseUrl],
  );
  const entry = directoryEntry(slug ?? '');
  if (!entry || !setup) {
    return (
      <div className="integrations-page">
        <WorkspaceHeader>
          <h1 className="text-sm font-medium">{t('integrationCatalog.title')}</h1>
        </WorkspaceHeader>
        <div className="integrations-content">
          <div className="integrations-container integrations-detail-empty">
            <p>{t('common.no_matches')}</p>
            <Link to="/integrations" className="integration-back-link">
              <ArrowLeftIcon />
              {t('common.back')}
            </Link>
          </div>
        </div>
      </div>
    );
  }
  const capabilities = (
    <section className="integration-detail-panel" aria-labelledby="integration-capabilities">
      <h3 id="integration-capabilities">{t('integrationCatalog.capabilitiesTitle')}</h3>
      <p className="integration-works-with">
        <CircleCheckIcon aria-hidden="true" />
        {t('integrationCatalog.worksWith')}
      </p>
      <div className="integration-capabilities">
        {setup.capabilities.map((capability) => (
          <span key={capability}>{t(`integrationCatalog.capability.${capability}`)}</span>
        ))}
      </div>
    </section>
  );
  const website = (
    <section
      className="integration-detail-panel integration-detail-action"
      aria-labelledby="integration-website"
    >
      <h3 id="integration-website">{t('integrationCatalog.websiteTitle')}</h3>
      <div className="integration-detail-url flex items-center gap-1">
        <span title={entry.url}>{new URL(entry.url).hostname}</span>
        <CopyButton text={entry.url} destination={t('integrationCatalog.websiteTitle')} />
      </div>
      <button
        type="button"
        onClick={() => openExternal(entry.url)}
        className="integration-open-button"
      >
        {t('common.open')}
        <ExternalLinkIcon aria-hidden="true" />
      </button>
    </section>
  );
  const rail = (
    <>
      {capabilities}
      {website}
    </>
  );
  const hero = (slots: { status?: ReactNode; action?: ReactNode }) => (
    <DetailHero entry={entry} setup={setup} {...slots} />
  );

  const renderBlock = (block: SetupBlock) => (
    <SetupBlockView key={`${slug}-${block.id}`} block={block} />
  );
  let body: ReactNode;
  if (setup?.panel) {
    body = <setup.panel hero={hero} rail={rail} />;
  } else {
    body = (
      <>
        {hero({})}
        <IntegrationDetailColumns
          main={
            <section
              className="integration-detail-panel space-y-4"
              aria-labelledby="integration-setup-title"
            >
              <h3 id="integration-setup-title">
                {t('integrationCatalog.setupTitle', { name: entry.name })}
              </h3>
              {blocks ? (
                setup.additionalBlocks && blocks.length > 1 ? (
                  <>
                    {renderBlock(blocks[0])}
                    <details
                      key={slug}
                      open={setup.additionalBlocks === 'examples'}
                      className="space-y-4 border-t border-border/50 pt-3"
                    >
                      <summary className="cursor-pointer text-sm font-medium">
                        {t(setup.additionalBlocks === 'examples' ? 'calls.examples' : 'voiceControls.options')}
                      </summary>
                      {blocks.slice(1).map(renderBlock)}
                    </details>
                  </>
                ) : (
                  blocks.map(renderBlock)
                )
              ) : (
                <p>{t('integrationCatalog.setupUnavailable')}</p>
              )}
              {setup.voiceBindings && (
                <Link to="/settings/sharing" className="integration-inline-link">
                  {t('integrationCatalog.voiceBindings')}
                </Link>
              )}
            </section>
          }
          railBottom={rail}
        />
      </>
    );
  }

  return (
    <div className="integrations-page">
      <WorkspaceHeader>
        <Link to="/integrations" className="integration-catalog-link">
          <ArrowLeftIcon aria-hidden="true" />
          {t('integrationCatalog.title')}
        </Link>
      </WorkspaceHeader>
      <div className="integrations-content">
        <div className="integrations-container integrations-detail">{body}</div>
      </div>
    </div>
  );
}
