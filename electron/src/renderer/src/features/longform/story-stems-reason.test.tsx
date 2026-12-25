import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { blankLongformDraft, type Draft } from './longform-session';
import { StoryStems } from './story-stems';

vi.mock('react-i18next', async (original) => ({
  ...(await original<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

const stems = (text: string, voice: string) => {
  const line = { id: 'l1', text, character: null, profileId: null } as never;
  const draft: Draft = { ...blankLongformDraft(), lines: [line], voice };
  render(<StoryStems draft={draft} profiles={[{ id: 'v1' }]} disabled={false} />);
  return screen.getByRole('button', { name: 'stories.stems' });
};

it.each([
  ['Hello', '', 'audiobook.blocked.voice'],
  ['  ', 'v1', 'audiobook.blocked.no_lines'],
  ['# Chapter one', 'v1', 'audiobook.blocked.no_lines'],
  ['[pause 1s]', 'v1', 'audiobook.blocked.no_lines'],
  ['[voice:v1]', 'v1', 'audiobook.blocked.no_lines'],
])('says why stems cannot be made for %j with voice %j', (text, voice, reason) => {
  const button = stems(text, voice);
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription(reason);
});

it('leaves stems usable once every line has a voice', () => {
  expect(stems('Hello', 'v1')).toBeEnabled();
});
