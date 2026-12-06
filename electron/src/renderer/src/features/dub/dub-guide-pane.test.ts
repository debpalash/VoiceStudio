import { expect, it } from 'vitest';
import { guidePane } from './dub-inspector';

it('opens each guide step’s pane', () => {
  expect(guidePane('source')).toBe('source');
  expect(guidePane('text')).toBe('text');
  expect(guidePane('voice', { voiceReady: false })).toBe('cast');
  expect(guidePane('voice', { voiceReady: true, scriptReady: true })).toBe('cast');
  expect(guidePane('audio')).toBeUndefined();
});

it('sends Voice to the Text pane when only the narration script is missing', () => {
  expect(guidePane('voice', { voiceReady: true, scriptReady: false })).toBe('text');
});
