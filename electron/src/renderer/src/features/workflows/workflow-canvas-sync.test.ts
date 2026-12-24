import { expect, it } from 'vitest';
import type { NodeChange } from '@xyflow/react';
import { settledPositions, syncCanvasNodes } from './workflow-canvas-sync';
import type { CanvasNode } from './workflow-step-node';
import type { WorkflowStep } from './workflow-model';

const step = (id: string, x = 0): WorkflowStep =>
  ({ id, kind: 'speak', position: { x, y: 0 } }) as WorkflowStep;

/** A node as the document maps it: no measurements yet. */
const mapped = (source: WorkflowStep, extra: Partial<CanvasNode> = {}): CanvasNode => ({
  id: source.id,
  type: 'workflowStep',
  position: source.position,
  selected: false,
  data: { step: source, label: 'Speak', summary: '', issue: null },
  ...extra,
});

/** The same node once React Flow has measured it on the canvas. */
const measured = (node: CanvasNode): CanvasNode => ({
  ...node,
  measured: { width: 220, height: 96 },
});

it('keeps the measured size of every step when one step changes', () => {
  const first = step('a');
  const second = step('b', 300);
  const canvas = [measured(mapped(first)), measured(mapped(second))];
  const moved = { ...second, position: { x: 340, y: 20 } };

  const synced = syncCanvasNodes(canvas, [mapped(first), mapped(moved)]);

  // React Flow hides a step that has no measured size until it measures it again.
  expect(synced.map((node) => node.measured)).toEqual([
    { width: 220, height: 96 },
    { width: 220, height: 96 },
  ]);
  expect(synced[1].position).toEqual({ x: 340, y: 20 });
  // An untouched step stays the same object, so React Flow skips it entirely.
  expect(synced[0]).toBe(canvas[0]);
});

it('returns the same list when the document change leaves the canvas as it is', () => {
  const first = step('a');
  const canvas = [measured(mapped(first))];
  expect(syncCanvasNodes(canvas, [mapped(first)])).toBe(canvas);
});

it('picks up a changed selection, label, summary or setup issue', () => {
  const first = step('a');
  const canvas = [measured(mapped(first))];
  const next = mapped(first, {
    selected: true,
    data: { step: first, label: 'Speak', summary: 'Ada · English', issue: 'voice' },
  });

  const [synced] = syncCanvasNodes(canvas, [next]);

  expect(synced.selected).toBe(true);
  expect(synced.data.summary).toBe('Ada · English');
  expect(synced.data.issue).toBe('voice');
  expect(synced.measured).toEqual({ width: 220, height: 96 });
});

it('does not pull a step being dragged back to its saved position', () => {
  const first = step('a');
  const dragging = {
    ...measured(mapped(first)),
    position: { x: 80, y: 40 },
    dragging: true,
  };
  // An unrelated refresh (a renamed voice, say) while the drag is under way.
  const renamed = mapped(first, {
    data: { step: first, label: 'Speak', summary: 'Ada', issue: null },
  });

  const [synced] = syncCanvasNodes([dragging], [renamed]);

  expect(synced.position).toEqual({ x: 80, y: 40 });
  expect(synced.data.summary).toBe('Ada');
});

it('adds new steps and drops removed ones', () => {
  const first = step('a');
  const added = step('c', 600);
  const canvas = [measured(mapped(first)), measured(mapped(step('b', 300)))];

  const synced = syncCanvasNodes(canvas, [mapped(first), mapped(added)]);

  expect(synced.map((node) => node.id)).toEqual(['a', 'c']);
  expect(synced[0]).toBe(canvas[0]);
  expect(synced[1].measured).toBeUndefined();
});

it('saves a position only once the move has settled', () => {
  const changes: NodeChange<CanvasNode>[] = [
    { id: 'a', type: 'position', position: { x: 10, y: 0 }, dragging: true },
    { id: 'b', type: 'position', position: { x: 20, y: 5 }, dragging: false },
    // Arrow-key moves carry no dragging flag.
    { id: 'c', type: 'position', position: { x: 30, y: 0 } },
    { id: 'd', type: 'select', selected: true },
    { id: 'e', type: 'position', dragging: false },
  ];

  expect([...settledPositions(changes)]).toEqual([
    ['b', { x: 20, y: 5 }],
    ['c', { x: 30, y: 0 }],
  ]);
});
