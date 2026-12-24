import type { NodeChange, XYPosition } from '@xyflow/react';
import type { CanvasNode } from './workflow-step-node';

const sameData = (a: CanvasNode['data'], b: CanvasNode['data']) =>
  a.step === b.step && a.label === b.label && a.summary === b.summary && a.issue === b.issue;

/**
 * Update the canvas from the document, keeping each node's measured size:
 * React Flow hides a node without one until it has measured it again.
 */
export function syncCanvasNodes(current: CanvasNode[], next: CanvasNode[]): CanvasNode[] {
  const existing = new Map(current.map((node) => [node.id, node]));
  const synced = next.map((node) => {
    const previous = existing.get(node.id);
    if (!previous) return node;
    // The document only learns a position once the move settles.
    const position = previous.dragging ? previous.position : node.position;
    const unchanged =
      previous.position.x === position.x &&
      previous.position.y === position.y &&
      Boolean(previous.selected) === Boolean(node.selected) &&
      sameData(previous.data, node.data);
    return unchanged ? previous : { ...previous, ...node, position };
  });
  return synced.length === current.length && synced.every((node, index) => node === current[index])
    ? current
    : synced;
}

/** Positions to save: where a drag ended or an arrow key moved a step, not each move in between. */
export function settledPositions(changes: NodeChange<CanvasNode>[]): Map<string, XYPosition> {
  return new Map(
    changes.flatMap((change) =>
      change.type === 'position' && change.position && !change.dragging
        ? [[change.id, change.position] as const]
        : [],
    ),
  );
}
