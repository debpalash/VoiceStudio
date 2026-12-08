import { Store } from '@tanstack/store';

export interface TranslationRun {
  id: string;
  jobId: string;
  agent: string;
  target: string;
  purpose: 'translate' | 'fit';
  status: 'running' | 'complete' | 'failed' | 'cancelled';
  startedAt: number;
  endedAt?: number;
  logs: string;
  /** When the agent or engine last printed anything. */
  lastOutputAt?: number;
  error?: string;
  rows: Array<{ id: string; source: string; text?: string; error?: string }>;
  /** The rows the agent is working on now, as indexes into `rows` (`to` excluded). */
  active?: { from: number; to: number };
  /** Rows carried over from a failed attempt, so pace is measured on this run's own work. */
  resumed?: number;
  retry?: () => Promise<unknown>;
}

/** Whether the translation dock is on screen, so the Dubbing footer does not repeat it. */
export const translationDock = new Store({ visible: false });

export const translationActivity = new Store<{
  runs: TranslationRun[];
  tab: 'output' | 'logs';
}>({ runs: [], tab: 'output' });

export function startTranslationRun(
  run: Omit<TranslationRun, 'id' | 'status' | 'startedAt' | 'logs'>,
): string {
  const id = crypto.randomUUID();
  translationActivity.setState((state) => ({
    ...state,
    // Lines fill in as they are translated; the raw log is one click away.
    tab: state.runs.length ? state.tab : 'output',
    runs: [
      ...state.runs.filter((r) => r.jobId === run.jobId),
      { ...run, id, status: 'running', startedAt: Date.now(), logs: '' },
    ],
  }));
  return id;
}

export function updateTranslationRun(id: string, update: Partial<TranslationRun>) {
  translationActivity.setState((state) => ({
    ...state,
    runs: state.runs.map((run) => (run.id === id ? { ...run, ...update } : run)),
  }));
}

export function appendTranslationLog(id: string, text: string) {
  translationActivity.setState((state) => ({
    ...state,
    runs: state.runs.map((run) =>
      run.id === id && run.status === 'running'
        ? { ...run, logs: (run.logs + text).slice(-250_000), lastOutputAt: Date.now() }
        : run,
    ),
  }));
}

export function finishTranslationRun(id: string, status: TranslationRun['status'], error?: string) {
  updateTranslationRun(id, { status, error, endedAt: Date.now(), active: undefined });
}
