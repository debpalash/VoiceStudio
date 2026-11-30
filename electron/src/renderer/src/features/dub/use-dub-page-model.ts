import { useDubPageSources } from './use-dub-page-sources';
import { useDubPageWorkflow } from './use-dub-page-workflow';

/** Everything DubPage renders: state, queries, derived values and handlers, composed from the focused Dub hooks in their original call order. */
export function useDubPageModel() {
  const a = useDubPageSources();
  const b = useDubPageWorkflow({ ...a });
  return { ...a, ...b };
}

export type DubPageModel = ReturnType<typeof useDubPageModel>;
