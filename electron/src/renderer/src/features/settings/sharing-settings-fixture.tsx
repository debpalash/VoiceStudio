import { cleanup, render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, vi, type Mock } from 'vitest';

const mock: { api: Mock; qr: Mock<() => Promise<string>>; openExternal: Mock } = vi.hoisted(() => ({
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

export function renderSettings(
  overrides: {
    tailscale?: object | (() => Promise<object>);
    tailscaleMcp?: boolean;
    uiPort?: number | null;
    check?: object;
    autoEnableFailures?: number;
    failMcpRead?: boolean;
    manualTailnetHost?: boolean;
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
  let mcpState = { lan_share: true, tailscale_serve: overrides.tailscaleMcp ?? false };
  let autoEnableFailures = overrides.autoEnableFailures ?? 0;
  let failMcpRead = overrides.failMcpRead;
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
      if (typeof overrides.tailscale === 'function') return overrides.tailscale();
      return Promise.resolve(overrides.tailscale ?? { installed: false, running: false });
    }
    if (path === '/system/sharing/mcp') {
      if (!init?.method && failMcpRead) {
        failMcpRead = false;
        return Promise.reject(new Error('offline'));
      }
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
    if (path === '/system/tailscale/disable' && init?.method === 'POST') {
      if (overrides.manualTailnetHost) mcpState = { ...mcpState, tailscale_serve: false };
      return Promise.resolve({ ok: true });
    }
    if (path === '/system/tailscale/enable' && init?.method === 'POST') {
      if (overrides.manualTailnetHost) mcpState = { ...mcpState, tailscale_serve: true };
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

export { mock };
