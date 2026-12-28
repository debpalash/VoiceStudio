import { act, render, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { FirstSoundHandoff } from './first-sound-handoff';
import { FIRST_SOUND_EVENT } from '@/lib/first-sound';
import { cloneSettingsStore, setCloneSetting } from '@/lib/store/clone-settings';

const mocks = vi.hoisted(() => ({
  blocker: null as string | null,
  cloneBlocker: null as string | null,
  preset: false,
  speak: vi.fn(async () => {}),
  generate: vi.fn(async () => {}),
  navigate: vi.fn(async () => {}),
}));
vi.mock('react-i18next', () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});
vi.mock('@/hooks/use-generate', () => ({
  useGenerateClone: () => ({
    generateDesign: mocks.generate,
    designBlocker: mocks.blocker,
    generate: mocks.speak,
    cloneBlocker: mocks.cloneBlocker,
  }),
}));
vi.mock('@/hooks/use-engines', () => ({
  useEngines: () => ({
    activeTts: { supports_cloning: !mocks.preset, preset_voices: mocks.preset ? ['Bella'] : [] },
  }),
}));
vi.mock('@/router', () => ({ router: { navigate: mocks.navigate } }));

beforeEach(() => {
  vi.clearAllMocks();
  mocks.blocker = null;
  mocks.cloneBlocker = null;
  mocks.preset = false;
});

it('speaks a welcome that does not claim the designed voice is a clone', async () => {
  render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  await waitFor(() => expect(mocks.generate).toHaveBeenCalledOnce());
  expect(mocks.generate).toHaveBeenCalledWith(
    expect.objectContaining({ text: 'demo.first_sound' }),
  );
});

it('waits for a loading engine, then speaks once', async () => {
  mocks.blocker = 'loading';
  const view = render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  expect(mocks.generate).not.toHaveBeenCalled();
  mocks.blocker = null;
  view.rerender(<FirstSoundHandoff />);
  await waitFor(() => expect(mocks.generate).toHaveBeenCalledOnce());
});

it('a built-in voice speaks the welcome from the main workspace', async () => {
  setCloneSetting('text', '');
  mocks.blocker = 'design';
  mocks.cloneBlocker = 'text';
  mocks.preset = true;
  const view = render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith({ to: '/clone' }));
  expect(cloneSettingsStore.state.text).toContain('Welcome to VoiceStudio');
  expect(mocks.speak).not.toHaveBeenCalled();
  mocks.cloneBlocker = null;
  view.rerender(<FirstSoundHandoff />);
  await waitFor(() => expect(mocks.speak).toHaveBeenCalledOnce());
  expect(mocks.generate).not.toHaveBeenCalled();
  setCloneSetting('text', '');
});

it('does not start a text typed while the voice was loading', async () => {
  setCloneSetting('text', '');
  mocks.blocker = 'design';
  mocks.cloneBlocker = 'loading';
  mocks.preset = true;
  const view = render(<FirstSoundHandoff />);
  act(() => void window.dispatchEvent(new Event(FIRST_SOUND_EVENT)));
  await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith({ to: '/clone' }));
  setCloneSetting('text', 'My own words');
  mocks.cloneBlocker = null;
  view.rerender(<FirstSoundHandoff />);
  await act(async () => {});
  expect(mocks.speak).not.toHaveBeenCalled();
  setCloneSetting('text', '');
});
