import { useId, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { InfoIcon, type LucideIcon } from 'lucide-react';
import { Button } from './ui/button';
import { Switch } from './ui/switch';

export function SetupPrivacyRow({
  title,
  icon: Icon,
  summary,
  details,
  checked,
  confirmLabel,
  declineLabel,
  disabled,
  onChange,
  children,
  testId,
}: {
  title: string;
  icon: LucideIcon;
  summary: string;
  details: string;
  checked: boolean;
  confirmLabel?: string;
  declineLabel: string;
  disabled?: boolean;
  onChange: (enabled: boolean) => void;
  children?: ReactNode;
  testId: string;
}) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <section
      data-testid={testId}
      className="grid grid-cols-[auto_minmax(0,1fr)_auto_auto] content-start items-center gap-x-1.5 px-3.5 py-3"
    >
      <Icon className="col-start-1 row-start-1 size-4 text-muted-foreground" aria-hidden="true" />
      <label htmlFor={id} className="col-start-2 row-start-1 cursor-pointer text-sm font-medium">
        {title}
      </label>
      <details className="contents">
        <summary
          aria-label={title + ' · ' + t('common.more_info')}
          title={t('common.more_info')}
          className="col-start-3 row-start-1 grid size-7 cursor-pointer list-none place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:outline-ring"
        >
          <InfoIcon className="size-3.5" aria-hidden="true" />
        </summary>
        <p className="order-last col-span-full pt-1.5 text-xs leading-relaxed text-muted-foreground">
          {details}
        </p>
      </details>
      <Switch
        id={id}
        aria-label={title}
        aria-describedby={id + '-summary'}
        className="col-start-4 row-start-1"
        size="sm"
        checked={checked}
        disabled={disabled}
        onCheckedChange={onChange}
      />
      <span className="sr-only" id={id + '-summary'}>
        {summary}
      </span>
      {confirmLabel && (
        <div className="col-span-full flex flex-wrap items-center gap-2 pt-1 text-xs text-muted-foreground">
          <span className="me-auto">{summary}</span>
          {[{ label: confirmLabel, enabled: true }, { label: declineLabel, enabled: false }].map(({ label, enabled }) => (
            <Button
              key={label}
              size="sm"
              variant="outline"
              className="h-auto min-h-7 whitespace-normal"
              disabled={disabled}
              onClick={() => onChange(enabled)}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      {children && <div className="order-last col-span-full">{children}</div>}
    </section>
  );
}
