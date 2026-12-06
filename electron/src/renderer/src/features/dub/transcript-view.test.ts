import { expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useListForOpenLine, type TranscriptView } from './transcript-view';

it('returns to the list when a line is opened while the Timeline view shows', () => {
  const showList = vi.fn();
  const { rerender } = renderHook(
    ({ view, openId }: { view: TranscriptView; openId: string | null }) =>
      useListForOpenLine(view, openId, showList),
    { initialProps: { view: 'timeline', openId: null } },
  );
  expect(showList).not.toHaveBeenCalled();
  // The picture's Edit, an issue's Fix or Review opens line 4.
  rerender({ view: 'timeline', openId: '4' });
  expect(showList).toHaveBeenCalledWith('4');
});

it('leaves the list alone, and the timeline alone when nothing opens', () => {
  const showList = vi.fn();
  const { rerender } = renderHook(
    ({ view, openId }: { view: TranscriptView; openId: string | null }) =>
      useListForOpenLine(view, openId, showList),
    { initialProps: { view: 'list', openId: '1' } },
  );
  rerender({ view: 'list', openId: '2' });
  rerender({ view: 'timeline', openId: '2' });
  expect(showList).not.toHaveBeenCalled();
});
