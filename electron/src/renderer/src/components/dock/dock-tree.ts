/**
 * A docking layout as a split tree: every split lays its children in a row or
 * a column and shares the space by fractions. Panels are leaves, named by id.
 * The tree always holds every panel; a hidden panel is pruned only when the
 * layout is drawn, so it comes back where it was.
 */
export type DockEdge = 'left' | 'right' | 'top' | 'bottom';
export type DockDrop = DockEdge | 'center';

export interface DockPanelNode {
  kind: 'panel';
  id: string;
}
export interface DockSplitNode {
  kind: 'split';
  id: string;
  dir: 'row' | 'column';
  children: DockNode[];
  /** Fractions of the split, one per child, summing to 1. */
  sizes: number[];
}
export type DockNode = DockPanelNode | DockSplitNode;

export const panel = (id: string): DockPanelNode => ({ kind: 'panel', id });

let splitCount = 0;
export function split(
  dir: 'row' | 'column',
  children: DockNode[],
  sizes?: number[],
): DockSplitNode {
  return {
    kind: 'split',
    id: `split-${Date.now().toString(36)}-${(splitCount++).toString(36)}`,
    dir,
    children,
    sizes: normalize(sizes ?? children.map(() => 1)),
  };
}

export const nodeKey = (node: DockNode) => (node.kind === 'panel' ? `panel:${node.id}` : node.id);

function normalize(sizes: number[]): number[] {
  const safe = sizes.map((size) => (Number.isFinite(size) && size > 0 ? size : 1));
  const total = safe.reduce((sum, size) => sum + size, 0);
  return safe.map((size) => size / total);
}

export function panelIds(node: DockNode): string[] {
  return node.kind === 'panel' ? [node.id] : node.children.flatMap(panelIds);
}

/** One child left: the split gives way to it. Nested splits in the same direction merge. */
function tidy(node: DockNode): DockNode {
  if (node.kind === 'panel') return node;
  const children: DockNode[] = [];
  const sizes: number[] = [];
  node.children.forEach((child, index) => {
    const clean = tidy(child);
    if (clean.kind === 'split' && clean.dir === node.dir) {
      clean.children.forEach((inner, innerIndex) => {
        children.push(inner);
        sizes.push(node.sizes[index] * clean.sizes[innerIndex]);
      });
    } else {
      children.push(clean);
      sizes.push(node.sizes[index]);
    }
  });
  if (children.length === 1) return children[0];
  return { ...node, children, sizes: normalize(sizes) };
}

/** The tree without one panel; null when nothing is left. */
export function removePanel(node: DockNode, id: string): DockNode | null {
  if (node.kind === 'panel') return node.id === id ? null : node;
  const children: DockNode[] = [];
  const sizes: number[] = [];
  node.children.forEach((child, index) => {
    const kept = removePanel(child, id);
    if (kept) {
      children.push(kept);
      sizes.push(node.sizes[index]);
    }
  });
  if (!children.length) return null;
  return tidy({ ...node, children, sizes: normalize(sizes) });
}

/** The tree as drawn: hidden panels left out, the rest taking their space. */
export function prune(node: DockNode, visible: ReadonlySet<string>): DockNode | null {
  let result: DockNode | null = node;
  for (const id of panelIds(node)) {
    if (!visible.has(id) && result) result = removePanel(result, id);
  }
  return result;
}

const along = (edge: DockEdge) => (edge === 'left' || edge === 'right' ? 'row' : 'column');
const before = (edge: DockEdge) => edge === 'left' || edge === 'top';

function swap(node: DockNode, a: string, b: string): DockNode {
  if (node.kind === 'panel') return node.id === a ? panel(b) : node.id === b ? panel(a) : node;
  return { ...node, children: node.children.map((child) => swap(child, a, b)) };
}

function insertBeside(node: DockNode, target: string, dragged: string, edge: DockEdge): DockNode {
  const dir = along(edge);
  if (node.kind === 'panel') {
    if (node.id !== target) return node;
    const pair = before(edge) ? [panel(dragged), node] : [node, panel(dragged)];
    return split(dir, pair);
  }
  const index = node.children.findIndex((child) => child.kind === 'panel' && child.id === target);
  if (index >= 0 && node.dir === dir) {
    // Same direction: the new panel shares the target's slot instead of nesting.
    const children = [...node.children];
    const sizes = [...node.sizes];
    const half = sizes[index] / 2;
    const at = before(edge) ? index : index + 1;
    sizes[index] = half;
    children.splice(at, 0, panel(dragged));
    sizes.splice(at, 0, half);
    return { ...node, children, sizes };
  }
  return {
    ...node,
    children: node.children.map((child) => insertBeside(child, target, dragged, edge)),
  };
}

/**
 * Drop one panel on another: on an edge it takes that side of the target's
 * space; in the centre the two trade places. A null target is the whole
 * layout, so an edge drop there spans the window's side.
 */
export function dropPanel(
  root: DockNode,
  dragged: string,
  target: string | null,
  drop: DockDrop,
): DockNode {
  if (target === dragged) return root;
  if (drop === 'center') return target ? swap(root, dragged, target) : root;
  const rest = removePanel(root, dragged);
  if (!rest) return root;
  if (target === null) {
    const dir = along(drop);
    // The window's side: a fifth of it for a single dragged panel.
    const children = before(drop) ? [panel(dragged), rest] : [rest, panel(dragged)];
    const sizes = before(drop) ? [0.25, 0.75] : [0.75, 0.25];
    return tidy(split(dir, children, sizes));
  }
  return tidy(insertBeside(rest, target, dragged, drop));
}

/**
 * New fractions for a drawn split. Hidden children keep their fractions; the
 * drawn ones share what they had together in the new ratio. A drawn split
 * that pruning merged from two levels cannot be matched child for child, so
 * the drawn layout becomes the layout and hidden panels return on the right.
 */
export function resizeSplit(
  root: DockNode,
  visible: ReadonlySet<string>,
  splitId: string,
  drawnKeys: string[],
  fractions: number[],
): DockNode {
  const apply = (node: DockNode): DockNode | null => {
    if (node.kind === 'panel') return null;
    if (node.id === splitId) {
      const keys = node.children.map((child) => {
        const drawn = prune(child, visible);
        return drawn ? nodeKey(drawn) : null;
      });
      const indexes = drawnKeys.map((key) => keys.indexOf(key));
      if (indexes.some((index) => index < 0)) return null;
      const share = indexes.reduce((sum, index) => sum + node.sizes[index], 0);
      const sizes = [...node.sizes];
      indexes.forEach((index, position) => {
        sizes[index] = share * fractions[position];
      });
      return { ...node, sizes: normalize(sizes) };
    }
    for (let index = 0; index < node.children.length; index++) {
      const next = apply(node.children[index]);
      if (next) {
        const children = [...node.children];
        children[index] = next;
        return { ...node, children };
      }
    }
    return null;
  };
  const applied = apply(root);
  if (applied) return applied;
  const drawn = prune(root, visible);
  if (!drawn) return root;
  const set = (node: DockNode): DockNode =>
    node.kind === 'panel'
      ? node
      : {
          ...node,
          sizes: node.id === splitId ? normalize(fractions) : node.sizes,
          children: node.children.map(set),
        };
  let layout = set(drawn);
  for (const id of panelIds(root))
    if (!visible.has(id)) layout = dropPanel(layout, id, null, 'right');
  return layout;
}

/** A stored layout is used only when it holds exactly the panels the page has. */
export function isLayoutFor(value: unknown, ids: readonly string[]): value is DockNode {
  const valid = (node: unknown): node is DockNode => {
    if (!node || typeof node !== 'object') return false;
    const item = node as {
      kind?: unknown;
      id?: unknown;
      dir?: unknown;
      children?: unknown;
      sizes?: unknown;
    };
    if (item.kind === 'panel') return typeof item.id === 'string';
    return (
      item.kind === 'split' &&
      typeof item.id === 'string' &&
      (item.dir === 'row' || item.dir === 'column') &&
      Array.isArray(item.children) &&
      Array.isArray(item.sizes) &&
      item.children.length === item.sizes.length &&
      item.children.length > 1 &&
      item.children.every(valid)
    );
  };
  if (!valid(value)) return false;
  const found = panelIds(value);
  return found.length === ids.length && ids.every((id) => found.includes(id));
}
