import { useCallback, useEffect, useRef, useState } from 'react';
import type { Draft } from './longform-session';

type Snapshot = Pick<Draft, 'lines' | 'cast'>;

/** Steps kept; older ones fall off. */
export const STORY_HISTORY_LIMIT = 100;
/** Typing in one line within this long counts as one step. */
const TYPING_WINDOW_MS = 1000;

/**
 * The line whose text alone changed between two scripts, or null when the
 * change was anything else (lines added, removed, moved, recast or retimed).
 */
export function textEditedLine(before: Draft['lines'], after: Draft['lines']): string | null {
  if (before.length !== after.length) return null;
  let edited: string | null = null;
  for (let i = 0; i < before.length; i++) {
    const a = before[i];
    const b = after[i];
    if (a === b) continue;
    if (a.id !== b.id || edited) return null;
    const { text: _a, ...restA } = a;
    const { text: _b, ...restB } = b;
    if (JSON.stringify(restA) !== JSON.stringify(restB)) return null;
    edited = a.id;
  }
  return edited;
}

/** A different story replaced this one (loaded, imported), not an edit of it. */
function replaced(before: Draft['lines'], after: Draft['lines']) {
  if (!before.length || !after.length) return false;
  const ids = new Set(before.map((line) => line.id));
  return !after.some((line) => ids.has(line.id));
}

/**
 * Undo and redo for the Stories script: its lines and cast. Each edit is a
 * step; typing in one line is a single step. Opening another story starts a
 * fresh history.
 */
export function useStoryHistory(
  draft: Draft,
  onChange: (patch: Partial<Draft>) => void,
  enabled: boolean,
) {
  const past = useRef<Snapshot[]>([]);
  const future = useRef<Snapshot[]>([]);
  const last = useRef<Snapshot>({ lines: draft.lines, cast: draft.cast });
  const typing = useRef<{ id: string; at: number } | null>(null);
  const restoring = useRef(false);
  const project = useRef(draft.projectId);
  const [, render] = useState(0);
  const changed = () => render((n) => n + 1);

  useEffect(() => {
    const before = last.current;
    const now = { lines: draft.lines, cast: draft.cast };
    if (before.lines === now.lines && before.cast === now.cast) return;
    last.current = now;
    if (restoring.current) {
      restoring.current = false;
      return;
    }
    if (project.current !== draft.projectId || replaced(before.lines, now.lines)) {
      project.current = draft.projectId;
      past.current = [];
      future.current = [];
      typing.current = null;
      changed();
      return;
    }
    const edited = before.cast === now.cast ? textEditedLine(before.lines, now.lines) : null;
    const at = Date.now();
    const sameTyping =
      edited !== null && typing.current?.id === edited && at - typing.current.at < TYPING_WINDOW_MS;
    typing.current = edited === null ? null : { id: edited, at };
    if (sameTyping) return;
    past.current.push(before);
    if (past.current.length > STORY_HISTORY_LIMIT) past.current.shift();
    future.current = [];
    changed();
  }, [draft.lines, draft.cast, draft.projectId]);

  const step = useCallback(
    (from: { current: Snapshot[] }, to: { current: Snapshot[] }) => {
      const snapshot = from.current.pop();
      if (!snapshot || !enabled) {
        if (snapshot) from.current.push(snapshot);
        return;
      }
      to.current.push(last.current);
      restoring.current = true;
      typing.current = null;
      onChange({ lines: snapshot.lines, cast: snapshot.cast });
      changed();
    },
    [enabled, onChange],
  );
  const undo = useCallback(() => step(past, future), [step]);
  const redo = useCallback(() => step(future, past), [step]);

  useEffect(() => {
    if (!enabled) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey || !(event.ctrlKey || event.metaKey)) return;
      const target = event.target as HTMLElement | null;
      // Text fields keep their own undo for what is being typed.
      if (target?.closest?.('input, textarea, [contenteditable=""], [contenteditable="true"]'))
        return;
      const key = event.key.toLowerCase();
      if (key === 'z' && !event.shiftKey) undo();
      else if ((key === 'z' && event.shiftKey) || key === 'y') redo();
      else return;
      event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [enabled, undo, redo]);

  return {
    undo,
    redo,
    canUndo: enabled && past.current.length > 0,
    canRedo: enabled && future.current.length > 0,
  };
}
