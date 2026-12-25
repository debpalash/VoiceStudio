import { useTranslation } from 'react-i18next';
import { TriangleAlertIcon } from 'lucide-react';
import type { BatchJob } from '@shared/api/batch-types';

const LINE_TEXT = {
  silent: 'batch.status_failed',
  untranslated: 'dub.review_untranslated',
  cut: 'dub.issue_timing',
} as const;

/** A finished job that is not whole: each line left silent, not translated or cut short. */
export function BatchJobWarnings({ job }: { job: BatchJob }) {
  const { t } = useTranslation();
  const details = job.warnings ?? [];
  const lines = job.flagged_lines ?? [];
  if (job.status !== 'done' || !(lines.length || details.length)) return null;
  return (
    <details className="mt-3 rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-xs">
      <summary className="cursor-pointer text-warning-foreground">
        <TriangleAlertIcon aria-hidden="true" className="me-1.5 inline size-3.5" />
        {t('dub.review_issues')} · {lines.length || details.length}
      </summary>
      <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto text-muted-foreground">
        {lines.length
          ? lines.map((line, index) => (
              <li key={index}>
                {t('batch.seg', { current: line.segment, total: line.total })} ·{' '}
                {line.lang.toUpperCase()} · {t(LINE_TEXT[line.kind] ?? 'dub.issue_warning')}
              </li>
            ))
          : details.map((detail, index) => (
              <li key={index} className="break-words">
                {detail}
              </li>
            ))}
      </ul>
      {lines.length > 0 && details.length > 0 && (
        <details className="mt-2 text-muted-foreground">
          <summary className="cursor-pointer">{t('common.more_info')}</summary>
          <p className="mt-1 max-h-40 overflow-y-auto break-words whitespace-pre-line">
            {details.join('\n')}
          </p>
        </details>
      )}
    </details>
  );
}
