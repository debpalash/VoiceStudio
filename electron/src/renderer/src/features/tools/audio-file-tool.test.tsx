import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import '@/i18n';
import { apiFetch, ApiError } from '@/lib/api/client';
import { saveLocalFile } from '@/lib/local-export';
import { AudioFileTool, audioSessions } from './audio-file-tool';

vi.mock('@/lib/api/client', async (load) => ({
  ...(await load<typeof import('@/lib/api/client')>()),
  apiFetch: vi.fn(),
}));
vi.mock('@/lib/local-export', () => ({ saveLocalFile: vi.fn() }));
vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));

afterEach(() => {
  for (const session of Object.values(audioSessions)) session.reset();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it.each([
  ['cleanup', 'Denoise', 'cleanup', 'wav'],
  ['converter', 'Convert', 'flac', 'flac'],
  ['separate', 'Separate', 'separate', 'zip'],
] as const)('processes and saves %s with the right extension', async (tool, label, action, ext) => {
  const result = new Blob(['result']);
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => result } as Response);
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:result', revokeObjectURL: vi.fn() });
  render(<AudioFileTool tool={tool} />);
  const submit = screen.getByRole('button', { name: label });
  expect(submit).toBeDisabled();
  const file = new File(['input'], 'sample.wav');
  fireEvent.change(screen.getByLabelText('Upload audio'), { target: { files: [file] } });
  if (tool === 'converter') fireEvent.click(screen.getByText('FLAC'));
  fireEvent.click(screen.getByRole('button', { name: label }));
  fireEvent.click(await screen.findByText('Save as…'));
  const [path, init] = vi.mocked(apiFetch).mock.calls[0];
  expect(path).toBe('/tools/audio/' + action);
  expect((init!.body as FormData).get('audio')).toBe(file);
  expect((init!.body as FormData).has('remove_hum')).toBe(false);
  expect(saveLocalFile).toHaveBeenCalledWith(result, 'sample-' + tool + '.' + ext);
});

it.each([
  ['Demucs', 'Not installed'],
  ['Demucs (htdemucs)', 'Keep music and ambience'],
])('explains missing %s without offering a download of the input', async (detail, hint) => {
  vi.mocked(apiFetch).mockRejectedValue(new ApiError(409, detail));
  render(<AudioFileTool tool="separate" />);
  fireEvent.change(screen.getByLabelText('Upload audio'), {
    target: { files: [new File(['input'], 'sample.wav')] },
  });
  fireEvent.click(screen.getByText('Separate'));
  expect(await screen.findByRole('alert')).toHaveTextContent(hint);
  expect(screen.queryByText('Save as…')).toBeNull();
});

it('announces dropped and replaced files and clears the previous result', async () => {
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => new Blob(['stems']) } as Response);
  render(<AudioFileTool tool="separate" />);
  const input = screen.getByLabelText('Upload audio');
  const run = screen.getByRole('button', { name: 'Separate' });
  expect(run).toHaveAccessibleDescription();
  fireEvent.drop(input.closest('label')!, {
    dataTransfer: { files: [new File(['voice'], 'first.wav', { type: 'audio/wav' })] },
  });
  expect(screen.getByRole('status')).toHaveTextContent('first.wav');
  fireEvent.click(screen.getByRole('button', { name: 'Separate' }));
  await screen.findByText('Save as…');
  fireEvent.change(input, { target: { files: [new File(['new'], 'new.wav')] } });
  expect(screen.getByRole('status')).toHaveTextContent('new.wav');
  expect(screen.queryByText('Save as…')).toBeNull();
  fireEvent.drop(input.closest('label')!, {
    dataTransfer: { files: [new File(['bad'], 'bad.txt', { type: 'text/plain' })] },
  });
  expect(screen.getByRole('alert')).toHaveTextContent(/supported audio/);
  expect(screen.getByRole('status')).toHaveTextContent('new.wav');
});

it('previews the original while keeping the cleaned WAV for export', async () => {
  const result = new Blob(['result']);
  const file = new File(['input'], 'sample.wav');
  const createObjectURL = vi.fn(() => 'blob:preview');
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL: vi.fn() });
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => result } as Response);
  render(<AudioFileTool tool="cleanup" />);
  fireEvent.change(screen.getByLabelText('Upload audio'), { target: { files: [file] } });
  fireEvent.click(screen.getByText('Denoise'));
  fireEvent.click(await screen.findByRole('button', { name: 'Original' }));
  expect(createObjectURL).toHaveBeenLastCalledWith(file);
  fireEvent.click(screen.getByText('Save as…'));
  expect(saveLocalFile).toHaveBeenCalledWith(result, 'sample-cleanup.wav');
  fireEvent.click(screen.getByRole('button', { name: 'Audio Cleanup' }));
  expect(createObjectURL).toHaveBeenLastCalledWith(result);
});

it('offers a four-stem ZIP and clears it when returning to two stems', async () => {
  const result = new Blob(['four stems']);
  vi.mocked(apiFetch).mockResolvedValue({ blob: async () => result } as Response);
  render(<AudioFileTool tool="separate" />);
  fireEvent.change(screen.getByLabelText('Upload audio'), {
    target: { files: [new File(['track'], 'song.wav')] },
  });
  expect(screen.getByRole('button', { name: '2 × WAV' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '4 × WAV' }));
  fireEvent.click(screen.getByText('Separate'));
  fireEvent.click(await screen.findByText('Save as…'));
  expect(vi.mocked(apiFetch).mock.calls[0][0]).toBe('/tools/audio/separate4');
  expect(saveLocalFile).toHaveBeenCalledWith(result, 'song-separate4.zip');
  fireEvent.click(screen.getByRole('button', { name: '2 × WAV' }));
  expect(screen.queryByText('Save as…')).toBeNull();
});

it('removes hum only when opted in and invalidates a differently processed result', async () => {
  const file = new File(['input'], 'sample.wav');
  const first = new Blob(['default cleanup']);
  const second = new Blob(['with hum removal']);
  vi.mocked(apiFetch)
    .mockResolvedValueOnce({ blob: async () => first } as Response)
    .mockResolvedValueOnce({ blob: async () => second } as Response);
  render(<AudioFileTool tool="cleanup" />);
  fireEvent.change(screen.getByLabelText('Upload audio'), { target: { files: [file] } });
  const toggle = screen.getByRole('switch', { name: 'Remove mains hum (50/60 Hz)' });
  expect(toggle).not.toBeChecked();
  fireEvent.click(screen.getByText('Denoise'));
  await screen.findByText('Save as…');
  expect((vi.mocked(apiFetch).mock.calls[0][1]!.body as FormData).has('remove_hum')).toBe(false);
  fireEvent.click(toggle);
  expect(toggle).toBeChecked();
  expect(screen.queryByText('Save as…')).toBeNull();
  fireEvent.click(screen.getByText('Denoise'));
  fireEvent.click(await screen.findByText('Save as…'));
  expect((vi.mocked(apiFetch).mock.calls[1][1]!.body as FormData).get('remove_hum')).toBe('true');
  expect(saveLocalFile).toHaveBeenCalledWith(second, 'sample-cleanup.wav');
  await waitFor(() => expect(toggle).toBeEnabled());
  fireEvent.click(toggle);
  expect(screen.queryByText('Save as…')).toBeNull();
});
