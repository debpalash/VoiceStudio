import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  api: vi.fn(),
  qr: vi.fn(() => Promise.resolve('data:image/png;base64,qr')),
  openExternal: vi.fn(),
}));

vi.mock('@/lib/api/client', async (load) => {
  const actual = await load<typeof import('@/lib/api/client')>();
  return { ...actual, apiJson: mock.api };
});
vi.mock('@/components/bridge', () => ({
  getBridge: () => ({ files: { openExternal: mock.openExternal } }),
}));
vi.mock('qrcode', () => ({ default: { toDataURL: mock.qr } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

import { SharingSettings } from './sharing-settings';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderSettings(
  overrides: {
    tailscale?: object;
    uiPort?: number | null;
    check?: object;
    autoEnableFailures?: number;
    /** Holds the second read of the startup choices until the test releases it. */
    slowRead?: Promise<void>;
    /** Holds the reply to the first startup-choice save until the test releases it. */
    slowFirstSave?: Promise<void>;
  } = {},
) {
  let state: {
    enabled: boolean;
    share_port: number | null;
    pin: string | null;
    lan_addresses: string[];
  } = { enabled: false, share_port: null, pin: null, lan_addresses: [] };
  let autoEnableState = { lan_share: false, tailscale_serve: false };
  let mcpState = { lan_share: true, tailscale_serve: false };
  let autoEnableFailures = overrides.autoEnableFailures ?? 0;
  let reads = 0;
  let saves = 0;
  mock.api.mockImplementation((path: string, init?: RequestInit) => {
    if (path === '/system/network/state') return Promise.resolve(state);
    if (path === '/system/info') {
      return Promise.resolve({
        backend_port: 3900,
        ui_port: overrides.uiPort === undefined ? 3902 : overrides.uiPort,
        share_port_base: 3901,
      });
    }
    if (path === '/system/network/check') return Promise.resolve(overrides.check ?? {});
    if (path === '/system/tailscale/status') {
      return Promise.resolve(overrides.tailscale ?? { installed: false, running: false });
    }
    if (path === '/system/sharing/mcp') {
      if (init?.method === 'PUT') {
        mcpState = { ...mcpState, ...JSON.parse(String(init.body)) };
      }
      return Promise.resolve(mcpState);
    }
    if (path === '/system/sharing/auto-enable') {
      if (!init?.method && ++reads === 2 && overrides.slowRead) {
        const before = { ...autoEnableState };
        return overrides.slowRead.then(() => before);
      }
      if (!init?.method && autoEnableFailures > 0) {
        autoEnableFailures -= 1;
        return Promise.reject(new Error('offline'));
      }
      if (init?.method === 'PUT') {
        const patch = JSON.parse(String(init.body ?? '{}')) as Partial<{
          lan_share: boolean;
          tailscale_serve: boolean;
        }>;
        autoEnableState = { ...autoEnableState, ...patch };
        const reply = { ...autoEnableState };
        if (++saves === 1 && overrides.slowFirstSave) {
          return overrides.slowFirstSave.then(() => reply);
        }
        return Promise.resolve(reply);
      }
      return Promise.resolve(autoEnableState);
    }
    if (path === '/system/network/enable' && init?.method === 'POST') {
      state = {
        enabled: true,
        share_port: 3901,
        pin: '123456',
        lan_addresses: ['192.168.1.4'],
      };
      return Promise.resolve(state);
    }
    if (path === '/system/network/disable' && init?.method === 'POST') {
      state = { enabled: false, share_port: null, pin: null, lan_addresses: [] };
      return Promise.resolve(state);
    }
    if (path === '/system/tailscale/enable' && init?.method === 'POST') {
      return Promise.resolve({ ok: true, url: 'https://studio.tailnet.ts.net', note: 'Private' });
    }
    return Promise.resolve({});
  });
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SharingSettings />
    </QueryClientProvider>,
  );
}

it('saves MCP access for each share independently of the startup choices', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });
  const lan = screen.getByRole('switch', { name: 'sharing.offer_mcp_lan' });
  const tailscale = await screen.findByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(lan).toBeChecked());
  expect(tailscale).not.toBeChecked();
  fireEvent.click(lan);
  fireEvent.click(tailscale);
  await waitFor(() => expect(lan).not.toBeChecked());
  await waitFor(() => expect(tailscale).toBeChecked());
  expect(mock.api).toHaveBeenCalledWith('/system/sharing/mcp', {
    method: 'PUT',
    body: JSON.stringify({ lan_share: false }),
  });
  expect(mock.api).toHaveBeenCalledWith('/system/sharing/mcp', {
    method: 'PUT',
    body: JSON.stringify({ tailscale_serve: true }),
  });
  expect(screen.getByRole('switch', { name: 'sharing.auto_enable_lan' })).not.toBeChecked();
  expect(screen.getByRole('switch', { name: 'sharing.auto_enable_tailscale' })).not.toBeChecked();
});

it('confirms LAN exposure, shows its PIN/QR, and stops the listener', async () => {
  renderSettings();

  const share = await screen.findByRole('button', { name: 'network.share_on_network' });
  await waitFor(() => expect(share).toBeEnabled());
  fireEvent.click(share);
  expect(screen.getByText('network.share_confirm_hint')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'network.enable' }));

  expect(await screen.findByText('192.168.1.4:3901')).toBeInTheDocument();
  expect(screen.getByText('123456')).toBeInTheDocument();
  expect(await screen.findByRole('img', { name: 'network.qr_alt' })).toHaveAttribute(
    'src',
    'data:image/png;base64,qr',
  );
  expect(mock.qr).toHaveBeenCalledWith('http://192.168.1.4:3901/?pin=123456');

  fireEvent.click(screen.getByRole('button', { name: 'network.stop_sharing' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/system/network/disable', { method: 'POST' }),
  );
  expect(await screen.findByRole('button', { name: 'network.share_on_network' })).toBeEnabled();
});

it('self-checks the share listener and follows a changed network address', async () => {
  renderSettings({
    check: {
      enabled: true,
      bind_host: '0.0.0.0',
      share_port: 3901,
      addresses: [
        { address: '10.0.0.7', listening: true },
        { address: '172.17.0.1', listening: false },
      ],
    },
  });
  const share = await screen.findByRole('button', { name: 'network.share_on_network' });
  await waitFor(() => expect(share).toBeEnabled());
  expect(screen.queryByTestId('sharing-self-check')).not.toBeInTheDocument();
  fireEvent.click(share);
  fireEvent.click(screen.getByRole('button', { name: 'network.enable' }));

  const panel = await screen.findByTestId('sharing-self-check');
  expect(await screen.findByText('network.listening_on')).toBeInTheDocument();
  expect(panel).toHaveTextContent('network.firewall_hint');
  expect(panel).toHaveTextContent('network.address_ok');
  expect(panel).toHaveTextContent('network.address_down');
  // The fresh address list replaces the one captured when sharing started.
  expect(await screen.findByText('10.0.0.7:3901')).toBeInTheDocument();
  expect(screen.queryByText('192.168.1.4:3901')).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'network.recheck' }));
  await waitFor(() =>
    expect(mock.api.mock.calls.filter(([path]) => path === '/system/network/check')).toHaveLength(
      2,
    ),
  );
});

it('saves the share port and exposes explicit Tailscale controls', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });

  const port = await screen.findByRole('spinbutton', { name: 'sharing.lan_share_port' });
  expect(port).toHaveValue(3901);
  // Nothing to save until the port actually changes.
  expect(screen.getByRole('button', { name: 'common.save' })).toBeDisabled();
  fireEvent.change(port, { target: { value: '4101' } });
  expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/system/set-env', {
      method: 'POST',
      body: JSON.stringify({ key: 'OMNIVOICE_SHARE_PORT', value: '4101' }),
    }),
  );

  fireEvent.click(screen.getByRole('button', { name: 'sharing.tailscale_enable_btn' }));
  expect(await screen.findByText('https://studio.tailnet.ts.net')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'sharing.tailscale_open' }));
  expect(mock.openExternal).toHaveBeenCalledWith('https://studio.tailnet.ts.net');
});

it('shows the dev UI port and hides it for the packaged app', async () => {
  renderSettings();
  expect(await screen.findByText('3902')).toBeInTheDocument();
  expect(screen.getByText('sharing.ui_port')).toBeInTheDocument();
  cleanup();

  renderSettings({ uiPort: null });
  expect(await screen.findByText('sharing.backend_port')).toBeInTheDocument();
  expect(screen.queryByText('sharing.ui_port')).not.toBeInTheDocument();
});

it('persists auto-enable switches for LAN sharing and Tailscale serve', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });

  const lanSwitch = await screen.findByRole('switch', { name: 'sharing.auto_enable_lan' });
  const tsSwitch = await screen.findByRole('switch', { name: 'sharing.auto_enable_tailscale' });
  await waitFor(() => expect(lanSwitch).toBeEnabled());
  expect(lanSwitch).not.toBeChecked();
  expect(tsSwitch).not.toBeChecked();

  fireEvent.click(lanSwitch);
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/system/sharing/auto-enable', {
      method: 'PUT',
      body: JSON.stringify({ lan_share: true }),
    }),
  );
  await waitFor(() => expect(lanSwitch).toBeChecked());

  fireEvent.click(tsSwitch);
  await waitFor(() =>
    expect(mock.api).toHaveBeenCalledWith('/system/sharing/auto-enable', {
      method: 'PUT',
      body: JSON.stringify({ tailscale_serve: true }),
    }),
  );
  await waitFor(() => expect(tsSwitch).toBeChecked());
});

it('shows a Tailscale share started at launch with its link and Disable', async () => {
  renderSettings({
    tailscale: { installed: true, running: true, serving_url: 'http://studio.tailnet.ts.net' },
  });
  expect(await screen.findByText('http://studio.tailnet.ts.net')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'sharing.tailscale_disable_btn' })).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'sharing.tailscale_enable_btn' }),
  ).not.toBeInTheDocument();
});

it('says when the startup choices cannot be read and offers a retry', async () => {
  // Both rows' reads fail (the Tailscale row mounts later and reads again).
  renderSettings({ tailscale: { installed: true, running: true }, autoEnableFailures: 2 });
  // A failed read never shows the saved choice as off.
  expect(await screen.findAllByRole('alert')).not.toHaveLength(0);
  expect(screen.queryByRole('switch', { name: 'sharing.auto_enable_lan' })).not.toBeInTheDocument();
  fireEvent.click(screen.getAllByRole('button', { name: 'common.retry' })[0]);
  const lan = await screen.findByRole('switch', { name: 'sharing.auto_enable_lan' });
  expect(lan).toHaveAccessibleDescription('sharing.auto_enable_lan_desc');
  expect(
    screen.getByRole('switch', { name: 'sharing.auto_enable_tailscale' }),
  ).toHaveAccessibleDescription('sharing.auto_enable_tailscale_desc');
});

it('keeps a saved startup choice when an older read lands after it', async () => {
  let release = () => {};
  const slowRead = new Promise<void>((resolve) => (release = resolve));
  renderSettings({ slowRead });
  const lan = await screen.findByRole('switch', { name: 'sharing.auto_enable_lan' });
  await waitFor(() => expect(lan).toBeEnabled());
  // A refresh starts (the window regains focus) and is still reading when the user saves.
  window.dispatchEvent(new Event('visibilitychange'));
  await waitFor(() =>
    expect(
      mock.api.mock.calls.filter(
        ([path, init]) => path === '/system/sharing/auto-enable' && !init?.method,
      ),
    ).toHaveLength(2),
  );
  fireEvent.click(lan);
  await waitFor(() => expect(lan).toHaveAttribute('aria-checked', 'true'));
  release();
  await slowRead;
  // Let the stale read land and render.
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(lan).toHaveAttribute('aria-checked', 'true');
});

it('keeps both startup choices when their saves reply out of order', async () => {
  let release = () => {};
  const slowFirstSave = new Promise<void>((resolve) => (release = resolve));
  renderSettings({ tailscale: { installed: true, running: true }, slowFirstSave });
  const lan = await screen.findByRole('switch', { name: 'sharing.auto_enable_lan' });
  const ts = await screen.findByRole('switch', { name: 'sharing.auto_enable_tailscale' });
  await waitFor(() => expect(ts).toBeEnabled());
  fireEvent.click(lan); // its reply, made before Tailscale's save, arrives last
  fireEvent.click(ts);
  await waitFor(() => expect(ts).toHaveAttribute('aria-checked', 'true'));
  release();
  await slowFirstSave;
  // Let the late LAN reply land and render.
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(lan).toHaveAttribute('aria-checked', 'true');
  expect(ts).toHaveAttribute('aria-checked', 'true');
});
