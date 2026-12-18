import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';

// One in-memory session per audio tool. A view subscribes while mounted,
// but the operation owns its controller until completion or explicit cancellation.
export function createGenerationSession<T extends object>(initial: T) {
  const empty = { ...initial, error: '', request: null as AbortController | null };
  const store = new Store(empty);
  const patch = (change: Partial<typeof empty>) =>
    store.setState((current) => ({ ...current, ...change }));
  return {
    useSession: () => useStore(store),
    useBusy: () => useStore(store, (state) => !!state.request),
    patch,
    get request() {
      return store.state.request;
    },
    start(controller: AbortController) {
      store.setState((current) => ({ ...current, request: controller, error: '' }));
    },
    finish(controller: AbortController) {
      if (store.state.request === controller)
        store.setState((current) => ({ ...current, request: null }));
    },
    reset() {
      store.state.request?.abort();
      store.setState(() => empty);
    },
  };
}
