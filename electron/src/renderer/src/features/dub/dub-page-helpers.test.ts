import { expect, it } from 'vitest';
import { allSegmentsSelected, bestSplitPoint, hasNarrationSources, pruneSelection } from './dub-page-helpers';

it('never splits inside a grapheme', () => {
  const point = bestSplitPoint('😀猫');
  expect(point).toBe(2);
  expect(bestSplitPoint('👨‍👩‍👧‍👦猫')).toBe('👨‍👩‍👧‍👦'.length);
});

it('leaves a single-grapheme cue intact', () => {
  expect(bestSplitPoint('😀')).toBe(-1);
  expect(bestSplitPoint('a')).toBe(-1);
});

it('prunes deleted cue ids from the selection', () => {
  expect([...pruneSelection(new Set(['a', 'gone']), [{ id: 'a' }, { id: 'b' }])]).toEqual(['a']);
});

it('All is selected only when every live cue is selected', () => {
  expect(allSegmentsSelected(new Set(['gone']), [{ id: 'a' }])).toBe(false);
  expect(allSegmentsSelected(new Set(['a', 'gone']), [{ id: 'a' }])).toBe(true);
  expect(allSegmentsSelected(new Set(), [])).toBe(false);
});

it('narration badge needs a non-empty source list', () => {
  expect(hasNarrationSources({ source_ids: [] })).toBe(false);
  expect(hasNarrationSources({})).toBe(false);
  expect(hasNarrationSources({ source_ids: ['x'] })).toBe(true);
});
