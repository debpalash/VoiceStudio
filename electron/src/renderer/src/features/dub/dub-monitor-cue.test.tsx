import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { publishPlaybackClock, resetPlaybackClock } from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { DubMonitorCue } from './dub-monitor-cue';
import { cuePlaybackBounds } from './dub-cue-playback';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, p?: { number: number }) => (p ? String(p.number) : key),
  }),
}));

afterEach(() => {
  cleanup();
  resetPlaybackClock('dub-preview');
});

it('edits the line heard at the playhead, including across gaps and fitted takes', () => {
  const segments: DubSegment[] = [
    {
      id: 'a',
      text: 'One',
      text_original: 'One',
      start: 2,
      end: 5,
    },
    {
      id: 'b',
      text: 'Two',
      text_original: 'Two',
      start: 6,
      end: 9,
    },
  ];
  const onEdit = vi.fn();
  const props = { segments, disabled: false, onEdit };
  const playback = {
    es: { a: { start: 2, end: 8 }, b: { start: 9, end: 12 } },
    fr: { a: { start: 2, end: 5 }, b: { start: 6, end: 9 } },
  };
  const bounds = (track: string) => (cue: DubSegment) => cuePlaybackBounds(playback, track, cue);
  const { rerender } = render(<DubMonitorCue {...props} playbackBounds={bounds('es')} />);
  const edit = () => fireEvent.click(screen.getByRole('button'));
  const seek = (time: number) => act(() => publishPlaybackClock('dub-preview', time, 14));
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('a');
  seek(7);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('a');
  rerender(<DubMonitorCue {...props} playbackBounds={bounds('fr')} />);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
  rerender(<DubMonitorCue {...props} playbackBounds={bounds('original')} />);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
  seek(5.5);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
  seek(14);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
});
