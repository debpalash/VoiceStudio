import { useTranslation } from 'react-i18next';
import { useBackendStatus } from '@/hooks/use-backend-status';

export function AudioUploadDestination() {
  const { t } = useTranslation();
  const status = useBackendStatus();
  const web = !window.voicestudio && /^https?:$/.test(location.protocol);
  if (!status.remote && !web) return null;
  const host = URL.canParse?.(status.baseUrl) ? new URL(status.baseUrl).host : '';
  return (
    <span className="break-all text-xs text-muted-foreground">
      {t('clone.upload_audio')} →{' '}
      {status.remote ? host || t('settings.remote_backend_title') : location.host}
    </span>
  );
}
