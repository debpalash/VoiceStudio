import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { publishPlaybackClock, resetPlaybackClock } from '@/lib/audio/playback-clock';
import type { DubSegment } from './dub-session';
import { DubMonitorCue } from './dub-monitor-cue';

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
      fit_status: { status: 'fits', placed_start: 2, placed_end: 8 },
    },
    {
      id: 'b',
      text: 'Two',
      text_original: 'Two',
      start: 6,
      end: 9,
      fit_status: { status: 'fits', placed_start: 9, placed_end: 12 },
    },
  ];
  const onEdit = vi.fn();
  const props = { segments, disabled: false, onEdit };
  const { rerender } = render(<DubMonitorCue {...props} dubbed />);
  const edit = () => fireEvent.click(screen.getByRole('button'));
  const seek = (time: number) => act(() => publishPlaybackClock('dub-preview', time, 14));
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('a');
  seek(7);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('a');
  rerender(<DubMonitorCue {...props} dubbed={false} />);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
  seek(5.5);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
  seek(14);
  edit();
  expect(onEdit).toHaveBeenLastCalledWith('b');
});
