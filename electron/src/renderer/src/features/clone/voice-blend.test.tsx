import { beforeEach, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import '@/i18n';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { VoiceBlend } from './voice-blend';
import {
  cloneSettingsStore,
  DEFAULT_CLONE_SETTINGS,
  patchCloneSettings,
  setCloneSetting,
  useCloneSetting,
} from '@/lib/store/clone-settings';

const profiles = vi.hoisted(() => ({
  data: [] as Array<{ id: string; name: string; kind: string; ref_audio_path?: string }>,
  isSuccess: true,
  isEnabled: true,
  fetchStatus: 'idle',
  isPlaceholderData: false,
}));
const profileReads = vi.hoisted(() => vi.fn());
const changes = vi.hoisted(() => ({ revision: 0, listeners: new Set<() => void>() }));
vi.mock('@/hooks/use-profiles', async () => {
  const { useSyncExternalStore } = await import('react');
  const subscribe = (notify: () => void) => {
    changes.listeners.add(notify);
    return () => changes.listeners.delete(notify);
  };
  return {
    useProfiles: () => {
      useSyncExternalStore(subscribe, () => changes.revision);
      profileReads();
      return profiles;
    },
  };
});

function notifyProfiles() {
  act(() => {
    changes.revision++;
    changes.listeners.forEach((notify) => notify());
  });
}

beforeEach(() => {
  profileReads.mockClear();
  Object.assign(profiles, {
    isSuccess: true,
    isEnabled: true,
    fetchStatus: 'idle',
    isPlaceholderData: false,
  });
  profiles.data = [
    { id: 'a', name: 'Voice A', kind: 'clone', ref_audio_path: 'a.wav' },
    { id: 'b', name: 'Voice B', kind: 'clone', ref_audio_path: 'b.wav' },
    { id: 'c', name: 'No clip', kind: 'design' },
  ];
  cloneSettingsStore.setState(() => ({ ...DEFAULT_CLONE_SETTINGS, selectedProfileId: 'a' }));
});

it('does not render the blend picker again on unrelated script keystrokes', () => {
  function ScriptWorkspace() {
    const text = useCloneSetting('text');
    return (
      <>
        <textarea value={text} readOnly />
        <VoiceBlend disabled={false} />
      </>
    );
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ScriptWorkspace />
    </QueryClientProvider>,
  );
  expect(profileReads).toHaveBeenCalledTimes(1);
  for (let i = 0; i < 20; i++) {
    act(() => setCloneSetting('text', `Script ${i}`));
  }
  expect(profileReads).toHaveBeenCalledTimes(1);
  const filter = vi.spyOn(profiles.data, 'filter');
  act(() => setCloneSetting('blendProfileId', 'b'));
  expect(screen.getByText(/Voice A · 50%/)).toBeInTheDocument();
  act(() => setCloneSetting('blendWeight', 0.25));
  expect(screen.getByText(/Voice B · 25%/)).toBeInTheDocument();
  expect(filter).not.toHaveBeenCalled();
  filter.mockRestore();
});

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

it('keeps Clear available while an unavailable secondary is being refreshed', () => {
  patchCloneSettings({ blendProfileId: 'b' });
  const client = new QueryClient();
  const component = () => (
    <QueryClientProvider client={client}>
      <VoiceBlend disabled={false} />
    </QueryClientProvider>
  );
  render(component());
  profiles.data = profiles.data.filter((profile) => profile.id !== 'b');
  profiles.fetchStatus = 'fetching';
  notifyProfiles();
  expect(cloneSettingsStore.state.blendProfileId).toBe('b');
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(cloneSettingsStore.state.blendProfileId).toBe('');
  expect(cloneSettingsStore.state.selectedProfileId).toBe('a');
  expect(screen.queryByRole('button', { name: 'Blend voices' })).toBeNull();
});

it('clears the selected blend automatically after a complete profile refresh confirms deletion', () => {
  patchCloneSettings({ blendProfileId: 'b' });
  const client = new QueryClient();
  const component = () => (
    <QueryClientProvider client={client}>
      <VoiceBlend disabled={false} />
    </QueryClientProvider>
  );
  render(component());
  profiles.data = profiles.data.filter((profile) => profile.id !== 'b');
  profiles.fetchStatus = 'fetching';
  notifyProfiles();
  expect(cloneSettingsStore.state.blendProfileId).toBe('b');
  profiles.fetchStatus = 'idle';
  notifyProfiles();
  expect(cloneSettingsStore.state.blendProfileId).toBe('');
  expect(cloneSettingsStore.state.selectedProfileId).toBe('a');
  expect(screen.queryByRole('button', { name: 'Blend voices' })).toBeNull();
});

it.each([
  [{ isSuccess: false }, false],
  [{ isEnabled: false }, false],
  [{ isPlaceholderData: true }, false],
  [{}, true],
] as const)(
  'retains a missing blend until the list is authoritative and editing is enabled (%j, %s)',
  (change, disabled) => {
    patchCloneSettings({ blendProfileId: 'b' });
    profiles.data = profiles.data.filter((profile) => profile.id !== 'b');
    Object.assign(profiles, change);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <VoiceBlend disabled={disabled} />
      </QueryClientProvider>,
    );
    expect(cloneSettingsStore.state.blendProfileId).toBe('b');
    expect(screen.getByRole('button', { name: 'Clear' })).toBeInTheDocument();
  },
);

it('retains a profile that exists but temporarily has no usable reference', () => {
  patchCloneSettings({ blendProfileId: 'b' });
  profiles.data = profiles.data.map((profile) =>
    profile.id === 'b' ? { ...profile, ref_audio_path: undefined } : profile,
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <VoiceBlend disabled={false} />
    </QueryClientProvider>,
  );
  expect(cloneSettingsStore.state.blendProfileId).toBe('b');
  expect(screen.getByRole('button', { name: 'Clear' })).toBeEnabled();
});
