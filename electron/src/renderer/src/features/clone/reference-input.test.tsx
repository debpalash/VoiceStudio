import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Store } from '@tanstack/react-store';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({
  t: vi.fn((key: string) => key),
  probes: new Map<string, (seconds: number) => void>(),
  toastWarning: vi.fn(),
  toastError: vi.fn(),
  holdsReference: true,
  release: vi.fn(),
  trim: null as null | {
    src: File;
    maxSeconds: number;
    keepWhole: boolean;
    busy: boolean;
    onUnreadable?: () => void;
    onSave: (file: File) => void;
    onCancel: () => void;
  },
}));
vi.mock('@/features/gallery/trim-audio', () => ({
  TrimAudio: (props: NonNullable<typeof mock.trim>) => {
    mock.trim = props;
    return <div data-testid="trimmer">{props.src.name}</div>;
  },
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mock.t }) }));
vi.mock('sonner', () => ({ toast: { error: mock.toastError, warning: mock.toastWarning } }));
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({ activeTts: null }) }));
vi.mock('@/lib/audio/probe', () => ({
  probeAudioDuration: (file: File) =>
    new Promise<number>((resolve) => mock.probes.set(file.name, resolve)),
}));
vi.mock('@/lib/store/reference', () => ({
  setReferenceFile: vi.fn(),
  reserveReference: () => ({ isCurrent: () => mock.holdsReference, release: mock.release }),
  recordingBusyStore: new Store(false),
}));
vi.mock('@/hooks/use-recording', () => ({ useRecording: vi.fn() }));
vi.mock('@/components/recording-inputs', () => ({
  RecordingInputs: () => <div>recording inputs</div>,
}));
import { recordingBusyStore, setReferenceFile } from '@/lib/store/reference';
import { ReferenceSourcePicker } from './reference-input';
import { useRecording } from '@/hooks/use-recording';

beforeEach(() => {
  mockRecorder();
});

afterEach(() => {
  cleanup();
  mock.trim = null;
  mock.holdsReference = true;
  recordingBusyStore.setState(() => false);
  mock.probes.clear();
  vi.clearAllMocks();
});

const clip = (name: string) => new File(['audio'], name, { type: 'audio/wav' });

it('keeps the latest pick when an earlier clip finishes probing last', async () => {
  const onAccept = vi.fn();
  const { container } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  const input = container.querySelector('input[type="file"]')!;

  fireEvent.change(input, { target: { files: [clip('first.wav')] } });
  fireEvent.change(input, { target: { files: [clip('second.wav')] } });
  mock.probes.get('second.wav')!(5);
  await vi.waitFor(() => expect(onAccept).toHaveBeenCalledOnce());
  mock.probes.get('first.wav')!(90);
  await new Promise((resolve) => setTimeout(resolve, 0));

  expect(onAccept).toHaveBeenCalledOnce();
  expect(onAccept.mock.calls[0][0].name).toBe('second.wav');
  // The stale clip's too-long error is not shown for the clip the user kept.
  expect(mock.toastError).not.toHaveBeenCalled();
  expect(mock.toastWarning).not.toHaveBeenCalled();
});

async function pickLong(seconds: number, onAccept?: (file: File, s: number | null) => void) {
  const view = render(<ReferenceSourcePicker onAccept={onAccept} />);
  fireEvent.drop(view.getByRole('button', { name: 'clone.drop_audio' }), {
    dataTransfer: { files: [clip('long.wav')] },
  });
  await act(async () => mock.probes.get('long.wav')!(seconds));
  expect(screen.getByTestId('trimmer').textContent).toBe('long.wav');
}

it('opens the trimmer instead of refusing a clip over the hard limit', async () => {
  const onAccept = vi.fn();
  await pickLong(81.28, onAccept);
  expect(mock.toastError).not.toHaveBeenCalled();
  expect(onAccept).not.toHaveBeenCalled();
  expect(mock.trim).toMatchObject({ maxSeconds: 75, keepWhole: false });
  expect(mock.trim!.onUnreadable).toBeUndefined();

  await act(async () => mock.trim!.onSave(clip('cut.wav')));
  await act(async () => mock.probes.get('cut.wav')!(12));
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'cut.wav' }),
    12,
  );
  expect(screen.queryByTestId('trimmer')).toBeNull();
});

it('hands the trimmed clip to the composer when there is no onAccept', async () => {
  await pickLong(81.28);
  expect(setReferenceFile).not.toHaveBeenCalled();
  await act(async () => mock.trim!.onSave(clip('cut.wav')));
  await act(async () => mock.probes.get('cut.wav')!(12));
  expect(setReferenceFile).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'cut.wav' }),
    12,
  );
});

it('commits a composer clip with its probed length, so no second probe can reorder picks', async () => {
  const { container } = render(<ReferenceSourcePicker />);
  const input = container.querySelector('input[type="file"]')!;
  fireEvent.change(input, { target: { files: [clip('first.wav')] } });
  fireEvent.change(input, { target: { files: [clip('second.wav')] } });
  await act(async () => mock.probes.get('first.wav')!(5));
  expect(setReferenceFile).not.toHaveBeenCalled();
  await act(async () => mock.probes.get('second.wav')!(6));
  expect(setReferenceFile).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'second.wav' }),
    6,
  );
});

it('drops a clip when a saved voice was chosen while it was being checked', async () => {
  const { container } = render(<ReferenceSourcePicker />);
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('slow.wav')] },
  });
  mock.holdsReference = false;
  await act(async () => mock.probes.get('slow.wav')!(40));
  expect(setReferenceFile).not.toHaveBeenCalled();
  expect(screen.queryByTestId('trimmer')).toBeNull();
});

it('trims a clip over the recommended length but lets it be kept whole', async () => {
  const onAccept = vi.fn();
  await pickLong(40, onAccept);
  expect(mock.trim).toMatchObject({ keepWhole: true });
  await act(async () => mock.trim!.onUnreadable!());
  await act(async () => mock.probes.get('long.wav')!(40));
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'long.wav' }),
    40,
  );
});

it.each([
  ['longer than an hour', 3601, 10],
  ['over 1 GiB', 600, 1024 ** 3 + 1],
])('refuses a source %s instead of decoding it in the renderer', async (_name, seconds, size) => {
  const onAccept = vi.fn();
  const { container } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  const huge = clip('huge.wav');
  Object.defineProperty(huge, 'size', { value: size });
  fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [huge] } });
  await act(async () => mock.probes.get('huge.wav')!(seconds));
  expect(mock.toastError).toHaveBeenCalledWith('tts_errors.too_long');
  expect(screen.queryByTestId('trimmer')).toBeNull();
  expect(onAccept).not.toHaveBeenCalled();
});

it('uses a clip within the limit whole when it is too big to decode', async () => {
  const onAccept = vi.fn();
  const { container } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  const huge = clip('huge.wav');
  Object.defineProperty(huge, 'size', { value: 1024 ** 3 + 1 });
  fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [huge] } });
  await act(async () => mock.probes.get('huge.wav')!(40));
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(huge, 40);
  expect(mock.toastError).not.toHaveBeenCalled();
});

it('takes no upload while recording, so the take is never lost', async () => {
  const record = mockRecorder();
  const onAccept = vi.fn();
  recordingBusyStore.setState(() => true);
  const { container, getByRole } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  fireEvent.drop(getByRole('button', { name: 'clone.drop_audio' }), {
    dataTransfer: { files: [clip('upload.wav')] },
  });
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('upload.wav')] },
  });
  expect(mock.probes.has('upload.wav')).toBe(false);
  act(() => recordingBusyStore.setState(() => false));
  const loaded = record(clip('take.webm'));
  await act(async () => mock.probes.get('take.webm')!(6));
  await expect(loaded).resolves.toBe(true);
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'take.webm' }),
    6,
  );
});

it('cannot start recording while an upload is being checked', async () => {
  const { container } = render(<ReferenceSourcePicker onAccept={vi.fn()} />);
  const recordButton = () => screen.getByRole('button', { name: 'clone.record' });
  expect(recordButton()).toBeEnabled();
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('slow.wav')] },
  });
  expect(recordButton()).toBeDisabled();
  await act(async () => mock.probes.get('slow.wav')!(7200));
  expect(recordButton()).toBeEnabled();
});

it('frees recording again when a saved voice replaced the upload being checked', async () => {
  const { container } = render(<ReferenceSourcePicker />);
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('slow.wav')] },
  });
  mock.holdsReference = false;
  await act(async () => mock.probes.get('slow.wav')!(5));
  expect(screen.getByRole('button', { name: 'clone.record' })).toBeEnabled();
});

it('keeps a finished take when an unsupported file is dropped while it is checked', async () => {
  const record = mockRecorder();
  const onAccept = vi.fn();
  const view = render(<ReferenceSourcePicker onAccept={onAccept} />);
  record(clip('take.webm'));
  fireEvent.drop(view.getByRole('button', { name: 'clone.drop_audio' }), {
    dataTransfer: { files: [new File(['x'], 'notes.txt', { type: 'text/plain' })] },
  });
  expect(mock.toastError).toHaveBeenCalledWith('clone.unsupported_audio');
  await act(async () => mock.probes.get('take.webm')!(6));
  expect(onAccept).toHaveBeenCalledOnce();
});

it('does not let a dismissed cut block the next clip', async () => {
  const onAccept = vi.fn();
  await pickLong(81.28, onAccept);
  await act(async () => mock.trim!.onSave(clip('cut.wav')));
  act(() => mock.trim!.onCancel());
  fireEvent.drop(screen.getByRole('button', { name: 'clone.drop_audio' }), {
    dataTransfer: { files: [clip('next.wav')] },
  });
  await act(async () => mock.probes.get('next.wav')!(40));
  expect(mock.trim!.busy).toBe(false);
  await act(async () => mock.trim!.onUnreadable!());
  await act(async () => mock.probes.get('next.wav')!(40));
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'next.wav' }),
    40,
  );
});

it('accepts one cut while it is being checked', async () => {
  const onAccept = vi.fn();
  await pickLong(81.28, onAccept);
  await act(async () => mock.trim!.onSave(clip('one.wav')));
  expect(mock.trim!.busy).toBe(true);
  await act(async () => mock.trim!.onSave(clip('two.wav')));
  expect(mock.probes.has('two.wav')).toBe(false);
  await act(async () => mock.probes.get('one.wav')!(12));
  expect(onAccept).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ name: 'one.wav' }),
    12,
  );
});

it('releases the reference when trimming is cancelled or the source is refused', async () => {
  await pickLong(81.28);
  expect(mock.release).not.toHaveBeenCalled();
  act(() => mock.trim!.onCancel());
  expect(mock.release).toHaveBeenCalledOnce();
  cleanup();
  mock.release.mockClear();
  const { container } = render(<ReferenceSourcePicker />);
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('hours.wav')] },
  });
  await act(async () => mock.probes.get('hours.wav')!(7200));
  expect(mock.release).toHaveBeenCalledOnce();
});

it('leaves the reference alone when trimming is cancelled', async () => {
  const onAccept = vi.fn();
  await pickLong(81.28, onAccept);
  act(() => mock.trim!.onCancel());
  expect(screen.queryByTestId('trimmer')).toBeNull();
  expect(onAccept).not.toHaveBeenCalled();
});

it('opens the trimmer for a recording that ran past the limit', async () => {
  const record = mockRecorder();
  render(<ReferenceSourcePicker />);
  const loaded = record(clip('take.webm'));
  await act(async () => mock.probes.get('take.webm')!(75.02));
  await expect(loaded).resolves.toBe(false);
  expect(screen.getByTestId('trimmer').textContent).toBe('take.webm');
  expect(mock.toastError).not.toHaveBeenCalled();
});

it('shows the drop zone and the record button together, with no mode toggle', () => {
  vi.mocked(useRecording).mockReturnValue({
    level: 0,
    seconds: 0,
    isStarting: false,
    isRecording: false,
    start: vi.fn(),
    stop: vi.fn(),
  } as unknown as ReturnType<typeof useRecording>);
  const view = render(<ReferenceSourcePicker />);
  expect(view.getByText('clone.drop_audio')).toBeTruthy();
  expect(view.getByRole('button', { name: 'clone.record' })).toBeTruthy();
  expect(view.queryByRole('tablist')).toBeNull();
});

function mockRecorder() {
  let finish: (file: File) => Promise<boolean> = async () => false;
  vi.mocked(useRecording).mockImplementation(((onDone: (file: File) => Promise<boolean>) => {
    finish = onDone;
    return {
      level: 0,
      seconds: 0,
      isStarting: false,
      isRecording: false,
      start: vi.fn(),
      stop: vi.fn(),
    };
  }) as unknown as typeof useRecording);
  return (file: File) => finish(file);
}

it('never lets a slow upload probe replace a newer recording', async () => {
  const record = mockRecorder();
  const onAccept = vi.fn();
  const { container } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('upload.wav')] },
  });
  record(clip('recording.wav'));
  mock.probes.get('recording.wav')!(6);
  await vi.waitFor(() => expect(onAccept).toHaveBeenCalledOnce());
  mock.probes.get('upload.wav')!(7);
  await new Promise((resolve) => setTimeout(resolve, 0));

  expect(onAccept).toHaveBeenCalledOnce();
  expect(onAccept.mock.calls[0][0].name).toBe('recording.wav');
});

it('drops a probe that finishes after the picker closes', async () => {
  mockRecorder();
  const onAccept = vi.fn();
  const { container, unmount } = render(<ReferenceSourcePicker onAccept={onAccept} />);
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [clip('late.wav')] },
  });
  unmount();
  mock.probes.get('late.wav')!(5);
  await new Promise((resolve) => setTimeout(resolve, 0));

  expect(onAccept).not.toHaveBeenCalled();
});

it('shows both capture methods and the recording inputs in the voice chooser', () => {
  mockRecorder();
  const view = render(<ReferenceSourcePicker compact />);
  expect(view.getByText('clone.drop_audio')).toBeVisible();
  const fileInput = view.container.querySelector<HTMLInputElement>('input[type="file"]')!;
  const openFile = vi.spyOn(fileInput, 'click');
  fireEvent.click(view.getByRole('button', { name: 'clone.upload_audio' }));
  expect(openFile).toHaveBeenCalledOnce();
  expect(view.getByRole('button', { name: 'clone.record' })).toBeVisible();
  expect(view.getByText('recording inputs')).toBeVisible();
  expect(view.queryByRole('tablist')).toBeNull();
});
