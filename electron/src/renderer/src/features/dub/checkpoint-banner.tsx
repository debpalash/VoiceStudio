import { AlertTriangleIcon, CheckCircle2Icon, XIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';

export type CheckpointStage = 'done';

/**
 * Settings → Review mode: the finished dub's review note, or null. Off,
 * dismissed for this job, or with nothing to review shows none. Earlier stages
 * get no banner: their next step (Translate, Generate) is already the footer's
 * button, so a banner would only repeat it.
 */
export function dubCheckpoint(
  session: { phase: string; jobId: string | null; segments: unknown[] },
  reviewMode: 'on' | 'off',
  dismissed: ReadonlySet<string>,
): { stage: CheckpointStage; id: string } | null {
  if (reviewMode !== 'on' || !session.segments.length || session.phase !== 'done') return null;
  const id = `${session.jobId || 'draft'}:done`;
  return dismissed.has(id) ? null : { stage: 'done', id };
}

export function CheckpointBanner({
  timingWarnings,
  onDismiss,
}: {
  timingWarnings: number;
  onDismiss: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      role="status"
      // One slim row: the stage and its timing review; the hint is the tooltip.
      className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 bg-primary/5 px-2.5 py-1.5"
      title={t('checkpoint.done_hint')}
    >
      <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
        <CheckCircle2Icon className="size-3.5" aria-hidden="true" />
      </span>
      <p className="min-w-0 flex-1 truncate text-sm font-medium">
        {t('checkpoint.done_title')}
        <span className="sr-only"> {t('checkpoint.done_hint')}</span>
      </p>
      {timingWarnings > 0 && (
        <p className="flex shrink-0 items-center gap-1.5 text-xs text-warning">
          <AlertTriangleIcon className="size-3.5" aria-hidden="true" />
          {t('checkpoint.timing_review', { count: timingWarnings })}
        </p>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label={t('checkpoint.dismiss_title')}
        title={t('checkpoint.dismiss_title')}
        onClick={onDismiss}
      >
        <XIcon />
      </Button>
    </div>
  );
}
