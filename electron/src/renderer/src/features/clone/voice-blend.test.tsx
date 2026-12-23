import { beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@/i18n';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { VoiceBlend } from './voice-blend';
import {
  cloneSettingsStore,
  DEFAULT_CLONE_SETTINGS,
  patchCloneSettings,
} from '@/lib/store/clone-settings';

vi.mock('@/hooks/use-profiles', () => ({
  useProfiles: () => ({
    data: [
      { id: 'a', name: 'Voice A', kind: 'clone', ref_audio_path: 'a.wav' },
      { id: 'b', name: 'Voice B', kind: 'clone', ref_audio_path: 'b.wav' },
      { id: 'c', name: 'No clip', kind: 'design' },
    ],
  }),
}));

beforeEach(() =>
  cloneSettingsStore.setState(() => ({ ...DEFAULT_CLONE_SETTINGS, selectedProfileId: 'a' })),
);

it('offers only a distinct saved voice with a recording and clears blending independently', async () => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VoiceBlend disabled={false} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Blend voices' }));
  const secondary = await screen.findByText('Voice B');
  expect(screen.queryByText('Voice A')).not.toBeInTheDocument();
  expect(screen.queryByText('No clip')).not.toBeInTheDocument();
  fireEvent.click(secondary);
  expect(cloneSettingsStore.state.blendProfileId).toBe('b');
  expect(cloneSettingsStore.state.blendWeight).toBe(0.5);
  expect(screen.getByText(/Voice A · 50%/)).toBeInTheDocument();
  expect(screen.getByText(/Voice B · 50%/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(cloneSettingsStore.state.blendProfileId).toBe('');
  expect(cloneSettingsStore.state.selectedProfileId).toBe('a');
});

it('shows the selected ratio and retains it while generation runs', () => {
  patchCloneSettings({ blendProfileId: 'b', blendWeight: 0.25 });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VoiceBlend disabled />
    </QueryClientProvider>,
  );
  expect(screen.getByText(/Voice A · 75%/)).toBeInTheDocument();
  expect(screen.getByText(/Voice B · 25%/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Clear' })).toBeDisabled();
});
