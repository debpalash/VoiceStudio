import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

import { RecordingInputs } from './recording-inputs';
import type { UseRecording } from '@/hooks/use-recording';

afterEach(cleanup);

function rec(overrides: Partial<UseRecording> = {}): UseRecording {
  return {
    isRecording: false,
    isStarting: false,
    seconds: 0,
    captureSource: 'microphone',
    setCaptureSource: vi.fn(),
    systemAudio: 'supported',
    inputs: [],
    selectedInputId: '',
    setSelectedInputId: vi.fn(),
    channelMode: 'auto',
    setChannelMode: vi.fn(),
    level: 0,
    start: vi.fn(),
    stop: vi.fn(),
    ...overrides,
  };
}

it('offers no source choice unless the recorder opts in (#4707)', () => {
  render(<RecordingInputs rec={rec({ captureSource: 'system' })} />);
  expect(screen.queryByText('recording.source')).toBeNull();
  expect(screen.getByText('recording.input_device')).toBeTruthy();
});

it('explains why system audio is unavailable on Linux (#4707)', () => {
  render(<RecordingInputs rec={rec({ systemAudio: 'linux' })} allowSystemAudio />);
  expect(screen.getByText('recording.source')).toBeTruthy();
  expect(screen.getByText('recording.system_audio_linux')).toBeTruthy();
  expect(screen.getByText('recording.input_device')).toBeTruthy();
});

it('replaces the device choice with a playback hint for system audio (#4707)', () => {
  render(<RecordingInputs rec={rec({ captureSource: 'system' })} allowSystemAudio />);
  expect(screen.getByText('recording.system_audio_hint')).toBeTruthy();
  expect(screen.queryByText('recording.input_device')).toBeNull();
});

it('looks as before while the setting is off', () => {
  render(<RecordingInputs rec={rec({ systemAudio: 'off' })} allowSystemAudio />);
  expect(screen.queryByText('recording.source')).toBeNull();
  expect(screen.getByText('recording.input_device')).toBeTruthy();
});
