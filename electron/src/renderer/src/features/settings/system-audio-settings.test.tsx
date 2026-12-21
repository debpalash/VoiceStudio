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

it('is off until switched on, then says plainly where it cannot work', async () => {
  const save = shell('linux');
  render(<SystemAudioSettings />);
  const toggle = await screen.findByRole('switch', { name: 'recording.system_audio_setting' });
  expect(toggle.getAttribute('aria-checked')).toBe('false');
  expect(screen.queryByText('recording.system_audio_linux')).toBeNull();
  fireEvent.click(toggle);
  await waitFor(() => expect(save).toHaveBeenCalledWith(true));
  expect(screen.getByText('recording.system_audio_linux')).toBeTruthy();
});

it('renders nothing without the desktop shell', () => {
  const { container } = render(<SystemAudioSettings />);
  expect(container.childElementCount).toBe(0);
});
