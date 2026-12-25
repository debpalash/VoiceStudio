import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLanguageName } from '@/lib/use-language-name';
import { CheckIcon, CircleIcon, LoaderCircleIcon, XIcon } from 'lucide-react';
import { Progress } from '@/components/ui/progress';
import { useVisibleInterval } from '@/lib/visible-interval';
import { formatElapsed } from '@/lib/format-elapsed';
import type { DubSession } from './dub-session';

/** Seconds since `running` became true; stays with the footer, so opening late is still right. */
export function useElapsedSeconds(running: boolean) {
  const started = useRef<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  if (!running) started.current = null;
  else started.current ??= Date.now();
  useVisibleInterval(() => setNow(Date.now()), 1000, running);
  return started.current === null ? 0 : Math.max(0, Math.floor((now - started.current) / 1000));
}

export function DubProgressDetails({
  id,
  session,
  stage,
  percent,
  elapsed,
}: {
  id: string;
  session: DubSession;
  stage: string;
  percent: number | null;
  elapsed: number;
}) {
  const { t } = useTranslation();
  const languageName = useLanguageName();
  const { event, batchProgress, agentPass } = session;
  const total = event?.type === 'progress' ? Number(event.total) : 0;
  const segment = total > 0 ? Math.min(total, Number(event?.current) + 1) : 0;
  const line = segment && typeof event?.text === 'string' ? event.text : '';
  return (
    <div id={id} className="w-full space-y-2 border-b border-border/50 pb-2 text-xs">
      <Progress value={percent} aria-label={t(stage)} />
      <div className="flex flex-wrap justify-between gap-x-3 text-muted-foreground tabular-nums">
        <span>{segment ? t('dubActivity.segment', { current: segment, total }) : t(stage)}</span>
        <span>{t('dubActivity.elapsed', { time: formatElapsed(elapsed) })}</span>
      </div>
      {/* Announced as it changes; the ticking time above stays outside. */}
      <div aria-live="polite" className="space-y-2 empty:hidden">
        {line && (
          <p dir="auto" className="truncate">
            {line}
          </p>
        )}
        {agentPass && (
          <p className="text-muted-foreground">
            {t('dubActivity.pass', { pass: agentPass.pass, count: agentPass.remaining })}
          </p>
        )}
      </div>
      {batchProgress?.languages && batchProgress.languages.length > 1 && (
        <ul aria-live="polite" className="flex flex-wrap gap-x-3 gap-y-1">
          {batchProgress.languages.map((language, index) => {
            const state = batchProgress.skipped?.includes(language)
              ? 'failed'
              : index + 1 < batchProgress.current
                ? 'done'
                : index + 1 === batchProgress.current
                  ? 'active'
                  : 'pending';
            const Icon = {
              failed: XIcon,
              done: CheckIcon,
              active: LoaderCircleIcon,
              pending: CircleIcon,
            }[state];
            return (
              // Atomic, so a change is read with its language, not as a bare state.
              <li key={language} aria-atomic="true" className="flex items-center gap-1">
                <Icon
                  aria-hidden="true"
                  className={
                    state === 'active'
                      ? 'size-3 animate-spin text-primary motion-reduce:animate-none'
                      : state === 'failed'
                        ? 'size-3 text-destructive'
                        : 'size-3 text-muted-foreground'
                  }
                />
                <span>{languageName(language)}</span>
                <span className="sr-only">
                  {t(state === 'failed' ? 'common.error' : 'dubActivity.state_' + state)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
