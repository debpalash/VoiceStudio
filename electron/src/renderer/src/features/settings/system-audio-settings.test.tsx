import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SystemAudioSettings } from './system-audio-settings';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => {
  cleanup();
  delete (window as { voicestudio?: unknown }).voicestudio;
});

function shell(support: string) {
  const setSystemAudioEnabled = vi.fn(async (enabled: boolean) => enabled);
  (window as { voicestudio?: unknown }).voicestudio = {
    recording: {
      getSystemAudioEnabled: async () => false,
      systemAudioSupport: async () => support,
      setSystemAudioEnabled,
    },
  };
  return setSystemAudioEnabled;
}

it('shows the option disabled with its reason where it cannot work', async () => {
  shell('linux');
  render(<SystemAudioSettings />);
  const toggle = await screen.findByRole('switch', { name: 'recording.system_audio_setting' });
  expect(toggle.getAttribute('aria-checked')).toBe('false');
  expect(toggle.hasAttribute('data-disabled') || toggle.hasAttribute('disabled')).toBe(true);
  expect(screen.getByText('recording.system_audio_linux')).toBeTruthy();
});

it('saves the choice where capture works', async () => {
  const save = shell('supported');
  render(<SystemAudioSettings />);
  fireEvent.click(await screen.findByRole('switch', { name: 'recording.system_audio_setting' }));
  await waitFor(() => expect(save).toHaveBeenCalledWith(true));
});

it('renders nothing without the desktop shell', () => {
  const { container } = render(<SystemAudioSettings />);
  expect(container.childElementCount).toBe(0);
});
