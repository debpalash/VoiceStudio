import { useEffect, useMemo, useRef } from 'react';
import {
  getViewportForBounds,
  useNodesInitialized,
  useReactFlow,
  useStore,
  type Node,
  type Rect,
  type Viewport,
} from '@xyflow/react';

/** Gap kept above the first step, so a workflow reads from the top like a page. */
const TOP_GAP = 40;
// The floating step palette occupies the first 52px of the canvas.
export const workflowFitPadding = { left: '64px', right: 0.1, top: 0.1, bottom: 0.1 } as const;
const defaultMinZoom = 0.01;

/**
 * A workflow opens with every step in view, never past its natural size, and
 * starting near the top: fitted like `fitView`, but a short workflow is not
 * pushed to the vertical middle of a tall canvas.
 */
export function openingViewport(bounds: Rect, width: number, height: number): Viewport {
  const fitted = getViewportForBounds(bounds, width, height, 0, 1, workflowFitPadding);
  return { ...fitted, y: Math.min(fitted.y, TOP_GAP - bounds.y * fitted.zoom) };
}

/** Let the canvas controls zoom out far enough to fit the current graph. */
export function useWorkflowMinZoom(nodes: Node[]) {
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const { getNodesBounds } = useReactFlow();
  return useMemo(() => {
    if (!width || !height || !nodes.length) return defaultMinZoom;
    const { zoom } = openingViewport(getNodesBounds(nodes), width, height);
    return zoom > 0 ? Math.min(defaultMinZoom, zoom) : defaultMinZoom;
  }, [getNodesBounds, nodes, width, height]);
}

/** Frames the open workflow once its steps are measured; the canvas remounts per workflow. */
export function FitWorkflowOnOpen() {
  const measured = useNodesInitialized();
  const flow = useReactFlow();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const done = useRef(false);
  useEffect(() => {
    if (!measured || !flow.viewportInitialized || done.current) return;
    const nodes = flow.getNodes();
    if (!width || !height || !nodes.length) return;
    const view = openingViewport(flow.getNodesBounds(nodes), width, height);
    // A panel transition may temporarily leave no room beside the step palette.
    if (view.zoom <= 0) return;
    done.current = true;
    void flow.setViewport(view);
  }, [flow, measured, width, height]);
  return null;
}
