import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import type { LongformResultState } from './longform-session';
import { InfoTip } from './story-chips';

/** A saved filename never authorizes a request to its previous connection. */
export function LongformResultRecovery({
  state,
  disabled,
  onRecover,
}: {
  state: LongformResultState;
  disabled: boolean;
  onRecover: () => void;
}) {
  const { t } = useTranslation();
  const legacy = state.status === 'legacy' || state.availabilityOnly;
  const message = legacy
    ? 'audiobook.result_legacy'
    : state.status === 'other-backend'
      ? 'audiobook.result_other_connection'
      : state.status === 'unknown'
        ? 'audiobook.result_connection_unknown'
        : null;
  if (!message) return null;
  return (
    <section className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border/60 bg-muted/30 px-2 py-1.5 text-xs">
      <InfoTip text={t(message)} />
      {state.status === 'legacy' ? (
        <>
          <p role="status" className="sr-only">
            {t(message)}
          </p>
          <Button
            className="h-auto min-w-0 flex-1 justify-start whitespace-normal px-1.5 text-start"
            variant="ghost"
            size="xs"
            disabled={disabled || state.recovering}
            onClick={onRecover}
          >
            {t(state.recovering ? 'common.loading' : 'audiobook.result_check_audio')}
          </Button>
        </>
      ) : (
        <p role="status" className="line-clamp-2 min-w-0 flex-1 text-muted-foreground">
          {t(message)}
        </p>
      )}
      {state.recoveryFailed && (
        <p role="alert" className="basis-full text-destructive">
          {t('audiobook.result_recovery_failed')}
        </p>
      )}
    </section>
  );
}
