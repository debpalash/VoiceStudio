import { useCallback, useEffect, type Dispatch, type RefObject, type SetStateAction } from 'react';

/**
 * Cancels a running Verify and clears its spinner. Also runs when the page goes
 * away or kept Dubbing hides: that aborts the request, whose own `finally` then
 * no longer owns the reset, so Verify would otherwise stay disabled on return.
 */
export function useVerificationCancel(
  qcAbort: RefObject<AbortController | null>,
  setQcRunning: Dispatch<SetStateAction<boolean>>,
) {
  const cancel = useCallback(() => {
    const controller = qcAbort.current;
    if (!controller) return;
    qcAbort.current = null;
    controller.abort();
    setQcRunning(false);
  }, [qcAbort, setQcRunning]);
  useEffect(() => cancel, [cancel]);
  return cancel;
}
