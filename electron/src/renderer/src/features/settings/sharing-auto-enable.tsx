import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { apiJson } from '@/lib/api/client';
import { SettingsRow } from './settings-layout';

interface SharingAutoEnable {
  lan_share: boolean;
  tailscale_serve: boolean;
}

const KEY = ['sharing-auto-enable'];
const PATH = '/system/sharing/auto-enable';

const ROWS = {
  lan: {
    field: 'lan_share',
    id: 'sharing-lan-auto-enable',
    title: 'sharing.auto_enable_lan',
    description: 'sharing.auto_enable_lan_desc',
  },
  tailscale: {
    field: 'tailscale_serve',
    id: 'sharing-tailscale-auto-enable',
    title: 'sharing.auto_enable_tailscale',
    description: 'sharing.auto_enable_tailscale_desc',
  },
} as const;

/**
 * A saved choice to start a share when VoiceStudio launches. A choice that
 * could not be read says so with a retry, never showing itself as off.
 */
export function SharingAutoEnableRow({ kind }: { kind: keyof typeof ROWS }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const row = ROWS[kind];
  const saved = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => apiJson<SharingAutoEnable>(PATH, { signal }),
  });
  const [busy, setBusy] = useState(false);

  const save = async (on: boolean) => {
    if (busy) return;
    setBusy(true);
    try {
      const updated = await apiJson<SharingAutoEnable>(PATH, {
        method: 'PUT',
        body: JSON.stringify({ [row.field]: on }),
      });
      // A read still in flight predates this save; it must not overwrite it.
      await client.cancelQueries({ queryKey: KEY });
      // Only this row's field: the other row may have saved since this reply was made.
      client.setQueryData<SharingAutoEnable>(KEY, (current) => ({
        ...(current ?? updated),
        [row.field]: updated[row.field],
      }));
    } catch {
      toast.error(t('settings.save_failed'));
    } finally {
      setBusy(false);
    }
  };

  const descriptionId = `${row.id}-desc`;
  return (
    <SettingsRow
      id={row.id}
      title={t(row.title)}
      description={<span id={descriptionId}>{t(row.description)}</span>}
    >
      {saved.isError ? (
        <span className="flex items-center gap-2 text-xs text-destructive">
          <span role="alert">{t('common.error')}</span>
          <Button variant="outline" size="sm" onClick={() => void saved.refetch()}>
            {t('common.retry')}
          </Button>
        </span>
      ) : (
        <Switch
          aria-label={t(row.title)}
          aria-describedby={descriptionId}
          checked={Boolean(saved.data?.[row.field])}
          disabled={!saved.data || busy}
          onCheckedChange={(on) => void save(on)}
        />
      )}
    </SettingsRow>
  );
}
