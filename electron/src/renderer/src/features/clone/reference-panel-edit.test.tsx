import { apiFetch } from '@/lib/api/client';
import { clearReference, referenceStore, setReferenceFile } from '@/lib/store/reference';
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({ activeTts: null }) }));
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { patchCloneSettings } from '@/lib/store/clone-settings';

const players = vi.hoisted(() => [] as Array<{ src: string }>);
const setWorkspace = vi.hoisted(() => vi.fn());
vi.mock('@/lib/store/workspace', () => ({ setWorkspace }));
vi.mock('@/hooks/use-profiles', () => ({
  useCreateCloneProfile: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useProfiles: () => ({
    data: [
      {
        id: 'v1',
        name: 'Scarlet',
        kind: 'clone',
        ref_audio_path: 'v1-abc.wav',
        audio_url: '/profiles/v1/audio?v=7',
      },
    ],
  }),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: ReactNode }) => <a href="#models">{children}</a>,
}));
vi.mock('./portrait-search', () => ({ PortraitSearch: () => null }));
vi.mock('./profile-image-editor', () => ({ ProfileImageEditor: () => null }));
vi.mock('@/components/waveform-player', () => ({
  WaveformPlayer: (props: { src: string }) => {
    players.push(props);
    return null;
  },
}));
import { ReferencePanel } from './reference-panel';

afterEach(() => {
  cleanup();
  patchCloneSettings({ selectedProfileId: null });
  setWorkspace.mockClear();
  vi.mocked(apiFetch).mockClear();
});

it('opens the selected saved voice for editing without changing the selection', () => {
  patchCloneSettings({ selectedProfileId: 'v1' });
  render(<ReferencePanel />);

  expect(players.at(-1)?.src).toBe('/api/profiles/v1/audio?v=7');
  fireEvent.click(screen.getByRole('button', { name: /clone.edit_voice/ }));

  expect(setWorkspace).toHaveBeenCalledWith({ editingProfileId: 'v1', panel: null });
});

vi.mock('@/lib/audio/probe', () => ({ probeAudioDuration: async () => 5 }));
vi.mock('@/lib/api/client', async (load) => ({
  ...(await load<typeof import('@/lib/api/client')>()),
  apiFetch: vi.fn(),
}));

it('lets a new clone audition and restore its original upload', async () => {
  const original = new File(['input'], 'raw.webm');
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => 'blob:' + (blob as File).name);
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => new Blob(['clean']) } as Response);
  try {
    await setReferenceFile(original);
    render(<ReferencePanel hideSave />);
    fireEvent.click(screen.getByRole('button', { name: 'tools.cleanup' }));
    const restore = await screen.findByRole('button', { name: 'exportModal.original' });
    expect(players.at(-1)?.src).toBe('blob:raw-cleanup.wav');
    expect(referenceStore.state.file?.type).toBe('audio/wav');
    fireEvent.click(restore);
    expect(referenceStore.state.file).toBe(original);
    expect(players.at(-1)?.src).toBe('blob:raw.webm');
  } finally {
    cleanup();
    clearReference();
    vi.restoreAllMocks();
  }
});

it('requires explicit hum removal, restores the original on option changes and rerenders it', async () => {
  const original = new File(['input'], 'raw.webm');
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob) => 'blob:' + (blob as File).name);
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => new Blob(['clean']) } as Response);
  try {
    await setReferenceFile(original);
    patchCloneSettings({ refText: 'Original words', instruct: 'Warm' });
    render(<ReferencePanel hideSave />);
    const toggle = screen.getByRole('switch', { name: 'tools.remove_mains_hum' });
    expect(toggle).not.toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'tools.cleanup' }));
    await screen.findByRole('button', { name: 'exportModal.original' });
    const first = referenceStore.state.file;
    expect(first).not.toBe(original);
    expect((vi.mocked(apiFetch).mock.calls[0][1]!.body as FormData).has('remove_hum')).toBe(false);
    fireEvent.click(toggle);
    expect(referenceStore.state.file).toBe(original);
    expect(referenceStore.state.variants).toBeUndefined();
    expect(screen.queryByRole('button', { name: 'exportModal.original' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'tools.cleanup' }));
    const restore = await screen.findByRole('button', { name: 'exportModal.original' });
    const body = vi.mocked(apiFetch).mock.calls[1][1]!.body as FormData;
    expect(body.get('audio')).toBe(original);
    expect(body.get('remove_hum')).toBe('true');
    expect(referenceStore.state.removeHum).toBe(true);
    expect(referenceStore.state.file).not.toBe(first);
    fireEvent.click(restore);
    expect(toggle).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'tools.cleanup' }));
    expect(vi.mocked(apiFetch)).toHaveBeenCalledTimes(2);
    fireEvent.click(toggle);
    expect(referenceStore.state.file).toBe(original);
    expect(referenceStore.state.variants).toBeUndefined();
  } finally {
    cleanup();
    clearReference();
    vi.restoreAllMocks();
  }
});
