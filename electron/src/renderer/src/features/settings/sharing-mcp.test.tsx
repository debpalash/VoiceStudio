import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';
import { mock, renderSettings } from './sharing-settings-fixture';

it('saves MCP access for each share independently of the startup choices', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });
  const lan = screen.getByRole('switch', { name: 'sharing.offer_mcp_lan' });
  const tailscale = await screen.findByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(lan).toBeChecked());
  expect(tailscale).not.toBeChecked();
  expect(lan).toHaveAccessibleDescription('sharing.offer_mcp_lan_desc');
  expect(tailscale).toHaveAccessibleDescription('sharing.offer_mcp_tailscale_desc');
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

it('retries a failed MCP read without disabling the startup choice', async () => {
  renderSettings({ failMcpRead: true });
  const retry = await screen.findByRole('button', { name: 'common.retry' });
  expect(screen.queryByRole('switch', { name: 'sharing.offer_mcp_lan' })).not.toBeInTheDocument();
  expect(screen.getByRole('switch', { name: 'sharing.auto_enable_lan' })).toBeEnabled();
  fireEvent.click(retry);
  const lan = await screen.findByRole('switch', { name: 'sharing.offer_mcp_lan' });
  await waitFor(() => expect(lan).toBeChecked());
});

it('refreshes MCP access when Serve starts and stops with a manually allowed host', async () => {
  renderSettings({ tailscale: { installed: true, running: true }, manualTailnetHost: true });
  const mcp = await screen.findByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(mcp).toBeEnabled());
  expect(mcp).not.toBeChecked();

  fireEvent.click(screen.getByRole('button', { name: 'sharing.tailscale_enable_btn' }));
  await waitFor(() => expect(mcp).toBeChecked());

  const stop = screen.getByRole('button', { name: 'sharing.tailscale_disable_btn' });
  await waitFor(() => expect(stop).toBeEnabled());
  fireEvent.click(stop);
  await waitFor(() => expect(mcp).not.toBeChecked());
});
