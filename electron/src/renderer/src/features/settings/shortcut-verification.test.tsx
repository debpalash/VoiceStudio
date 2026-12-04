import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
const mock = vi.hoisted(() => ({
  listener: null as ((key: string) => void) | null,
  unsubscribe: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/components/dictation-demo', () => ({ DictationDemo: () => null }));
vi.mock('@/hooks/use-native-dictation', () => ({
  dictationPreferencesKey: ['dictation-preferences'],
  nativeShortcutKey: ['native-shortcut'],
  useDictationPreferences: () => ({ data: { enabled: true, mode: 'hold' } }),
}));
import { ShortcutSettings } from './shortcut-settings';
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
it('verifies only the current registered shortcut and removes its listener on departure', async () => {
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      capture: {
        getShortcut: () => Promise.resolve({ accelerator: 'Ctrl+Shift+Space', active: true }),
        onShortcutPressed: (listener: (key: string) => void) => {
          mock.listener = listener;
          return mock.unsubscribe;
        },
      },
    },
  });
  const client = new QueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <ShortcutSettings />
    </QueryClientProvider>,
  );
  await screen.findByText('demo.dictation_status_pending');
  act(() => mock.listener?.('Ctrl+Alt+Space'));
  expect(screen.queryByText('demo.dictation_status_ok')).not.toBeInTheDocument();
  act(() => mock.listener?.('Ctrl+Shift+Space'));
  await screen.findByText('demo.dictation_status_ok');
  act(() =>
    client.setQueryData(['native-shortcut'], { accelerator: 'Ctrl+Alt+Space', active: true }),
  );
  await screen.findByText('demo.dictation_status_pending');
  act(() =>
    client.setQueryData(['native-shortcut'], { accelerator: 'Ctrl+Shift+Space', active: false }),
  );
  await screen.findByText('demo.dictation_status_warn');
  view.unmount();
  expect(mock.unsubscribe).toHaveBeenCalledTimes(1);
  Reflect.deleteProperty(window, 'voicestudio');
});

it('keeps the shortcut and the buttons that change it on one row', async () => {
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      capture: {
        getShortcut: () => Promise.resolve({ accelerator: 'Ctrl+Shift+Space', active: true }),
        onShortcutPressed: () => () => {},
      },
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ShortcutSettings />
    </QueryClientProvider>,
  );
  await screen.findByText('Ctrl+Shift+Space');
  const row = screen.getByText('capture.active_shortcut').closest('[data-slot="settings-row"]');
  expect(row).toContainElement(screen.getByRole('button', { name: /capture.record_shortcut/ }));
  expect(row).toContainElement(screen.getByRole('button', { name: 'settings.shortcut_reset' }));
  expect(row).toHaveTextContent('demo.dictation_status_pending');
  Reflect.deleteProperty(window, 'voicestudio');
});

it('keeps the verified key shown when a different one is recorded but not saved', async () => {
  // The row once showed the unsaved draft beside the old key's "verified" status.
  Object.defineProperty(window, 'voicestudio', {
    configurable: true,
    value: {
      capture: {
        getShortcut: () => Promise.resolve({ accelerator: 'Ctrl+Shift+Space', active: true }),
        onShortcutPressed: (listener: (key: string) => void) => {
          mock.listener = listener;
          return mock.unsubscribe;
        },
      },
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ShortcutSettings />
    </QueryClientProvider>,
  );
  await screen.findByText('demo.dictation_status_pending');
  act(() => mock.listener?.('Ctrl+Shift+Space'));
  await screen.findByText('demo.dictation_status_ok');
  fireEvent.click(screen.getByRole('button', { name: /capture.record_shortcut/ }));
  fireEvent.keyDown(window, { key: 'K', code: 'KeyK', ctrlKey: true, altKey: true });
  const draft = await screen.findByText(
    (_, node) => node?.getAttribute('data-slot') === 'shortcut-draft',
  );
  expect(draft.textContent).not.toBe('Ctrl+Shift+Space');
  // The verified status still sits beside the key it describes.
  expect(screen.getByText('Ctrl+Shift+Space')).toBeInTheDocument();
  expect(screen.getByText('demo.dictation_status_ok')).toBeInTheDocument();
  Reflect.deleteProperty(window, 'voicestudio');
});
