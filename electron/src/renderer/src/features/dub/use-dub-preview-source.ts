import type { PublishedCuePlayback } from './dub-cue-playback';
import type { DubSession } from './dub-session';
import type { i18n } from 'i18next';
import { fingerprintRevision } from './dub-page-helpers';
import { useMemo } from 'react';
import { dubPreservesBackground } from './dub-flow-state';
import { apiPath } from '@/lib/api/client';
import { usePaneResize } from '@/hooks/use-pane-resize';

export interface DubPreviewSourceInput {
  session: DubSession;
  preview: string;
  code: string | undefined;
  publishedMixes: PublishedCuePlayback | undefined;
  audioOnlyPreview: boolean;
  hasMonitor: boolean;
  i18n: Pick<i18n, 'dir'>;
}

/** Preview media URLs, revisions and the monitor pane. */
export function useDubPreviewSource({
  session,
  preview,
  code,
  publishedMixes,
  audioOnlyPreview,
  hasMonitor,
  i18n,
}: DubPreviewSourceInput) {
  const job = encodeURIComponent(session.jobId || '');
  const previewRevision = useMemo(
    () =>
      preview === 'original'
        ? ''
        : session.publishedRevisionByLang?.[preview] ||
          fingerprintRevision(session.fingerprintsByLang?.[preview]),
    [preview, session.fingerprintsByLang, session.publishedRevisionByLang],
  );
  const completeRevision = useMemo(
    () =>
      code
        ? session.publishedRevisionByLang?.[code] ||
          fingerprintRevision(session.fingerprintsByLang?.[code])
        : '',
    [code, session.fingerprintsByLang, session.publishedRevisionByLang],
  );
  const previewPublication = publishedMixes?.[preview]?.revision;
  const completePublication = code ? publishedMixes?.[code]?.revision : undefined;
  const publicationQuery = (publication: string | undefined, revision: string) =>
    publication
      ? `&publication=${encodeURIComponent(publication)}`
      : revision
        ? `&v=${encodeURIComponent(revision)}`
        : '';
  const preservePreviewBg = dubPreservesBackground(session);
  const previewBedLevel = session.exportOptions?.bedLevel ?? 100;
  const previewAudio = session.subtitleOnly || session.inputType === 'audio' || audioOnlyPreview;
  const previewMix = `&preserve_bg=${preservePreviewBg}&bed_level=${Math.max(0, Math.min(400, previewBedLevel)) / 100}`;
  const completedAudioUrl = code
    ? apiPath(
        `/dub/download-audio/${job}?lang=${encodeURIComponent(code)}${previewMix}${publicationQuery(completePublication, completeRevision)}`,
      )
    : '';
  const splitWorkspace = hasMonitor && !previewAudio && session.segments.length > 0;
  const monitorResize = usePaneResize({
    storageKey: 'voicestudio.dub.monitorWidth',
    side: i18n.dir() === 'rtl' ? 'right' : 'left',
    minimum: 320,
    initial: 520,
    initialFraction: 0.52,
    reserve: 360,
    enabled: splitWorkspace,
    // Full screen fits the column to the window until a width is chosen (dub-workspace.css).
    rendered: true,
  });
  const source = apiPath(
    preview === 'original'
      ? `/dub/${previewAudio ? 'audio' : 'media'}/${job}`
      : `/dub/${previewAudio ? 'download-audio' : 'preview-video'}/${job}?lang=${encodeURIComponent(preview)}${previewMix}${publicationQuery(previewPublication, previewRevision)}`,
  );
  return {
    job,
    completeRevision,
    previewPublication,
    completePublication,
    previewAudio,
    previewMix,
    completedAudioUrl,
    splitWorkspace,
    monitorResize,
    source,
  };
}
