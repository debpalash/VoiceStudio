import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { Switch } from '@/components/ui/switch';
import { apiJson } from '@/lib/api/client';
import { SettingsRow } from './settings-layout';

interface SharingOptions {
  lan_share: boolean;
  tailscale_serve: boolean;
}

export const MCP_SHARING_KEY = ['/system/sharing/mcp'];

const ROWS = {
  lan: {
    field: 'lan_share',
    title: 'sharing.auto_enable_lan',
    description: 'sharing.auto_enable_lan_desc',
    mcpTitle: 'sharing.offer_mcp_lan',
    mcpDescription: 'sharing.offer_mcp_lan_desc',
  },
  tailscale: {
    field: 'tailscale_serve',
    title: 'sharing.auto_enable_tailscale',
    description: 'sharing.auto_enable_tailscale_desc',
    mcpTitle: 'sharing.offer_mcp_tailscale',
    mcpDescription: 'sharing.offer_mcp_tailscale_desc',
  },
} as const;

export function SharingPreferences({ kind }: { kind: keyof typeof ROWS }) {
  return (
    <>
      <SharingPreferenceRow kind={kind} option="auto-enable" />
      <SharingPreferenceRow kind={kind} option="mcp" />
    </>
  );
}

function SharingPreferenceRow({
  kind,
  option,
}: {
  kind: keyof typeof ROWS;
  option: 'auto-enable' | 'mcp';
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const row = ROWS[kind];
  const mcp = option === 'mcp';
  const key = mcp ? MCP_SHARING_KEY : ['/system/sharing/auto-enable'];
  const [path] = key;
  const id = `sharing-${kind}-${option}`;
  const title = t(mcp ? row.mcpTitle : row.title);
  const description = t(mcp ? row.mcpDescription : row.description);
  const saved = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => apiJson<SharingOptions>(path, { signal }),
  });
  const [busy, setBusy] = useState(false);

  const save = async (on: boolean) => {
    if (busy) return;
    setBusy(true);
    try {
      const updated = await apiJson<SharingOptions>(path, {
        method: 'PUT',
        body: JSON.stringify({ [row.field]: on }),
      });
      // An older read must not overwrite the saved field.
      await client.cancelQueries({ queryKey: key });
      // Only this row's field: the other row may have saved since this reply was made.
      client.setQueryData<SharingOptions>(key, (current) => ({
        ...(current ?? updated),
        [row.field]: updated[row.field],
      }));
      // This reply may be older than another save, or have cancelled a newer refresh.
      await client.invalidateQueries({ queryKey: key });
    } catch {
      toast.error(t('settings.save_failed'));
    } finally {
      setBusy(false);
    }
  };

  const descriptionId = `${id}-desc`;
  return (
    <SettingsRow id={id} title={title} description={<span id={descriptionId}>{description}</span>}>
      {saved.isError ? (
        <span className="flex items-center gap-2 text-xs text-destructive">
          <span role="alert">{t('common.error')}</span>
          <Button variant="outline" size="sm" onClick={() => void saved.refetch()}>
            {t('common.retry')}
          </Button>
        </span>
      ) : saved.data ? (
        <Switch
          aria-label={title}
          aria-describedby={descriptionId}
          checked={Boolean(saved.data[row.field])}
          disabled={busy}
          onCheckedChange={(on) => void save(on)}
        />
      ) : (
        <Spinner aria-label={t('common.loading')} />
      )}
    </SettingsRow>
  );
}
