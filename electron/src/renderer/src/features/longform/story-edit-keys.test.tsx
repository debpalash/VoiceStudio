import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import i18n from '@/i18n';

vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));
vi.mock('./story-preview', () => ({ previewStoryLine: vi.fn() }));
vi.mock('./story-stems', () => ({ StoryStems: () => null }));
vi.mock('@/components/pipeline-failure', () => ({ PipelineFailure: () => null }));

import { StoryEditor } from './story-editor';
import { blankLongformDraft, type Draft } from './longform-session';

function editor(lines: Draft['lines']) {
  const onChange = vi.fn();
  const draft = { ...blankLongformDraft(), lines };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StoryEditor draft={draft} profiles={[]} disabled={false} onChange={onChange} />
    </QueryClientProvider>,
  );
  return onChange;
}

it('splits a line at its caret with Ctrl+B', () => {
  const onChange = editor([{ id: 'a', text: 'Hello there friend', profileId: null }]);
  const field = screen.getByDisplayValue('Hello there friend') as HTMLTextAreaElement;
  field.focus();
  field.setSelectionRange(11, 11);
  fireEvent.keyDown(field, { key: 'b', ctrlKey: true });
  const lines = onChange.mock.calls.at(-1)?.[0].lines;
  expect(lines.map((l: { text: string }) => l.text)).toEqual(['Hello there', 'friend']);
});

it('marks a line for review from its actions', () => {
  const onChange = editor([{ id: 'a', text: 'Hello there', profileId: null }]);
  fireEvent.click(screen.getByRole('button', { name: i18n.t('stories.markLine') }));
  expect(onChange.mock.calls.at(-1)?.[0].lines[0].marked).toBe(true);
});
