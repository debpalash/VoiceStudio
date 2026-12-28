import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { mock, renderSettings } from './sharing-settings-fixture';
import { ApiError } from '@/lib/api/client';

it('saves MCP access for each share independently of the startup choices', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });
  const lan = await screen.findByRole('switch', { name: 'sharing.offer_mcp_lan' });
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

it('keeps a newer Serve refresh when a delayed LAN MCP save arrives', async () => {
  renderSettings({ tailscale: { installed: true, running: true }, manualTailnetHost: true });
  const lan = await screen.findByRole('switch', { name: 'sharing.offer_mcp_lan' });
  const tailscale = await screen.findByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(lan).toBeChecked());
  expect(tailscale).not.toBeChecked();

  let releaseLan = () => {};
  let releaseRead = () => {};
  const lanReply = new Promise<void>((resolve) => (releaseLan = resolve));
  const readReply = new Promise<void>((resolve) => (releaseRead = resolve));
  const serveRefresh = vi.fn().mockReturnValueOnce(readReply);
  const api = mock.api.getMockImplementation()!;
  mock.api.mockImplementation(async (path: string, init?: RequestInit) => {
    const reply = await api(path, init);
    if (path === '/system/sharing/mcp') {
      if (init?.method === 'PUT') await lanReply;
      else if (reply.tailscale_serve) await serveRefresh();
    }
    return reply;
  });

  fireEvent.click(lan);
  fireEvent.click(screen.getByRole('button', { name: 'sharing.tailscale_enable_btn' }));
  await waitFor(() => expect(serveRefresh).toHaveBeenCalled());
  releaseLan();
  await waitFor(() => expect(lan).not.toBeChecked());
  releaseRead();
  await waitFor(() => expect(tailscale).toBeChecked());
  expect(lan).not.toBeChecked();
});

it('keeps the previous Tailscale choice and permits retry when the save fails', async () => {
  renderSettings({ tailscale: { installed: true, running: true } });
  const tailscale = await screen.findByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(tailscale).toBeEnabled());
  const error = vi.spyOn(toast, 'error');
  mock.api.mockRejectedValueOnce(new ApiError(503, 'Serve status unavailable'));
  fireEvent.click(tailscale);
  await waitFor(() => expect(error).toHaveBeenCalledWith('settings.save_failed'));
  error.mockRestore();
  expect(tailscale).not.toBeChecked();
  await waitFor(() => expect(tailscale).toBeEnabled());
  fireEvent.click(tailscale);
  await waitFor(() => expect(tailscale).toBeChecked());
});

it('keeps MCP controllable and offers retry when Serve status is unavailable', async () => {
  const tailscale = vi
    .fn()
    .mockRejectedValueOnce(new ApiError(503, 'Serve status unavailable'))
    .mockResolvedValue({ installed: true, running: true });
  renderSettings({ tailscale, tailscaleMcp: true });
  await screen.findByRole('alert');
  expect(screen.queryByText('sharing.tailscale_absent')).not.toBeInTheDocument();
  expect(screen.queryByText('sharing.tailscale_install')).not.toBeInTheDocument();

  const mcp = screen.getByRole('switch', { name: 'sharing.offer_mcp_tailscale' });
  await waitFor(() => expect(mcp).toBeChecked());
  fireEvent.click(mcp);
  await waitFor(() => expect(mcp).not.toBeChecked());
  fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
  expect(await screen.findByText('sharing.tailscale_running')).toBeInTheDocument();
  expect(tailscale).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('switch', { name: 'sharing.offer_mcp_tailscale' })).not.toBeChecked();
});
