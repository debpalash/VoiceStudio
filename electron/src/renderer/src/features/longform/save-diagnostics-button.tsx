import { useState } from 'react';
import { DownloadIcon, LoaderCircleIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { getBridge } from '@/components/bridge';
import { Button } from '@/components/ui/button';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { apiJson, describeError } from '@/lib/api/client';

/**
 * Saves the redacted diagnostic bundle from where a render stalled or failed.
 * The backend writes the file and returns its path, so the button only appears
 * when that backend runs on this computer: not on the web or a remote backend.
 */
export function SaveDiagnosticsButton() {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const { remote } = useBackendStatus();
  const bridge = getBridge();
  if (!bridge || remote) return null;
  const save = async () => {
    setSaving(true);
    try {
      const bundle = await apiJson<{ path: string; filename: string }>(
        '/system/diagnostic-bundle?network=false',
        { method: 'POST' },
      );
      toast.success(t('about.bundle_saved', { filename: bundle.filename }));
      await bridge.files.revealPath(bundle.path);
    } catch (cause) {
      toast.error(t('common.error'), { description: describeError(cause) });
    } finally {
      setSaving(false);
    }
  };
  return (
    <Button type="button" size="sm" variant="outline" disabled={saving} onClick={() => void save()}>
      {saving ? (
        <LoaderCircleIcon className="animate-spin motion-reduce:animate-none" />
      ) : (
        <DownloadIcon />
      )}
      {t('about.save_bundle')}
    </Button>
  );
}
