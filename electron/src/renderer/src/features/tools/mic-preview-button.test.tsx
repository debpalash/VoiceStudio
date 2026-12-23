import { cleanup, fireEvent, render, screen, act, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  monitor: vi.fn<(profile: string, signal: AbortSignal, devices: object) => Promise<void>>(),
}));
vi.mock('./mic-preview', () => ({ monitorVoice: mock.monitor, supportsOutputRouting: () => true }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/components/audio-upload-destination', () => ({ AudioUploadDestination: () => null }));
vi.mock('@shared/components/SearchableSelect', () => ({
  default: ({
    ariaLabel,
    value,
    options,
    onChange,
    disabled,
  }: {
    ariaLabel: string;
    value: string;
    options: { value: string; label: string }[];
    onChange: (value: string) => void;
    disabled: boolean;
  }) => (
    <select
      aria-label={ariaLabel}
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  ),
}));
import { MicPreviewButton } from './mic-preview-button';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  mock.monitor.mockReset();
});

it('stops on hide by default, allows explicit virtual routing and resets it on output change', async () => {
  const devices = Object.assign(new EventTarget(), {
    enumerateDevices: vi.fn(async () => [
      { kind: 'audiooutput', deviceId: 'virtual', label: 'Virtual cable' },
      { kind: 'audiooutput', deviceId: 'headphones', label: 'Headphones' },
    ]),
  });
  vi.stubGlobal('navigator', { ...navigator, mediaDevices: devices });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  mock.monitor.mockImplementation(async (_profile, signal) => {
    await new Promise<void>((resolve) =>
      signal.addEventListener('abort', () => resolve(), { once: true }),
    );
  });
  const onActive = vi.fn();
  const view = render(<MicPreviewButton profile="saved" onActive={onActive} />);
  const start = () =>
    fireEvent.click(screen.getByRole('button', { name: 'segment.preview_title' }));
  const hide = () => {
    hidden.mockReturnValue(true);
    act(() => document.dispatchEvent(new Event('visibilitychange')));
  };
  const show = () => {
    hidden.mockReturnValue(false);
    act(() => document.dispatchEvent(new Event('visibilitychange')));
  };
  const signal = () => mock.monitor.mock.lastCall![1];
  const choose = (value: string) =>
    fireEvent.change(screen.getByLabelText('convert.output_device'), { target: { value } });
  await screen.findByRole('option', { name: 'Virtual cable' });
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
  start();
  hide();
  expect(signal().aborted).toBe(true);
  show();
  choose('virtual');
  expect(screen.getByRole('switch')).not.toBeChecked();
  start();
  hide();
  expect(signal().aborted).toBe(true);
  show();
  fireEvent.click(screen.getByRole('switch'));
  start();
  hide();
  expect(signal().aborted).toBe(false);
  show();
  act(() => window.dispatchEvent(new Event('pagehide')));
  expect(signal().aborted).toBe(true);
  await waitFor(() => expect(onActive).toHaveBeenLastCalledWith(false));
  choose('headphones');
  expect(screen.getByRole('switch')).not.toBeChecked();
  choose('');
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
  start();
  view.unmount();
  expect(signal().aborted).toBe(true);
});
