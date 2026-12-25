import { expect, it } from 'vitest';
import { blankLongformDraft, renderBody } from './longform-session';
import { storyHasSpeech, storyVoicesReady } from './story-inputs';
it('resolves character inheritance, line overrides and speed through the shared compiler', () => {
  const draft = {
    ...blankLongformDraft(),
    cast: [{ id: 'mara', name: 'Mara', profileId: 'actor' }],
    globalSpeed: 1.2,
    lines: [
      { id: '1', text: 'Inherited', profileId: null, character: 'mara' },
      { id: '2', text: 'Override', profileId: 'narrator', character: 'mara', speed: 0.8 },
    ],
  };
  expect(storyVoicesReady(draft, [{ id: 'actor' }, { id: 'narrator' }])).toBe(true);
  expect(renderBody('stories', draft)).toMatchObject({
    chapters: [
      {
        spans: [
          { voice_id: 'actor', speed: 1.2 },
          { voice_id: 'narrator', speed: 0.8 },
        ],
      },
    ],
  });
  expect(storyVoicesReady({ ...draft, voice: 'narrator' }, [{ id: 'narrator' }])).toBe(false);
});

it('ignores a removed voice on a chapter heading, which is never spoken', () => {
  const draft = {
    ...blankLongformDraft(),
    lines: [
      { id: 'h', text: '# Chapter One', profileId: 'gone' },
      { id: '1', text: 'Spoken', profileId: 'actor' },
    ],
  };
  expect(storyVoicesReady(draft, [{ id: 'actor' }])).toBe(true);
  expect(
    storyVoicesReady(
      { ...draft, lines: [draft.lines[1], { ...draft.lines[1], id: '2', profileId: 'gone' }] },
      [{ id: 'actor' }],
    ),
  ).toBe(false);
});

it.each([
  ['Hello', true],
  ['[pause 1s] Hello', true],
  ['[pause 1s]', false],
  ['[voice:v1]', false],
  ['# Chapter one', false],
  ['  ', false],
])('knows whether %j is spoken', (text, spoken) => {
  const line = { id: 'l1', text, character: null, profileId: null } as never;
  expect(storyHasSpeech({ ...blankLongformDraft(), lines: [line] })).toBe(spoken);
});
