import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import i18n from '@/i18n';
import { KeyboardCheatsheet } from './keyboard-cheatsheet';

it('lists the Stories timeline keys', () => {
  render(<KeyboardCheatsheet open onOpenChange={() => {}} />);
  expect(screen.getByText(i18n.t('keyboard.stories'))).toBeTruthy();
  for (const key of ['story_play', 'story_mark', 'story_split', 'story_range', 'story_clear_range'])
    expect(screen.getByText(i18n.t(`keyboard.${key}`))).toBeTruthy();
});
