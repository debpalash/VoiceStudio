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

it.each([
  ['They moved to version 2.5 in the spring. It was late.', 'They moved to version 2.5 in the spring.'],
  ['We waited there. Then Dr. Smith opened the door for us.', 'We waited there.'],
  ['He said "We are leaving." She stayed on.', 'He said "We are leaving."'],
  ['i went home. then i slept', 'i went home.'],
  ['Yes. I went home then. i slept', 'Yes.'],
  ['i slept then. i went. Yes it is', 'i slept then. i went.'],
  ['One. Two and three. Four and five and six. Seven.', 'One. Two and three.'],
  ['Then she said. ', 'Then she'],
  ['I called Mrs. Robinson', 'I called'],
  ['Mr. Robinson', 'Mr.'],
  ['Mr. Robinson ', 'Mr.'],
  ['  Mr. Robinson', '  Mr.'],
  ['(Yes.)\u0301 Then we left.', '(Yes.)\u0301 Then'],
])('splits a cue between its sentences: %s', (text, first) => {
  expect(text.slice(0, bestSplitPoint(text))).toBe(first);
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
