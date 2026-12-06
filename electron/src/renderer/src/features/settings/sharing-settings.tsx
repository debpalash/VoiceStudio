import QRCode from 'qrcode';
import {
  CheckIcon,
  CopyIcon,
  ExternalLinkIcon,
  Globe2Icon,
  LoaderCircleIcon,
  RefreshCwIcon,
  ShieldCheckIcon,
  TriangleAlertIcon,
  WifiIcon,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { getBridge } from '@/components/bridge';
import { apiJson, describeError } from '@/lib/api/client';
import { SettingsRow, SettingsSection } from './settings-layout';
import { McpBindingsSettings } from './mcp-bindings-settings';
import { RemoteBackendSettings } from './remote-backend-settings';
import { SharingPorts } from './sharing-ports';

interface NetworkState {
  enabled: boolean;
  share_port: number | null;
  pin: string | null;
  lan_addresses: string[];
}

interface NetworkCheck {
  enabled: boolean;
  bind_host: string | null;
  share_port: number | null;
  addresses: { address: string; listening: boolean }[];
}

interface TailscaleStatus {
  installed: boolean;
  running: boolean;
  serve_url?: string;
}

interface TailscaleResult {
  ok: boolean;
  url?: string;
  note?: string;
  error?: string;
}

const TAILSCALE_DOWNLOAD_URL = 'https://tailscale.com/download';

function post<T>(path: string, body?: unknown): Promise<T> {
  return apiJson<T>(path, {
    method: 'POST',
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

interface AutoShare {
  lan: boolean;
  tailscale: boolean;
}

// Opt-in, default off: the backend stays loopback-only unless a toggle is on.
// Saves are optimistic and per field, so an out-of-order response for one
// switch never restores a stale value for the other.
function AutoShareRow({ field }: { field: keyof AutoShare }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ['auto-share'],
    queryFn: ({ signal }) => apiJson<AutoShare>('/api/settings/sharing/auto', { signal }),
  });
  const [busy, setBusy] = useState(false);
  const label = field === 'lan' ? t('sharing.auto_lan') : t('sharing.auto_tailscale');
  const help = field === 'lan' ? t('sharing.auto_lan_help') : t('sharing.auto_tailscale_help');
  const setField = (value: boolean) =>
    client.setQueryData<AutoShare>(['auto-share'], (current) =>
      current ? { ...current, [field]: value } : current,
    );
  return (
    <>
      <SettingsRow
        id={`sharing-auto-${field}`}
        title={label}
        descriptionOnDemand
        description={help}
      >
        <Switch
          aria-label={label}
          checked={query.data?.[field] === true}
          disabled={busy || !query.data}
          onCheckedChange={(value) => {
            const previous = query.data?.[field] === true;
            setBusy(true);
            void client.cancelQueries({ queryKey: ['auto-share'] });
            setField(value);
            apiJson<AutoShare>('/api/settings/sharing/auto', {
              method: 'PUT',
              body: JSON.stringify({ [field]: value }),
            })
              .then(() => client.invalidateQueries({ queryKey: ['auto-share'] }))
              .catch((error) => {
                setField(previous);
                toast.error(describeError(error));
              })
              .finally(() => setBusy(false));
          }}
        />
      </SettingsRow>
      {query.isError && (
        <p role="alert" className="px-4 py-3 text-sm text-destructive">
          {t('common.error')}
        </p>
      )}
    </>
  );
}

function ExternalAction({ url, label }: { url: string; label: string }) {
  return (
    <Button
      type="button"
      size="icon-sm"
      variant="ghost"
      aria-label={label}
      title={label}
      onClick={() => {
        const bridge = getBridge();
        if (bridge) {
          try {
            void Promise.resolve(bridge.files.openExternal(url)).catch((error) =>
              toast.error(describeError(error)),
            );
          } catch (error) {
            toast.error(describeError(error));
          }
        } else window.open(url, '_blank', 'noopener,noreferrer');
      }}
    >
      <ExternalLinkIcon aria-hidden="true" />
    </Button>
  );
}

export function SharingSettings() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const network = useQuery({
    queryKey: ['network-share'],
    queryFn: ({ signal }) => apiJson<NetworkState>('/system/network/state', { signal }),
  });
  const check = useQuery({
    queryKey: ['network-share-check'],
    queryFn: ({ signal }) => apiJson<NetworkCheck>('/system/network/check', { signal }),
    enabled: network.data?.enabled === true,
  });
  const tailscale = useQuery({
    queryKey: ['tailscale-status'],
    queryFn: ({ signal }) => apiJson<TailscaleStatus>('/system/tailscale/status', { signal }),
  });
  const [confirming, setConfirming] = useState(false);
  const [networkBusy, setNetworkBusy] = useState(false);
  const [networkError, setNetworkError] = useState('');
  const [tailscaleBusy, setTailscaleBusy] = useState(false);
  const [tailscaleError, setTailscaleError] = useState('');
  const [enabledUrl, setTailscaleUrl] = useState('');
  // An address already served (for example auto-enabled at startup) comes from the status.
  const tailscaleUrl = enabledUrl || tailscale.data?.serve_url || '';
  const [tailscaleNote, setTailscaleNote] = useState('');
  const [qrCodes, setQrCodes] = useState<Record<string, string>>({});

  useEffect(() => {
    const state = network.data;
    if (!state?.enabled || !state.pin || !state.share_port) {
      setQrCodes({});
      return;
    }
    let active = true;
    void Promise.all(
      state.lan_addresses.map(
        async (address) =>
          [
            address,
            await QRCode.toDataURL(`http://${address}:${state.share_port}/?pin=${state.pin}`),
          ] as const,
      ),
    )
      .then((entries) => {
        if (active) setQrCodes(Object.fromEntries(entries));
      })
      .catch(() => {
        if (active) setQrCodes({});
      });
    return () => {
      active = false;
    };
  }, [network.data]);

  // The self-check re-reads this machine's addresses; a network change since
  // sharing started (new Wi-Fi, VPN) replaces the stale URLs and QR codes.
  useEffect(() => {
    if (!check.data?.enabled) return;
    const fresh = check.data.addresses.map((entry) => entry.address);
    client.setQueryData<NetworkState>(['network-share'], (current) =>
      current?.enabled && current.lan_addresses.join() !== fresh.join()
        ? { ...current, lan_addresses: fresh }
        : current,
    );
  }, [check.data, client]);

  const setNetworkState = (state: NetworkState) => {
    client.setQueryData(['network-share'], state);
    client.removeQueries({ queryKey: ['network-share-check'] });
    setConfirming(false);
  };

  const enableNetwork = async () => {
    if (networkBusy) return;
    setNetworkBusy(true);
    setNetworkError('');
    try {
      setNetworkState(await post<NetworkState>('/system/network/enable'));
    } catch (error) {
      setNetworkError(describeError(error));
    } finally {
      setNetworkBusy(false);
    }
  };

  const disableNetwork = async () => {
    if (networkBusy) return;
    setNetworkBusy(true);
    setNetworkError('');
    try {
      await post('/system/network/disable');
      setNetworkState({ enabled: false, share_port: null, pin: null, lan_addresses: [] });
    } catch (error) {
      setNetworkError(describeError(error));
    } finally {
      setNetworkBusy(false);
    }
  };

  const enableTailscale = async () => {
    if (tailscaleBusy) return;
    setTailscaleBusy(true);
    setTailscaleError('');
    try {
      const result = await post<TailscaleResult>('/system/tailscale/enable');
      if (!result.ok) throw new Error(result.error || t('sharing.tailscale_enable_failed'));
      setTailscaleUrl(result.url || '');
      setTailscaleNote(result.note || '');
      await tailscale.refetch();
    } catch (error) {
      setTailscaleError(describeError(error));
    } finally {
      setTailscaleBusy(false);
    }
  };

  const disableTailscale = async () => {
    if (tailscaleBusy) return;
    setTailscaleBusy(true);
    setTailscaleError('');
    try {
      const result = await post<TailscaleResult>('/system/tailscale/disable');
      if (result?.ok === false)
        throw new Error(result.error || t('sharing.tailscale_disable_failed'));
      setTailscaleUrl('');
      setTailscaleNote('');
      client.setQueryData<TailscaleStatus>(['tailscale-status'], (current) =>
        current ? { ...current, serve_url: undefined } : current,
      );
      await tailscale.refetch();
    } catch (error) {
      setTailscaleError(describeError(error));
    } finally {
      setTailscaleBusy(false);
    }
  };

  const copyLink = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      toast.success(t('network.copied'));
    } catch (error) {
      setNetworkError(describeError(error));
    }
  };

  const state = network.data;
  return (
    <>
      <SettingsSection icon={WifiIcon} title={t('sharing.title')}>
        <SettingsRow
          id="sharing-lan"
          title={t('sharing.local_network')}
          description={t('sharing.local_help')}
        >
          {state?.enabled ? (
            <>
              <Badge variant="outline" className="text-emerald-500">
                <CheckIcon aria-hidden="true" />
                {t('network.network')}
              </Badge>
              <Button variant="outline" size="sm" disabled={networkBusy} onClick={disableNetwork}>
                {networkBusy ? t('network.switching') : t('network.stop_sharing')}
              </Button>
            </>
          ) : confirming ? (
            <div className="max-w-md space-y-2 text-left">
              <p className="text-xs leading-relaxed text-muted-foreground">
                {t('network.share_confirm_hint')}
              </p>
              <div className="flex justify-end gap-2">
                <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                  {t('common.cancel')}
                </Button>
                <Button size="sm" disabled={networkBusy} onClick={enableNetwork}>
                  {networkBusy ? t('network.enabling') : t('network.enable')}
                </Button>
              </div>
            </div>
          ) : (
            <Button size="sm" disabled={network.isPending} onClick={() => setConfirming(true)}>
              <WifiIcon aria-hidden="true" />
              {t('network.share_on_network')}
            </Button>
          )}
        </SettingsRow>
        <AutoShareRow field="lan" />
        {state?.enabled && (
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-2 p-3.5">
            {state.lan_addresses.length === 0 && (
              <p className="text-sm text-muted-foreground">{t('network.no_interface')}</p>
            )}
            {state.lan_addresses.map((address) => {
              const url = `http://${address}:${state.share_port}/?pin=${state.pin}`;
              return (
                <article
                  key={address}
                  className="rounded-xl border border-border/60 bg-background/40 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <code className="min-w-0 truncate text-xs">
                      {address}:{state.share_port}
                    </code>
                    <div className="flex shrink-0">
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label={t('network.copy_link')}
                        title={t('network.copy_link')}
                        onClick={() => void copyLink(url)}
                      >
                        <CopyIcon aria-hidden="true" />
                      </Button>
                      <ExternalAction url={url} label={t('network.open_in_browser')} />
                    </div>
                  </div>
                  {qrCodes[address] && (
                    <img
                      src={qrCodes[address]}
                      alt={t('network.qr_alt', { ip: address })}
                      className="mx-auto mt-3 size-28 rounded-lg bg-white p-1"
                    />
                  )}
                </article>
              );
            })}
            {state.pin && (
              <div className="flex min-h-28 flex-col items-center justify-center rounded-xl border border-border/60 bg-primary/5 p-3 text-center">
                <ShieldCheckIcon aria-hidden="true" className="mb-2 size-5 text-primary" />
                <span className="text-xs text-muted-foreground">{t('network.pin')}</span>
                <strong className="font-mono text-xl tracking-[0.18em]">{state.pin}</strong>
              </div>
            )}
          </div>
        )}
        {state?.enabled && (
          <div
            data-testid="sharing-self-check"
            className="space-y-2 border-t border-border/60 px-4 py-3 text-xs text-muted-foreground"
          >
            <div className="flex items-center justify-between gap-2">
              <span>
                {check.data?.enabled
                  ? t('network.listening_on', {
                      host: check.data.bind_host,
                      port: check.data.share_port,
                    })
                  : t('network.self_check')}
              </span>
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                aria-label={t('network.recheck')}
                title={t('network.recheck')}
                disabled={check.isFetching}
                onClick={() => void check.refetch()}
              >
                {check.isFetching ? (
                  <LoaderCircleIcon aria-hidden="true" className="animate-spin" />
                ) : (
                  <RefreshCwIcon aria-hidden="true" />
                )}
              </Button>
            </div>
            {check.data?.enabled && (
              <ul className="flex flex-wrap gap-x-4 gap-y-1">
                {check.data.addresses.map((entry) => (
                  <li key={entry.address} className="flex items-center gap-1">
                    {entry.listening ? (
                      <CheckIcon aria-hidden="true" className="size-3.5 text-emerald-500" />
                    ) : (
                      <TriangleAlertIcon aria-hidden="true" className="size-3.5 text-amber-500" />
                    )}
                    <code>{entry.address}</code>
                    <span className="sr-only">
                      {entry.listening ? t('network.address_ok') : t('network.address_down')}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <p>{t('network.firewall_hint')}</p>
          </div>
        )}
        {(network.isError || networkError) && (
          <p role="alert" className="px-4 py-3 text-sm text-destructive">
            {networkError || t('common.error')}
          </p>
        )}
      </SettingsSection>

      <SharingPorts sharing={Boolean(state?.enabled)} />

      <SettingsSection icon={Globe2Icon} title={t('sharing.tailscale_title')}>
        <SettingsRow
          id="sharing-tailscale"
          title={
            tailscale.data?.installed
              ? tailscale.data.running
                ? t('sharing.tailscale_running')
                : t('sharing.tailscale_not_logged_in')
              : t('sharing.tailscale_absent')
          }
          description={t('sharing.help')}
        >
          {tailscale.isPending ? (
            <LoaderCircleIcon
              className="size-4 animate-spin text-muted-foreground"
              aria-label={t('common.loading')}
            />
          ) : tailscale.data?.installed ? (
            tailscaleUrl ? (
              <Button
                variant="outline"
                size="sm"
                disabled={tailscaleBusy}
                onClick={disableTailscale}
              >
                {t('sharing.tailscale_disable_btn')}
              </Button>
            ) : (
              <Button size="sm" disabled={tailscaleBusy} onClick={enableTailscale}>
                {t('sharing.tailscale_enable_btn')}
              </Button>
            )
          ) : (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                const bridge = getBridge();
                if (bridge)
                  void bridge.files
                    .openExternal(TAILSCALE_DOWNLOAD_URL)
                    .catch((error) => toast.error(describeError(error)));
                else window.open(TAILSCALE_DOWNLOAD_URL, '_blank', 'noopener,noreferrer');
              }}
            >
              <ExternalLinkIcon aria-hidden="true" />
              {t('sharing.tailscale_install')}
            </Button>
          )}
        </SettingsRow>
        <AutoShareRow field="tailscale" />
        {tailscaleUrl && (
          <div className="flex flex-wrap items-center gap-2 px-4 py-3">
            <code className="min-w-0 flex-1 break-all rounded-md bg-muted px-2 py-1 text-xs">
              {tailscaleUrl}
            </code>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              aria-label={t('sharing.tailscale_copy')}
              onClick={() => void copyLink(tailscaleUrl)}
            >
              <CopyIcon aria-hidden="true" />
            </Button>
            <ExternalAction url={tailscaleUrl} label={t('sharing.tailscale_open')} />
            {tailscaleNote && (
              <p className="w-full text-xs text-muted-foreground">{tailscaleNote}</p>
            )}
          </div>
        )}
        {(tailscale.isError || tailscaleError) && (
          <p role="alert" className="px-4 py-3 text-sm text-destructive">
            {tailscaleError || t('common.error')}
          </p>
        )}
      </SettingsSection>
      <RemoteBackendSettings />
      <McpBindingsSettings />
    </>
  );
}
