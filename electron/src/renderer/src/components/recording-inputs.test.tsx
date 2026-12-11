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
    inputs: [],
    selectedInputId: '',
    setSelectedInputId: vi.fn(),
    channelMode: 'auto',
    setChannelMode: vi.fn(),
    source: 'microphone',
    setSource: vi.fn(),
    systemAudio: 'supported',
    level: 0,
    start: vi.fn(),
    stop: vi.fn(),
    ...overrides,
  };
}

it('shows no source choice outside voice-clone references (#4707)', () => {
  render(<RecordingInputs rec={rec()} />);
  expect(screen.queryByText('recording.source')).toBeNull();
  expect(screen.getByText('recording.input_device')).toBeTruthy();
});

it('explains why system audio is unavailable on Linux (#4707)', () => {
  render(<RecordingInputs rec={rec({ systemAudio: 'linux' })} showSource />);
  expect(screen.getByText('recording.source')).toBeTruthy();
  expect(screen.getByText('recording.system_audio_linux')).toBeTruthy();
  expect(screen.getByText('recording.input_device')).toBeTruthy();
});

it('replaces the device choice with a playback hint for system audio (#4707)', () => {
  render(<RecordingInputs rec={rec({ source: 'system' })} showSource />);
  expect(screen.getByText('recording.system_audio_hint')).toBeTruthy();
  expect(screen.queryByText('recording.input_device')).toBeNull();
});
