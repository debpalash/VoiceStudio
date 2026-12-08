/**
 * An agent CLI answers a request in one piece, so a long script sent whole
 * shows nothing until the end. Sent in batches, each answer is real progress:
 * lines arrive as they are translated and the time left can be estimated.
 */
export const AGENT_BATCH = 20;
/** Earlier lines sent along with a batch so names, terms and tone carry over. */
export const AGENT_CONTEXT = 4;
/** The longest context line the main process accepts; a longer one is cut for context only. */
export const AGENT_CONTEXT_CHARS = 10_000;

export function agentBatches<T>(items: readonly T[], size = AGENT_BATCH): T[][] {
  const batches: T[][] = [];
  for (let start = 0; start < items.length; start += size)
    batches.push(items.slice(start, start + size));
  // A short tail joins the batch before it instead of paying for a call of its own.
  const tail = batches.at(-1);
  if (batches.length > 1 && tail && tail.length < size / 4) {
    batches.pop();
    batches.at(-1)!.push(...tail);
  }
  return batches;
}

/** Seconds left at the pace so far, or null before there is a pace to go by. */
export function secondsLeft(done: number, total: number, elapsed: number): number | null {
  if (done <= 0 || done >= total || elapsed <= 0) return null;
  return Math.ceil((elapsed / done) * (total - done));
}
