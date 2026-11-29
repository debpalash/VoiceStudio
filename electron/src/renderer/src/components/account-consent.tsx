import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CheckIcon, CloudIcon, MonitorIcon } from 'lucide-react';
import { useAccount } from '@/features/account/use-account';

const choices = [
  { enabled: true, label: 'account.use_yes', icon: CloudIcon },
  { enabled: false, label: 'account.use_no', icon: MonitorIcon },
] as const;

export function AccountConsent({
  onRequirementChange,
}: {
  onRequirementChange?: (required: boolean) => void;
}) {
  const { t } = useTranslation();
  const { state, loading, readFailed, retryRead, setSwitches } = useAccount();
  const [answeredHere, setAnsweredHere] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const required = Boolean(state?.available && !state.prompted);
  useEffect(() => {
    if (!loading) onRequirementChange?.(required || saving);
  }, [required, loading, saving, onRequirementChange]);

  if (readFailed && !state)
    return (
      <fieldset className="space-y-2">
        <legend>{t('account.menu_settings')}</legend>
        <p role="alert">{t('common.error')}</p>
        <button type="button" onClick={retryRead} className="text-sm underline">{t('account.retry')}</button>
      </fieldset>
    );
  if (!state?.available || (!required && !answeredHere)) return null;

  async function choose(enabled: boolean) {
    if (saving) return;
    setSaving(true);
    setFailed(false);
    setAnsweredHere(true);
    try {
      const result = await setSwitches(
        enabled ? { accountEnabled: true } : { accountEnabled: false, syncEnabled: false },
      );
      setFailed(!result?.prompted || result.accountEnabled !== enabled);
    } finally {
      setSaving(false);
    }
  }

  return (
    <fieldset className="min-w-0 space-y-3">
      <legend className="text-base font-semibold">{t('account.title')}</legend>
      <p className="max-w-prose text-sm leading-relaxed text-muted-foreground">
        {t('account.setup_body')}
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {choices.map(({ enabled, label, icon: Icon }) => {
          const selected = state.prompted && state.accountEnabled === enabled;
          return (
            <button
              key={label}
              type="button"
              aria-pressed={selected}
              aria-disabled={saving}
              onClick={() => void choose(enabled)}
              className="flex min-h-14 items-center gap-3 rounded-xl border border-border bg-card px-4 py-3 text-start text-sm font-medium hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring aria-pressed:border-primary aria-pressed:bg-primary/10"
            >
              <Icon aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{t(label)}</span>
              <span
                aria-hidden="true"
                className={
                  selected
                    ? 'rounded-full bg-primary p-0.5 text-primary-foreground'
                    : 'size-4 shrink-0 rounded-full border border-muted-foreground/60'
                }
              >
                {selected && <CheckIcon className="size-3" />}
              </span>
            </button>
          );
        })}
      </div>
      {failed && (
        <p role="alert" className="text-sm text-destructive">
          {t('settings.save_failed')}
        </p>
      )}
    </fieldset>
  );
}
