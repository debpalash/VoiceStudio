import { render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import '@/i18n';

vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({ activeTts: null }) }));
vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));
vi.mock('./story-preview', () => ({ previewStoryLine: vi.fn() }));
vi.mock('./story-stems', () => ({ StoryStems: () => <div data-testid="stems" /> }));
vi.mock('@/components/pipeline-failure', () => ({ PipelineFailure: () => null }));

import { StoryEditor } from './story-editor';
import { blankLongformDraft } from './longform-session';

it('lets the editor grow inside the page scroller instead of clipping to its own box', () => {
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'only', text: 'A single line of story.', profileId: null }];
  const { container } = render(
    <StoryEditor draft={draft} profiles={[]} disabled={false} onChange={() => {}} />,
  );
  const editor = container.querySelector('[data-slot="story-editor"]');
  expect(editor).not.toBeNull();
  expect(editor).toHaveClass('flex-1');
  expect(editor).not.toHaveClass('min-h-0');
});

it('shows the inspector by the editor width, not the window width', () => {
  // Display scaling shrinks the window's CSS width: a 1920-pixel screen at
  // 150% is 1280 wide, and the old window breakpoint hid the inspector there.
  const draft = blankLongformDraft();
  draft.lines = [{ id: 'only', text: 'A single line of story.', profileId: null }];
  const { container } = render(
    <StoryEditor draft={draft} profiles={[]} disabled={false} onChange={() => {}} />,
  );
  expect(container.querySelector('[data-slot="story-editor"]')).toHaveClass('@container/editor');
  const inspector = container.querySelector('[data-slot="story-inspector"]');
  expect(inspector).toHaveClass('@min-[40rem]/editor:block');
  expect(inspector?.className).not.toMatch(/(^|\s)xl:/);
});

it('only offers stems once a story has lines', () => {
  const draft = blankLongformDraft();
  const props = { profiles: [], disabled: false, onChange: () => {} };
  const view = render(<StoryEditor draft={{ ...draft, lines: [] }} {...props} />);
  expect(view.queryByTestId('stems')).toBeNull();
  const lines = [{ id: 'first', text: 'Hello', profileId: null }];
  view.rerender(<StoryEditor draft={{ ...draft, lines }} {...props} />);
  expect(view.getByTestId('stems')).toBeVisible();
});
