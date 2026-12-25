import { AudioLinesIcon, WandSparklesIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';

export function CleanupSwitch({
  cleaned,
  onChange,
}: {
  cleaned: boolean;
  onChange: (cleaned: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex w-fit max-w-full flex-wrap gap-1 rounded-lg bg-muted/40 p-1">
      <Button
        type="button"
        size="xs"
        variant={cleaned ? 'ghost' : 'secondary'}
        aria-pressed={!cleaned}
        onClick={() => onChange(false)}
      >
        <AudioLinesIcon />
        {t('exportModal.original')}
      </Button>
      <Button
        type="button"
        size="xs"
        variant={cleaned ? 'secondary' : 'ghost'}
        aria-pressed={cleaned}
        onClick={() => onChange(true)}
      >
        <WandSparklesIcon />
        {t('tools.cleanup')}
      </Button>
    </div>
  );
}

export function RemoveHumSwitch({
  checked,
  onChange,
  disabled = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <label className="flex items-center gap-2 text-sm">
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} />
      {t('tools.remove_mains_hum')}
    </label>
  );
}
