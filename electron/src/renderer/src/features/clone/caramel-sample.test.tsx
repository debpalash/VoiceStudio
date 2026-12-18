import { within, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import '@/i18n';
import {
  cloneSettingsStore,
  DEFAULT_CLONE_SETTINGS,
  setCloneSetting,
} from '@/lib/store/clone-settings';
import { CaramelSample } from './caramel-sample';
import { CARAMEL_SCRIPT, syncCaramelSample } from '@/lib/store/caramel-sample';

vi.mock('./clone-demo', () => ({
  CloneDemoAction: ({ src }: { src: string }) => <audio data-testid="preview" src={src} />,
}));

afterEach(() => {
  cleanup();
  cloneSettingsStore.setState(() => DEFAULT_CLONE_SETTINGS);
});

it('loads the English example on selection and removes only an untouched example on switch', () => {
  setCloneSetting('language', 'French');
  syncCaramelSample('caramel-2');
  expect(cloneSettingsStore.state.language).toBe('French');
  expect(cloneSettingsStore.state.text).toContain('two voices and six tones');
  expect(cloneSettingsStore.state.text).toContain('<p:500>');
  expect(cloneSettingsStore.state.text).toContain('Voice Studio');
  expect(cloneSettingsStore.state.text).toContain('English only');
  expect(cloneSettingsStore.state.text).not.toMatch(/646|six hundred/i);
  syncCaramelSample('omnivoice');
  expect(cloneSettingsStore.state.text).toBe('');
  setCloneSetting('text', 'My own draft');
  syncCaramelSample('caramel-2');
  expect(cloneSettingsStore.state.text).toBe('My own draft');
  syncCaramelSample('omnivoice');
  expect(cloneSettingsStore.state.text).toBe('My own draft');
});

it('previews the chosen voice and confirms replacement of existing work', async () => {
  setCloneSetting('text', 'My own draft');
  render(<CaramelSample />);
  expect(screen.getByTestId('preview').getAttribute('src')).toContain('caramel-2-female');
  setCloneSetting('presetVoice', 'caramel-2-male');
  fireEvent.click(screen.getByRole('button', { name: 'Load sample' }));
  expect(screen.getByTestId('preview').getAttribute('src')).toContain('caramel-2-male');
  expect(cloneSettingsStore.state.text).toBe('My own draft');
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Load sample' }));
  expect(cloneSettingsStore.state.text).toBe(CARAMEL_SCRIPT);
});
