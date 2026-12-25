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

it.each(['hide', 'pagehide', 'unmount'] as const)(
  'releases the Refresh stream immediately on %s while device enumeration is pending',
  async (event) => {
    const stop = vi.fn();
    let finishEnumeration!: (items: object[]) => void;
    const pending = new Promise<object[]>((resolve) => {
      finishEnumeration = resolve;
    });
    const devices = Object.assign(new EventTarget(), {
      getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop }] })),
      enumerateDevices: vi.fn().mockResolvedValueOnce([]).mockReturnValueOnce(pending),
    });
    vi.stubGlobal('navigator', { ...navigator, mediaDevices: devices });
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    const view = render(<MicPreviewButton profile="saved" onActive={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'common.refresh' }));
    await waitFor(() => expect(devices.enumerateDevices).toHaveBeenCalledTimes(2));
    if (event === 'unmount') view.unmount();
    else if (event === 'pagehide') act(() => window.dispatchEvent(new Event('pagehide')));
    else {
      hidden.mockReturnValue(true);
      act(() => document.dispatchEvent(new Event('visibilitychange')));
    }
    expect(stop).toHaveBeenCalledOnce();
    await act(async () =>
      finishEnumeration([{ kind: 'audiooutput', deviceId: 'late', label: 'Late cable' }]),
    );
    expect(stop).toHaveBeenCalledOnce();
    if (event !== 'unmount') {
      expect(screen.getByRole('button', { name: 'common.refresh' })).toBeEnabled();
      expect(screen.queryByRole('option', { name: 'Late cable' })).toBeNull();
    }
  },
);

it('stops a Refresh microphone acquired after hiding without enumerating it', async () => {
  const stop = vi.fn();
  let grantPermission!: (stream: object) => void;
  const pending = new Promise<object>((resolve) => {
    grantPermission = resolve;
  });
  const devices = Object.assign(new EventTarget(), {
    getUserMedia: vi.fn(() => pending),
    enumerateDevices: vi.fn(async () => []),
  });
  vi.stubGlobal('navigator', { ...navigator, mediaDevices: devices });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  render(<MicPreviewButton profile="saved" onActive={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'common.refresh' }));
  await waitFor(() => expect(devices.getUserMedia).toHaveBeenCalledOnce());
  hidden.mockReturnValue(true);
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  await act(async () => grantPermission({ getTracks: () => [{ stop }] }));
  expect(stop).toHaveBeenCalledOnce();
  expect(devices.enumerateDevices).toHaveBeenCalledOnce();
  expect(screen.getByRole('button', { name: 'common.refresh' })).toBeEnabled();
});
