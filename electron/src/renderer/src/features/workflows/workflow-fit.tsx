import { useEffect, useMemo, useRef } from 'react';
import {
  getViewportForBounds,
  useNodesInitialized,
  useReactFlow,
  useStore,
  useStoreApi,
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
  // A panel transition can temporarily leave no canvas space beside the palette.
  if (fitted.zoom <= 0) return { x: 64, y: TOP_GAP, zoom: defaultMinZoom };
  return { ...fitted, y: Math.min(fitted.y, TOP_GAP - bounds.y * fitted.zoom) };
}

/** Let the canvas controls zoom out far enough to fit the current graph. */
export function useWorkflowMinZoom(nodes: Node[]) {
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const { getNodesBounds } = useReactFlow();
  return useMemo(() => {
    if (!width || !height || !nodes.length) return defaultMinZoom;
    return Math.min(defaultMinZoom, openingViewport(getNodesBounds(nodes), width, height).zoom);
  }, [getNodesBounds, nodes, width, height]);
}

/** Frames the open workflow once its steps are measured; the canvas remounts per workflow. */
export function FitWorkflowOnOpen() {
  const measured = useNodesInitialized();
  const flow = useReactFlow();
  const store = useStoreApi();
  const done = useRef(false);
  useEffect(() => {
    if (!measured || done.current) return;
    const { width, height } = store.getState();
    const nodes = flow.getNodes();
    if (!width || !height || !nodes.length) return;
    done.current = true;
    void flow.setViewport(openingViewport(flow.getNodesBounds(nodes), width, height));
  }, [flow, measured, store]);
  return null;
}
