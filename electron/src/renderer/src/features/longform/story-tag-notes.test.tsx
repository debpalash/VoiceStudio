import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import '@/i18n';
import type { EngineBackend } from '@/lib/api/types';
import { TAGS } from '@/lib/languages';
import { StoryTagsMenu, UnsupportedTagNotes } from './story-tag-notes';

const engine = {
  id: 'omnivoice',
  display_name: 'OmniVoice',
  expression_caps: { emotion: 'none', tags: TAGS },
} as unknown as EngineBackend;

it('swaps or removes a tag the engine would read aloud', () => {
  const onChange = vi.fn();
  render(
    <UnsupportedTagNotes
      text="[frustrated] Why?"
      tags={[{ tag: '[frustrated]', suggestions: ['[sigh]'] }]}
      disabled={false}
      onChange={onChange}
    />,
  );
  screen.getByText(/Unrecognized tag \[frustrated\]/);
  fireEvent.click(screen.getByRole('button', { name: 'Replace with [sigh]' }));
  fireEvent.click(screen.getByRole('button', { name: 'Remove [frustrated]' }));
  expect(onChange.mock.calls).toEqual([['[sigh] Why?'], ['Why?']]);
});

it('lists every tag the engine performs and inserts the chosen one', async () => {
  const insert = vi.fn();
  render(<StoryTagsMenu engine={engine} target="Line 1 of 2" disabled={false} insert={insert} />);
  fireEvent.click(screen.getByRole('button', { name: 'Emotion · Reactions' }));
  await screen.findByText('Line 1 of 2');
  for (const tag of TAGS) screen.getByText(tag);
  fireEvent.click(screen.getByText('[sigh]'));
  expect(insert).toHaveBeenCalledWith('[sigh]');
});
