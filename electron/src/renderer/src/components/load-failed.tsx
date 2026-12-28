import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';

/** What could not be loaded, with a way to ask again. */
export function LoadFailed({ message, retry }: { message?: string; retry: () => void }) {
  const { t } = useTranslation();
  return (
    <p role="alert" className="text-sm text-destructive">
      {message ?? t('common.error')}{' '}
      <Button type="button" size="sm" variant="ghost" onClick={retry}>
        {t('common.retry')}
      </Button>
    </p>
  );
}
