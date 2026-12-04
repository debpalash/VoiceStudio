import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { blankLongformDraft, replaceLongformDraft, type Draft } from './longform-session';
import { textEditedLine, useStoryHistory } from './story-history';

const line = (id: string, text: string) => ({ id, text, profileId: null });

function setup(initial: Draft['lines']) {
  let draft: Draft = { ...blankLongformDraft(), lines: initial };
  const hook = renderHook(
    ({ d }) =>
      useStoryHistory(
        d,
        (patch) => {
          draft = { ...draft, ...patch };
          hook.rerender({ d: draft });
        },
        true,
      ),
    { initialProps: { d: draft } },
  );
  const edit = (lines: Draft['lines']) => {
    draft = { ...draft, lines };
    hook.rerender({ d: draft });
  };
  const update = (patch: Partial<Draft>) => {
    draft = { ...draft, ...patch };
    hook.rerender({ d: draft });
  };
  return { hook, edit, update, current: () => draft };
}

it('undoes and redoes a structural edit', () => {
  const a = line('a', 'One');
  const b = line('b', 'Two');
  const { hook, edit, current } = setup([a, b]);
  edit([a]);
  expect(hook.result.current.canUndo).toBe(true);
  act(() => hook.result.current.undo());
  expect(current().lines.map((l) => l.id)).toEqual(['a', 'b']);
  expect(hook.result.current.canRedo).toBe(true);
  act(() => hook.result.current.redo());
  expect(current().lines.map((l) => l.id)).toEqual(['a']);
});

it('counts typing in one line as one step', () => {
  vi.useFakeTimers();
  const { hook, edit, current } = setup([line('a', '')]);
  edit([line('a', 'H')]);
  edit([line('a', 'Hi')]);
  edit([line('a', 'Hi!')]);
  act(() => hook.result.current.undo());
  expect(current().lines[0].text).toBe('');
  expect(hook.result.current.canUndo).toBe(false);
  vi.useRealTimers();
});

it('starts a fresh history when New, Open or a dub replaces the story', () => {
  const { hook, edit } = setup([line('a', 'One')]);
  edit([line('a', 'One'), line('b', 'Two')]);
  expect(hook.result.current.canUndo).toBe(true);
  // New: an empty story with no project, as unsaved as the one it replaces.
  replaceLongformDraft('stories', blankLongformDraft());
  edit([]);
  expect(hook.result.current.canUndo).toBe(false);
});

it('keeps the history through a first save, which only gives the story a project', () => {
  const { hook, edit, update, current } = setup([line('a', 'One')]);
  edit([line('a', 'One'), line('b', 'Two')]);
  update({ projectId: 'saved' });
  edit([line('a', 'One'), line('b', 'Two'), line('c', 'Three')]);
  expect(current().projectId).toBe('saved');
  act(() => hook.result.current.undo());
  act(() => hook.result.current.undo());
  expect(current().lines.map((l) => l.id)).toEqual(['a']);
});

it('leaves Ctrl+Z inside a text field to the field', () => {
  const { hook, edit, current } = setup([line('a', 'One'), line('b', 'Two')]);
  edit([line('a', 'One')]);
  const field = document.createElement('textarea');
  document.body.append(field);
  act(() => {
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }));
  });
  expect(current().lines).toHaveLength(1);
  act(() => {
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }),
    );
  });
  expect(current().lines).toHaveLength(2);
  field.remove();
  expect(hook.result.current.canRedo).toBe(true);
});

it('finds a text-only edit of a single line', () => {
  expect(textEditedLine([line('a', 'x')], [line('a', 'y')])).toBe('a');
  expect(textEditedLine([line('a', 'x')], [{ ...line('a', 'x'), speed: 1.2 }])).toBeNull();
  expect(
    textEditedLine([line('a', 'x'), line('b', 'y')], [line('b', 'y'), line('a', 'x')]),
  ).toBeNull();
});
