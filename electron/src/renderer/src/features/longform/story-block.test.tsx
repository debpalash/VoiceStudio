import { fireEvent, render as renderUi, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';
import i18n from '@/i18n';

vi.mock('@/components/waveform-player', () => ({ WaveformPlayer: () => null }));
vi.mock('./story-preview', () => ({ previewStoryLine: vi.fn() }));
vi.mock('./story-stems', () => ({ StoryStems: () => null }));
vi.mock('@/components/pipeline-failure', () => ({ PipelineFailure: () => null }));

import { sameStoryBlock } from './story-block';
import { storyTimingKey, timingContext } from './story-timeline-model';
import { speakerChangeFlags, StoryEditor } from './story-editor';
import { castColor } from './cast-color';
import { blankLongformDraft, type Draft } from './longform-session';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactElement, ReactNode } from 'react';

// The voice list searches the gallery; keep it offline and pending here.
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  apiJson: vi.fn(() => new Promise(() => {})),
}));
function Queries({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
}
const render = (ui: ReactElement) => renderUi(ui, { wrapper: Queries });

const profiles = [
  { id: 'p1', name: 'Ava' },
  { id: 'p2', name: 'Ben' },
];

function draftWith(lines: Draft['lines'], cast: Draft['cast'] = []) {
  const draft = blankLongformDraft();
  draft.lines = lines;
  draft.cast = cast;
  return draft;
}

it('renders a chapter line as a compact heading without voice controls', () => {
  const draft = draftWith([
    { id: 'h', text: '# The Lamp', profileId: null },
    { id: 'l', text: 'It flickered.', profileId: null },
  ]);
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />,
  );
  const [heading, line] = Array.from(container.querySelectorAll('[data-slot="story-block"]'));
  expect(heading).toHaveAttribute('data-kind', 'heading');
  const title = within(heading as HTMLElement).getByRole('textbox', {
    name: i18n.t('stories.chapterHeading'),
  });
  expect(title).toHaveAttribute('rows', '1');
  // Chapter markers are not spoken: no speaker/voice/tone chips, no audition.
  expect(within(heading as HTMLElement).queryByRole('button', { name: /Speaker/ })).toBeNull();
  expect(
    within(heading as HTMLElement).queryByRole('button', { name: i18n.t('stories.preview') }),
  ).toBeNull();
  expect(line).toHaveAttribute('data-kind', 'line');
});

it('auto-sizes line text instead of a tall resizable box', () => {
  const draft = draftWith([{ id: 'l', text: 'One line.', profileId: null }]);
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />);
  const input = screen.getByRole('textbox', { name: i18n.t('stories.linePlaceholder') });
  const classes = input.className.split(' ');
  expect(classes).toContain('field-sizing-content');
  expect(classes).toContain('resize-none');
  expect(classes).not.toContain('resize-y');
  expect(classes).not.toContain('min-h-24');
});

it('keeps default voice and speed in the toolbar and shows only overrides under the text', () => {
  const draft = draftWith(
    [
      { id: 'a', text: 'Hello.', profileId: null, character: 'mara' },
      { id: 'b', text: 'Hi.', profileId: 'p2', speed: 1.25 },
    ],
    [{ id: 'mara', name: 'Mara', profileId: 'p1' }],
  );
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />,
  );
  const [first, second] = Array.from(
    container.querySelectorAll<HTMLElement>('[data-slot="story-block"]'),
  );
  // No stray "?" separator and no stacked disclosure rows.
  expect(first.textContent).not.toContain('?');
  expect(first.querySelector('details')).toBeNull();
  within(first).getByRole('button', {
    name: i18n.t('stories.speakerChip', { name: 'Mara' }),
  });
  // Inherited from Mara's cast voice.
  within(first).getByRole('button', { name: i18n.t('stories.voiceChip', { name: 'Ava' }) });
  const firstTone = within(first).getByRole('button', {
    name: i18n.t('stories.toneChip', { speed: '1.00×' }),
  });
  expect(firstTone.textContent).toBe('');

  within(second).getByRole('button', {
    name: i18n.t('stories.speakerChip', { name: i18n.t('stories.speakerNone') }),
  });
  within(second).getByRole('button', { name: i18n.t('stories.voiceChip', { name: 'Ben' }) });
  const secondTone = within(second).getByRole('button', {
    name: i18n.t('stories.toneChip', { speed: '1.25×' }),
  });
  expect(secondTone.textContent).toBe('1.25×');

  const toolbar = (block: HTMLElement) =>
    within(block).getByRole('toolbar', { name: i18n.t('stories.lineActions') });
  expect(first.querySelector('[data-slot="line-overrides"]')).toBeNull();
  expect(toolbar(first).contains(firstTone)).toBe(true);
  const overrides = second.querySelector<HTMLElement>('[data-slot="line-overrides"]');
  expect(overrides?.contains(secondTone)).toBe(true);
  expect(toolbar(second).contains(secondTone)).toBe(false);
});

it('names the speaker on every line and tints its bar with the cast colour', () => {
  const lines: Draft['lines'] = [
    { id: 'a', text: 'One.', profileId: null, character: 'mara' },
    { id: 'b', text: 'Two.', profileId: null, character: 'mara' },
    { id: 'c', text: 'Three.', profileId: null, character: 'ben' },
    { id: 'h', text: '# Two', profileId: null },
    { id: 'd', text: 'Four.', profileId: null, character: 'ben' },
    { id: 'e', text: 'Five.', profileId: null },
  ];
  expect(speakerChangeFlags(lines)).toEqual([true, false, true, false, true, true]);
  const cast = [
    { id: 'mara', name: 'Mara', profileId: null },
    { id: 'ben', name: 'Ben', profileId: null },
  ];
  const { container } = render(
    <StoryEditor
      draft={draftWith(lines, cast)}
      profiles={profiles}
      disabled={false}
      onChange={vi.fn()}
    />,
  );
  const blocks = Array.from(
    container.querySelectorAll<HTMLElement>('[data-slot="story-block"][data-kind="line"]'),
  );
  const speaker = (block: HTMLElement) =>
    within(block).getByRole('button', { name: /^Speaker|Mara|Ben/ });
  // Every line names its speaker, also when it repeats the one above.
  for (const block of blocks.slice(0, 4))
    expect(speaker(block).className).not.toContain('opacity-0');
  const bar = (block: HTMLElement) =>
    block.querySelector<HTMLElement>('[data-slot="speaker-bar"]')?.style.backgroundColor;
  expect(bar(blocks[0])).toBe(bar(blocks[1]));
  expect(bar(blocks[2])).not.toBe(bar(blocks[0]));
  expect(bar(blocks[4])).toBe('');
});

it('names a removed voice profile as unavailable instead of a fallback voice', () => {
  const draft = draftWith(
    [
      { id: 'a', text: 'Hello.', profileId: 'gone' },
      { id: 'b', text: 'Hi.', profileId: null, character: 'mara' },
    ],
    [{ id: 'mara', name: 'Mara', profileId: 'also-gone' }],
  );
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />,
  );
  const unavailable = i18n.t('stories.voiceChip', { name: i18n.t('modelSettings.unavailable') });
  for (const block of container.querySelectorAll<HTMLElement>('[data-slot="story-block"]')) {
    within(block).getByRole('button', { name: unavailable });
  }
});

it('assigns a speaker from the chip popover', async () => {
  const onChange = vi.fn();
  const draft = draftWith(
    [{ id: 'a', text: 'Hello.', profileId: null }],
    [{ id: 'mara', name: 'Mara', profileId: null }],
  );
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />);
  fireEvent.click(
    screen.getByRole('button', {
      name: i18n.t('stories.speakerChip', { name: i18n.t('stories.speakerNone') }),
    }),
  );
  const choices = await screen.findByRole('group', { name: i18n.t('stories.speaker') });
  fireEvent.click(within(choices).getByRole('button', { name: 'Mara' }));
  expect(onChange).toHaveBeenCalledWith({
    lines: [{ id: 'a', text: 'Hello.', profileId: null, character: 'mara' }],
  });
});

it('keeps line actions in a labelled toolbar that appears on hover and keyboard focus', () => {
  const onChange = vi.fn();
  const draft = draftWith([
    { id: 'a', text: 'First.', profileId: null },
    { id: 'b', text: 'Second.', profileId: null },
  ]);
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />);
  const toolbars = screen.getAllByRole('toolbar', { name: i18n.t('stories.lineActions') });
  expect(toolbars).toHaveLength(2);
  const classes = toolbars[1].className.split(' ');
  // Hidden and click-through until the pointer reaches ⋯ or keyboard focus
  // enters: hovering or typing in the line never puts buttons over its words.
  expect(classes).toEqual(
    expect.arrayContaining([
      'pointer-events-none',
      'opacity-0',
      'group-hover/actions:opacity-100',
      'focus-within:opacity-100',
    ]),
  );
  expect(classes).not.toContain('group-hover/block:opacity-100');
  // Nor does the hidden toolbar's box, through its container, catch the pointer.
  const actions = toolbars[1].closest('[data-slot="line-actions"]')!;
  expect(actions.className.split(' ')).toEqual(
    expect.arrayContaining(['group/actions', 'pointer-events-none']),
  );
  expect(actions.className.split(' ')).not.toContain('gap-0.5');
  expect(classes).not.toContain('group-focus-within/block:opacity-100');
  // The row keeps an empty end strip for ⋯, wider than the text's own padding.
  const row = toolbars[1].closest('[data-slot="story-block"]')!;
  expect(row.className.split(' ')).toContain('pe-9');
  const more = within(row as HTMLElement).getAllByRole('button', {
    name: i18n.t('stories.lineActions'),
  })[0];
  fireEvent.click(more);
  expect(toolbars[1].className.split(' ')).toContain('pointer-events-auto');
  for (const key of ['preview', 'insertPause', 'moveUp', 'moveDown', 'removeLine'])
    within(toolbars[1]).getByRole('button', { name: i18n.t(`stories.${key}`) });
  expect(
    within(toolbars[0]).getByRole('button', { name: i18n.t('stories.moveUp') }),
  ).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(within(toolbars[1]).getByRole('button', { name: i18n.t('stories.moveUp') }));
  expect(onChange.mock.calls[0][0].lines.map((line: { id: string }) => line.id)).toEqual([
    'b',
    'a',
  ]);
});

it('keeps the narrator neutral so colours mark the characters', () => {
  const cast = [
    { id: 'narrator', name: 'Narrator', profileId: null },
    { id: 'mara', name: 'Mara', profileId: null },
  ];
  expect(castColor(cast, 'narrator')).toBeUndefined();
  expect(castColor(cast, 'mara')).toBe(castColor([cast[1]], 'mara'));
});

it('folds the auto-cast panel away after casting and keeps the result visible', () => {
  const draft = draftWith([]);
  draft.importText = 'MARA: Hello.\nBEN: Hi.';
  const onChange = vi.fn();
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />,
  );
  const panel = container.querySelector('details')!;
  expect(panel.open).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: i18n.t('stories.autocast') }));
  expect(onChange).toHaveBeenCalled();
  expect(panel.open).toBe(false);
  expect(screen.getByRole('status').textContent).not.toBe('');
});

it('offers to fold pronoun cast members left by older auto-casts into real speakers', () => {
  const draft = draftWith(
    [
      { id: 'a', text: 'Very good.', profileId: null, character: 'jan' },
      { id: 'b', text: 'Indeed.', profileId: null, character: 'she' },
    ],
    [
      { id: 'jan', name: 'Jan', profileId: null },
      { id: 'she', name: 'She', profileId: null },
    ],
  );
  const onChange = vi.fn();
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />);
  screen.getByText(i18n.t('stories.pronounCast', { names: 'She' }));
  fireEvent.click(screen.getByRole('button', { name: i18n.t('stories.pronounCastFix') }));
  expect(onChange).toHaveBeenCalledWith({
    cast: [draft.cast[0]],
    lines: [draft.lines[0], { ...draft.lines[1], character: 'jan' }],
  });
});

it('re-renders only the edited row, and an unrendered row still edits the current draft', () => {
  const lines = [
    { id: 'a', text: 'First.', profileId: null },
    { id: 'b', text: 'Second.', profileId: null },
  ];
  let draft = draftWith(lines);
  const onChange = vi.fn((patch: Partial<Draft>) => {
    draft = { ...draft, ...patch };
  });
  const view = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />,
  );
  const second = () =>
    screen.getAllByRole('textbox', { name: i18n.t('stories.linePlaceholder') })[1];
  fireEvent.change(screen.getAllByRole('textbox', { name: i18n.t('stories.linePlaceholder') })[0], {
    target: { value: 'First, edited.' },
  });
  view.rerender(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />,
  );
  // Row b kept its handlers from the first render; they must not undo row a's edit.
  fireEvent.change(second(), { target: { value: 'Second, edited.' } });
  expect(onChange).toHaveBeenLastCalledWith({
    lines: [
      { id: 'a', text: 'First, edited.', profileId: null },
      { id: 'b', text: 'Second, edited.', profileId: null },
    ],
  });
});

it('shows the focused line in the inspector and edits it there', () => {
  const draft = draftWith(
    [
      { id: 'a', text: 'Hello there.', profileId: null, character: 'jan' },
      { id: 'b', text: 'Hi.', profileId: null },
    ],
    [{ id: 'jan', name: 'Jan', profileId: null }],
  );
  const onChange = vi.fn();
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />);
  const inspector = screen.getByRole('complementary', { name: i18n.t('stories.inspector') });
  within(inspector).getByText(i18n.t('stories.inspectorEmpty'));
  fireEvent.focus(screen.getAllByRole('textbox', { name: i18n.t('stories.linePlaceholder') })[1]);
  within(inspector).getByText(i18n.t('stories.lineOf', { index: 2, count: 2 }));
  const speakers = within(inspector).getByRole('group', { name: i18n.t('stories.speaker') });
  fireEvent.click(within(speakers).getByRole('button', { name: 'Jan' }));
  expect(onChange).toHaveBeenCalledWith({
    lines: [draft.lines[0], { ...draft.lines[1], character: 'jan' }],
  });
});

it('treats a row as unchanged unless its own data, the cast or book speed changes', () => {
  const draft = draftWith([{ id: 'a', text: 'Hi.', profileId: null }]);
  const props = {
    line: draft.lines[0],
    index: 0,
    count: 1,
    draft,
    profiles,
    disabled: false,
    canMerge: false,
    canPreview: true,
    previewing: false,
    previewUrl: null,
    inputRef: () => {},
    onUpdate: () => {},
    onPreview: () => {},
    onStopPreview: () => {},
    onInsert: () => {},
    onInlineVoice: () => {},
    onMove: () => {},
    onRemove: () => {},
    onMerge: () => {},
  };
  const other = { ...draft, lines: [...draft.lines, { id: 'b', text: 'x', profileId: null }] };
  expect(sameStoryBlock(props, { ...props, draft: other, onUpdate: () => {} })).toBe(true);
  expect(sameStoryBlock(props, { ...props, line: { ...props.line, text: 'Hey.' } })).toBe(false);
  expect(sameStoryBlock(props, { ...props, draft: { ...draft, globalSpeed: 1.2 } })).toBe(false);
  expect(sameStoryBlock(props, { ...props, draft: { ...draft, cast: [] } })).toBe(false);
});

it('keeps the speed popup open while a first speed is set', () => {
  function Harness() {
    const [draft, setDraft] = useState(() =>
      draftWith([{ id: 'a', text: 'Hello.', profileId: null }]),
    );
    return (
      <StoryEditor
        draft={draft}
        profiles={profiles}
        disabled={false}
        onChange={(patch) => setDraft((d) => ({ ...d, ...patch }))}
      />
    );
  }
  render(<Harness />);
  fireEvent.click(
    screen.getByRole('button', { name: i18n.t('stories.toneChip', { speed: '1.00×' }) }),
  );
  fireEvent.change(screen.getByRole('slider', { name: i18n.t('stories.speed') }), {
    target: { value: '1.2' },
  });
  fireEvent.change(screen.getByRole('slider', { name: i18n.t('stories.speed') }), {
    target: { value: '1.3' },
  });
  expect(
    (screen.getByRole('slider', { name: i18n.t('stories.speed') }) as HTMLInputElement).value,
  ).toBe('1.3');
});

it('treats consecutive legacy lines without a speaker as one speaker', () => {
  expect(
    speakerChangeFlags([
      { id: 'a', text: 'One.', profileId: null, character: null as unknown as undefined },
      { id: 'b', text: 'Two.', profileId: null, character: null as unknown as undefined },
      { id: 'c', text: 'Three.', profileId: null },
    ]),
  ).toEqual([true, false, false]);
});

it('keeps the unassigned choice in the inspector when the cast has a Narrator', () => {
  const draft = draftWith(
    [{ id: 'a', text: 'Hello.', profileId: null, character: 'narrator' }],
    [{ id: 'narrator', name: 'Narrator', profileId: 'p1' }],
  );
  const onChange = vi.fn();
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={onChange} />);
  fireEvent.focus(screen.getByRole('textbox', { name: i18n.t('stories.linePlaceholder') }));
  const inspector = screen.getByRole('complementary', { name: i18n.t('stories.inspector') });
  const speakers = within(inspector).getByRole('group', { name: i18n.t('stories.speaker') });
  fireEvent.click(within(speakers).getByRole('button', { name: i18n.t('stories.defaultVoice') }));
  expect(onChange).toHaveBeenCalledWith({ lines: [{ ...draft.lines[0], character: undefined }] });
});

it('marks lines that sound different from the last render', () => {
  const lines = [
    { id: 'a', text: 'Hello.', profileId: null },
    { id: 'b', text: 'Hi.', profileId: null },
  ];
  const draft = {
    ...draftWith([lines[0], { ...lines[1], text: 'Hi there.' }]),
    output: 'story.m4b',
    outputScript: storyTimingKey(lines, 1, timingContext(draftWith(lines))),
  };
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />,
  );
  const marks = container.querySelectorAll('[data-slot="line-changed"]');
  expect(marks).toHaveLength(1);
  expect(marks[0].closest('[data-line-id]')?.getAttribute('data-line-id')).toBe('b');
  expect(marks[0].getAttribute('aria-label')).toBe(i18n.t('stories.lineChanged'));
});

it('marks lines whose chapter failed in the last render, unless they changed since', () => {
  const lines = [
    { id: 'h1', text: '# One', profileId: null },
    { id: 'a', text: 'Hello.', profileId: null },
    { id: 'h2', text: '# Two', profileId: null },
    { id: 'b', text: 'Hi.', profileId: null },
    { id: 'c', text: 'Bye.', profileId: null },
  ];
  const draft = {
    ...draftWith(lines.map((l) => (l.id === 'c' ? { ...l, text: 'Bye now.' } : l))),
    output: 'story.m4b',
    outputScript: storyTimingKey(lines, 1, timingContext(draftWith(lines))),
    outputChapters: [
      { title: 'One', status: 'done', duration_s: 2 },
      { title: 'Two', status: 'failed' },
    ],
  };
  const { container } = render(
    <StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={vi.fn()} />,
  );
  const failed = [...container.querySelectorAll('[data-slot="line-failed"]')];
  // c changed, so it shows the changed mark instead; Generate renders both.
  expect(failed.map((m) => m.closest('[data-line-id]')?.getAttribute('data-line-id'))).toEqual([
    'b',
  ]);
  expect(failed[0].getAttribute('aria-label')).toBe(i18n.t('stories.lineFailed'));
});

const active = vi.hoisted(() => ({
  display_name: 'CosyVoice 3',
  expression_caps: { emotion: 'direction', tags: ['[laughter]', '[breath]'] },
}));
vi.mock('@/hooks/use-engines', () => ({ useEngines: () => ({ activeTts: active }) }));

it('only offers supported reactions and can scope emotion to selected story text', () => {
  const draft = draftWith([{ id: 'a', text: 'Hello world.', profileId: null }]);
  const change = vi.fn();
  render(<StoryEditor draft={draft} profiles={profiles} disabled={false} onChange={change} />);
  const input = screen.getByDisplayValue('Hello world.') as HTMLTextAreaElement;
  input.setSelectionRange(0, 5);
  fireEvent.click(
    screen.getByRole('button', { name: i18n.t('stories.toneChip', { speed: '1.00×' }) }),
  );
  expect(screen.queryByTitle('[sigh]')).toBeNull();
  expect(screen.getByTitle('[breath]')).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('cloneEmotion.title') }));
  expect(change).toHaveBeenCalledWith({
    lines: [{ ...draft.lines[0], text: '[emotion:]Hello[emotion:] world.' }],
  });
});
