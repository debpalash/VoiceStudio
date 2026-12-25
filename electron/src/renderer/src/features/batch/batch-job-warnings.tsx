import { useTranslation } from 'react-i18next';
import { TriangleAlertIcon } from 'lucide-react';
import type { BatchJob } from '@shared/api/batch-types';

/** A finished job that is not whole: each line the backend had to leave silent. */
export function BatchJobWarnings({ job }: { job: BatchJob }) {
  const { t } = useTranslation();
  if (job.status !== 'done' || !job.warnings?.length) return null;
  return (
    <details className="mt-3 rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-xs">
      <summary className="cursor-pointer text-warning-foreground">
        <TriangleAlertIcon aria-hidden="true" className="me-1.5 inline size-3.5" />
        {t('dub.review_issues')} · {job.warnings.length}
      </summary>
      <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto text-muted-foreground">
        {job.warnings.map((warning, index) => (
          <li key={index} className="break-words">
            {warning}
          </li>
        ))}
      </ul>
    </details>
  );
}
