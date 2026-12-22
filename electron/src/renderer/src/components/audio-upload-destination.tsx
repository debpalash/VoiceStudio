import { useTranslation } from 'react-i18next';
import { absoluteApiBase } from '@/lib/api/client';
import { useBackendStatus } from '@/hooks/use-backend-status';

export function AudioUploadDestination() {
  const { t } = useTranslation();
  const status = useBackendStatus();
  const web = __WEB_DEPLOYMENT__ || (!window.voicestudio && /^https?:$/.test(location.protocol));
  if (!status.remote && !web) return null;
  let host = '';
  try {
    host = new URL(status.remote ? status.baseUrl : absoluteApiBase()).host;
  } catch {
    // Never expose a malformed URL that may include credentials.
  }
  return (
    <span className="break-all text-xs text-muted-foreground">
      {t('clone.upload_audio')} → {host || t('settings.remote_backend_title')}
    </span>
  );
}
