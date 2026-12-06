import { expect, it } from 'vitest';
import {
  dropPanel,
  isLayoutFor,
  panel,
  panelIds,
  prune,
  removePanel,
  resizeSplit,
  split,
  type DockNode,
} from './dock-tree';

/** A readable shape: row(a, column(b, c)). */
function shape(node: DockNode | null): string {
  if (!node) return '';
  return node.kind === 'panel' ? node.id : `${node.dir}(${node.children.map(shape).join(', ')})`;
}
const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);
const base = () =>
  split('row', [
    panel('setup'),
    split('column', [split('row', [panel('preview'), panel('script')]), panel('timeline')]),
  ]);

it('drops a panel on any edge of another, nesting only across directions', () => {
  // Beside the target in the same direction: siblings, the target's share halved.
  const beside = dropPanel(base(), 'timeline', 'preview', 'right');
  // Leaving the column collapses it, and rows in rows merge.
  expect(shape(beside)).toBe('row(setup, preview, timeline, script)');
  // Across directions: the target splits.
  const below = dropPanel(base(), 'script', 'preview', 'bottom');
  expect(shape(below)).toBe('row(setup, column(preview, script, timeline))');
  const above = dropPanel(base(), 'setup', 'timeline', 'top');
  expect(shape(above)).toBe('column(row(preview, script), setup, timeline)');
});

it('trades places in the centre and spans the window from its edges', () => {
  expect(shape(dropPanel(base(), 'preview', 'script', 'center'))).toBe(
    'row(setup, column(row(script, preview), timeline))',
  );
  expect(shape(dropPanel(base(), 'timeline', null, 'bottom'))).toBe(
    'column(row(setup, preview, script), timeline)',
  );
  expect(shape(dropPanel(base(), 'setup', 'setup', 'left'))).toBe(shape(base()));
});

it('keeps every panel and fractions that sum to one through any drop', () => {
  let layout: DockNode = base();
  const ids = ['setup', 'preview', 'script', 'timeline'];
  const drops = ['left', 'right', 'top', 'bottom', 'center'] as const;
  for (let step = 0; step < 60; step++) {
    const dragged = ids[step % 4];
    const target = step % 7 === 0 ? null : ids[(step * 3 + 1) % 4];
    layout = dropPanel(layout, dragged, target, drops[step % 5]);
    expect(panelIds(layout).sort()).toEqual([...ids].sort());
    const check = (node: DockNode) => {
      if (node.kind === 'panel') return;
      expect(node.children.length).toBeGreaterThan(1);
      expect(sum(node.sizes)).toBeCloseTo(1);
      node.children.forEach(check);
    };
    check(layout);
    expect(isLayoutFor(JSON.parse(JSON.stringify(layout)), ids)).toBe(true);
  }
});

it('prunes hidden panels when drawn and keeps their place for later', () => {
  const layout = base();
  expect(shape(prune(layout, new Set(['preview', 'script', 'timeline'])))).toBe(
    'column(row(preview, script), timeline)',
  );
  expect(shape(removePanel(layout, 'timeline'))).toBe('row(setup, preview, script)');
  expect(panelIds(layout)).toContain('setup');
});

it('resizes a drawn split and leaves hidden children their share', () => {
  const layout = base();
  const visible = new Set(['preview', 'script', 'timeline']);
  const drawn = prune(layout, visible) as Extract<DockNode, { kind: 'split' }>;
  const inner = drawn.children[0] as Extract<DockNode, { kind: 'split' }>;
  const resized = resizeSplit(
    layout,
    visible,
    inner.id,
    ['panel:preview', 'panel:script'],
    [0.7, 0.3],
  );
  const row = (resized as any).children[1].children[0] as Extract<DockNode, { kind: 'split' }>;
  expect(row.sizes[0]).toBeCloseTo(0.7);
  expect((resized as any).sizes).toEqual((layout as any).sizes);
});

it('accepts a stored layout only when it holds exactly the page panels', () => {
  expect(isLayoutFor(base(), ['setup', 'preview', 'script', 'timeline'])).toBe(true);
  expect(isLayoutFor(base(), ['setup', 'preview', 'script'])).toBe(false);
  expect(
    isLayoutFor({ kind: 'split', id: 'x', dir: 'row', children: [panel('a')], sizes: [1] }, ['a']),
  ).toBe(false);
  expect(isLayoutFor('nope', ['a'])).toBe(false);
});
