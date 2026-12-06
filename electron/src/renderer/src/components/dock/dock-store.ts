import { Store } from '@tanstack/store';
import { isLayoutFor, type DockNode } from './dock-tree';

/**
 * A workspace's arranged layout, saved on this device. Shared through a store
 * so a title-bar Reset can reach the dock. A saved layout that no longer holds
 * exactly the workspace's panels falls back to its default.
 */
export function createDockStore(
  storageKey: string,
  ids: readonly string[],
  fallback: () => DockNode,
) {
  const read = (): { layout: DockNode; custom: boolean } => {
    try {
      const stored: unknown = JSON.parse(localStorage.getItem(storageKey) ?? 'null');
      if (isLayoutFor(stored, ids)) return { layout: stored, custom: true };
    } catch {
      // A damaged layout is replaced by the default.
    }
    return { layout: fallback(), custom: false };
  };
  const store = new Store(read());
  const update = (layout: DockNode) => {
    store.setState(() => ({ layout, custom: true }));
    try {
      localStorage.setItem(storageKey, JSON.stringify(layout));
    } catch {
      // The layout still applies until the page closes.
    }
  };
  const reset = () => {
    store.setState(() => ({ layout: fallback(), custom: false }));
    try {
      localStorage.removeItem(storageKey);
    } catch {
      // Nothing saved to remove.
    }
  };
  /** The default changed (it can depend on the content): follow it unless the user arranged their own. */
  const refresh = () => {
    if (!store.state.custom) store.setState(() => ({ layout: fallback(), custom: false }));
  };
  return { store, update, reset, refresh };
}
