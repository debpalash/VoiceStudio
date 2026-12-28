import { useState } from 'react';
import { BugIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { SetupPrivacyRow } from './setup-privacy-row';
import { getBridge } from './bridge';
import { Button } from './ui/button';
import { Spinner } from './ui/spinner';
import { Switch } from './ui/switch';
import { SettingsRow } from '@/features/settings/settings-layout';
import { useDiagnostics } from '@/hooks/use-diagnostics';
import {
  refreshDiagnosticState,
  retryDiagnosticConsent,
  setDiagnosticConsent,
} from '@/lib/diagnostic-reports';
import { useVisibleInterval } from '@/lib/visible-interval';

function choose(enabled: boolean): void {
  void setDiagnosticConsent(enabled).catch(() => {});
}

export function DiagnosticConsent({
  askUnanswered = false,
  onlyUnanswered = false,
}: {
  askUnanswered?: boolean;
  /** Later setup screens: nothing to see once answered. */ onlyUnanswered?: boolean;
} = {}) {
  const { t } = useTranslation();
  const { status, loading, saving, error } = useDiagnostics();
  // Answered before this screen; an answer given here stays on screen.
  const [answered, setAnswered] = useState<boolean>();
  // An answer still being saved counts once it is stored.
  if (status && !saving && answered === undefined) setAnswered(status.prompted);
  if (!status && error)
    return (
      <section className="rounded-lg border border-border/60 bg-muted/20 p-3">
        <p role="alert" className="text-xs text-destructive">
          {t('diagnostics.save_failed')}{' '}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={loading || saving}
            onClick={() => void retryDiagnosticConsent().catch(() => {})}
          >
            {t('common.retry')}
          </Button>
        </p>
      </section>
    );
  if (!status || (onlyUnanswered && answered && !error)) return null;
  const managed = Boolean(status.externally_managed && !getBridge()?.diagnostics);
  if (!status.prompted && !status.opted_in && (!status.available || managed)) return null;
  const pending =
    askUnanswered &&
    !status.prompted &&
    !status.opted_in &&
    status.available &&
    !managed &&
    !saving &&
    !error;
  return (
    <SetupPrivacyRow
      testId="diagnostic-consent"
      icon={BugIcon}
      title={t('diagnostics.title')}
      summary={t('setup.reports_summary')}
      details={t('diagnostics.body')}
      checked={status.opted_in}
      declineLabel={t('diagnostics.keep_off')}
      confirmLabel={pending ? t('diagnostics.allow') : undefined}
      disabled={saving || managed || (!status.available && !status.opted_in)}
      onChange={choose}
    >
      {!status.available && (
        <p className="text-xs text-muted-foreground">{t('diagnostics.unavailable')}</p>
      )}
      {managed && <p className="text-xs text-muted-foreground">{t('diagnostics.managed')}</p>}
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {t('diagnostics.save_failed')}{' '}
          <Button
            size="sm"
            variant="ghost"
            disabled={saving}
            onClick={() => void retryDiagnosticConsent().catch(() => {})}
          >
            {t('common.retry')}
          </Button>
        </p>
      )}
    </SetupPrivacyRow>
  );
}

export function DiagnosticPrivacySetting() {
  const { t } = useTranslation();
  const { status, saving, error } = useDiagnostics();
  const managed = Boolean(status?.externally_managed && !getBridge()?.diagnostics);
  return (
    <div>
      <SettingsRow
        id="privacy-diagnostics"
        title={t('diagnostics.title')}
        description={t('diagnostics.body')}
      >
        {status ? (
          <Switch
            aria-label={t('diagnostics.title')}
            checked={status.opted_in}
            disabled={saving || managed || (!status.available && !status.opted_in)}
            onCheckedChange={choose}
          />
        ) : (
          !error && <Spinner aria-label={t('common.loading')} />
        )}
      </SettingsRow>
      {status && !status.available && (
        <p className="px-4 pb-3 text-sm text-muted-foreground">{t('diagnostics.unavailable')}</p>
      )}
      {managed && (
        <p className="px-4 pb-3 text-sm text-muted-foreground">{t('diagnostics.managed')}</p>
      )}
      {error && (
        <p role="alert" className="px-4 pb-3 text-sm text-destructive">
          {t('diagnostics.save_failed')}{' '}
          <Button
            size="sm"
            variant="ghost"
            onClick={() => void retryDiagnosticConsent().catch(() => {})}
          >
            {t('common.retry')}
          </Button>
        </p>
      )}
    </div>
  );
}

/** Keep persisted consent current without coupling capture to usage analytics. */
export function DiagnosticRuntime() {
  useDiagnostics();
  // Source/web startup can precede the settings API; main IPC can also become ready later.
  useVisibleInterval(() => void refreshDiagnosticState(), 5000);
  return null;
}
