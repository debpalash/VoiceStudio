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
    { id: 'c', text: 'Three', text_original: 'Three', start: 10, end: 11 },
  ];
  const onEdit = vi.fn();
  const props = { segments, playbackSource: 'dub-preview', disabled: false, onEdit };
  const playback = {
    es: { a: { start: 2, end: 8 }, b: { start: 9, end: 12 } },
    fr: { a: { start: 2, end: 5 }, b: { start: 6, end: 9 } },
  };
  const bounds = (track: string) => (cue: DubSegment) => cuePlaybackBounds(playback, track, cue);
  const { rerender } = render(<DubMonitorCue {...props} playbackBounds={bounds('es')} />);
  const edit = (id: string) => {
    onEdit.mockClear();
    fireEvent.click(screen.getByRole('button'));
    expect(onEdit).toHaveBeenCalledExactlyOnceWith(id);
  };
  const seek = (time: number) => act(() => publishPlaybackClock('dub-preview', time, 14));
  edit('a');
  seek(7);
  edit('a');
  rerender(<DubMonitorCue {...props} playbackBounds={bounds('fr')} />);
  edit('b');
  rerender(<DubMonitorCue {...props} playbackBounds={bounds('original')} />);
  edit('b');
  seek(5.5);
  edit('b');
  seek(14);
  edit('c');
  rerender(
    <DubMonitorCue
      {...props}
      segments={[
        ...segments.slice(1),
        { id: 'inserted', text: 'Draft only', text_original: 'Draft only', start: 8, end: 11 },
      ]}
      playbackBounds={bounds('es')}
      publishedCues={playback.es}
    />,
  );
  seek(3);
  expect(screen.getByRole('button', { name: 'clone.edit' }).hasAttribute('disabled')).toBe(true);
  expect(screen.queryByRole('heading')).toBeNull();
  seek(9.5);
  edit('b');
});
