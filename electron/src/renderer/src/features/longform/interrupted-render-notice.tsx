import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { useTranslation } from 'react-i18next';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { apiJson } from '@/lib/api/client';
import { runRendererTask } from '@/lib/global-error-recovery';
import { readDismissed, recoveriesFor, type Recovery } from './render-recovery';
import type { Mode } from './longform-session';

const NOTIFIED_KEY = 'voicestudio.longform.notified-recoveries';
/** A failed check is tried again this many times, this far apart. */
export const RECOVERY_CHECK_ATTEMPTS = 3;
export const RECOVERY_CHECK_RETRY_MS = 5_000;
const PAGE: Record<Mode, '/stories' | '/audiobook'> = {
  stories: '/stories',
  audiobook: '/audiobook',
};

function readNotified(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(NOTIFIED_KEY) ?? '[]');
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

/**
 * The renders to announce at launch: one per page and render plan, skipping
 * ones the user dismissed or was already told about.
 */
export function interruptedRendersToAnnounce(
  jobs: readonly Recovery[],
  dismissed: readonly string[],
  notified: readonly string[],
): { mode: Mode; job: Recovery }[] {
  return (['stories', 'audiobook'] as const).flatMap((mode) =>
    recoveriesFor(mode, jobs, dismissed)
      .filter((job) => !notified.includes(job.job_id))
      .slice(0, 1)
      .map((job) => ({ mode, job })),
  );
}

/**
 * A render cut short by a quit, crash or update shows its Resume card only on
 * its own page, and the app opens on Home. Once the engine is ready, point
 * the user to each interrupted render a single time.
 */
export function InterruptedRenderNotice() {
  const { t } = useTranslation();
  const ready = useBackendStatus().stage === 'ready';
  const checked = useRef(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!ready || checked.current || attempt >= RECOVERY_CHECK_ATTEMPTS) return;
    checked.current = true;
    let retry: ReturnType<typeof setTimeout> | undefined;
    void (async () => {
      const { jobs } = await apiJson<{ jobs: Recovery[] }>('/audiobook/jobs');
      const notified = readNotified();
      const announce = interruptedRendersToAnnounce(jobs ?? [], readDismissed(), notified);
      if (!announce.length) return;
      // Keep only ids the backend still lists, so the list never grows without bound.
      const listed = new Set((jobs ?? []).map((job) => job.job_id));
      const next = [
        ...notified.filter((id) => listed.has(id)),
        ...announce.map(({ job }) => job.job_id),
      ];
      try {
        localStorage.setItem(NOTIFIED_KEY, JSON.stringify(next));
      } catch {
        // Unavailable storage only means the notice may show again next launch.
      }
      const { router } = await import('@/router');
      for (const { mode, job } of announce) {
        if (router.state.location.pathname === PAGE[mode]) continue;
        toast(t(mode === 'stories' ? 'stories.recovery_title' : 'audiobook.recovery_title'), {
          description: `${job.title || t(mode === 'stories' ? 'stories.untitled' : 'audiobook.untitled')} · ${t(
            'audiobook.recovery_progress',
            { done: job.chapters_done, total: job.total_chapters },
          )}`,
          duration: 15_000,
          action: {
            label: t('common.resume'),
            onClick: () =>
              runRendererTask('Open interrupted render', () => router.navigate({ to: PAGE[mode] })),
          },
        });
      }
    })().catch(() => {
      // A briefly unreachable engine gets a few more tries; after that the
      // page's own Resume card still offers the render.
      checked.current = false;
      retry = setTimeout(() => setAttempt((n) => n + 1), RECOVERY_CHECK_RETRY_MS);
    });
    return () => clearTimeout(retry);
  }, [ready, t, attempt]);
  return null;
}
