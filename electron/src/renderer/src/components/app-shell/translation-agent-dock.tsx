import { useVisibleInterval } from '@/lib/visible-interval';
import { useEffect, useRef, useState } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { BotIcon, ChevronDownIcon, ChevronUpIcon, XIcon } from 'lucide-react';
import { Progress } from '@/components/ui/progress';
import { useStickyOpen } from '@/hooks/use-sticky-open';
import { formatElapsed } from '@/lib/format-elapsed';
import { Button } from '@/components/ui/button';
import { cancelDub, useDubSession } from '@/features/dub/dub-session';
import { translationActivity } from '@/features/dub/translation-activity';
import { AgentDockFrame } from './agent-dock-frame';

export function TranslationAgentDock() {
  const { t } = useTranslation();
  const activity = useStore(translationActivity);
  const session = useDubSession();
  const [now, setNow] = useState(Date.now());
  const log = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [open, toggleOpen] = useStickyOpen('voicestudio.translation-dock-open', true);
  const latest = activity.runs.at(-1);
  const running = activity.runs.some((run) => run.status === 'running');
  useVisibleInterval(() => setNow(Date.now()), 1000, running);
  useEffect(() => {
    if (log.current && following.current) log.current.scrollTop = log.current.scrollHeight;
  }, [activity.runs, activity.tab, open]);
  if (!latest) return null;
  const elapsed = Math.max(0, Math.floor(((latest.endedAt || now) - latest.startedAt) / 1000));
  const completed = latest.rows.filter((row) => row.text && !row.error).length;
  const status =
    latest.status === 'running'
      ? t('dub.translating')
      : latest.status === 'complete'
        ? t('repairAgent.complete')
        : latest.status === 'cancelled'
          ? t('dubActivity.cancelled')
          : t('common.error');
  const busy = ['translating', 'generating', 'transcribing', 'preparing'].includes(session.phase);
  const batch = running ? session.batchProgress : undefined;
  // One answer arrives for the whole request, so there is no honest per-segment
  // percentage while it runs: count finished languages, else show activity.
  const percent = !running
    ? (completed / Math.max(1, latest.rows.length)) * 100
    : batch
      ? ((batch.current - 1) / batch.total) * 100
      : null;
  const quiet = Math.max(0, Math.floor((now - (latest.lastOutputAt ?? latest.startedAt)) / 1000));
  return (
    <AgentDockFrame
      label={t('dub.translate_with_agent')}
      expanded={open}
      resizable
      resizeStorageKey="voicestudio.translation-dock-height"
      initialHeight={280}
    >
      <header className="flex min-h-10 shrink-0 items-center gap-2 border-b border-sidebar-border px-3">
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={t('common.details')}
          aria-expanded={open}
          aria-controls={open ? 'translation-agent-details' : undefined}
          onClick={toggleOpen}
        >
          {open ? <ChevronDownIcon /> : <ChevronUpIcon />}
        </Button>
        <BotIcon className="size-4 shrink-0" />
        <div className="min-w-0 flex-1 text-xs" role="status">
          <p className="truncate font-medium">
            {batch ? `${batch.current}/${batch.total} · ` : ''}
            {status} · {latest.target} · {latest.agent}
          </p>
          <p className="text-muted-foreground">
            {running
              ? t('dubActivity.sent', { count: latest.rows.length })
              : t('dubActivity.progress', { done: completed, total: latest.rows.length })}{' '}
            · {formatElapsed(elapsed)}
          </p>
        </div>
        {running && (
          <Button size="sm" variant="ghost" onClick={() => void cancelDub()}>
            {t('common.cancel')}
          </Button>
        )}
        {!running && (
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t('common.close')}
            onClick={() => translationActivity.setState((s) => ({ ...s, runs: [] }))}
          >
            <XIcon />
          </Button>
        )}
      </header>
      {running && <Progress value={percent} aria-label={status} className="shrink-0 px-3 py-1" />}
      <div
        id="translation-agent-details"
        hidden={!open}
        className={open ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}
      >
        {running && latest.status === 'running' && (
          <p className="shrink-0 px-3 py-1 text-xs text-muted-foreground tabular-nums">
            {t('dubActivity.last_output', { time: formatElapsed(quiet) })}
          </p>
        )}
        <div
          className="flex shrink-0 gap-1 border-b border-sidebar-border px-3 py-1"
          role="tablist"
          aria-label={t('common.details')}
        >
          {(['output', 'logs'] as const).map((tab) => (
            <Button
              key={tab}
              size="sm"
              variant={activity.tab === tab ? 'secondary' : 'ghost'}
              role="tab"
              tabIndex={activity.tab === tab ? 0 : -1}
              onKeyDown={(event) => {
                if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
                event.preventDefault();
                const next =
                  event.key === 'Home'
                    ? 'output'
                    : event.key === 'End'
                      ? 'logs'
                      : tab === 'logs'
                        ? 'output'
                        : 'logs';
                translationActivity.setState((s) => ({ ...s, tab: next }));
                document.getElementById(`translation-${next}-tab`)?.focus();
              }}
              aria-selected={activity.tab === tab}
              aria-controls={`translation-${tab}-panel`}
              id={`translation-${tab}-tab`}
              onClick={() => translationActivity.setState((s) => ({ ...s, tab }))}
            >
              {t(tab === 'output' ? 'dubActivity.output' : 'logs.title')}
            </Button>
          ))}
        </div>
        <div
          ref={log}
          role="tabpanel"
          id={`translation-${activity.tab}-panel`}
          aria-labelledby={`translation-${activity.tab}-tab`}
          onScroll={() => {
            const el = log.current;
            if (el) following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
          }}
          className="studio-scrollbar min-h-0 flex-1 overflow-auto p-3"
        >
          {activity.runs.map((run) => (
            <div key={run.id} className="mb-4 space-y-2">
              <p className="text-xs font-medium">
                {run.target} · {run.agent} ·{' '}
                {run.purpose === 'fit' ? t('dubActivity.fitting') : t('dub.translate')}
              </p>
              {activity.tab === 'logs' ? (
                <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-5">
                  {run.logs || t('dubActivity.waiting')}
                </pre>
              ) : run.rows.some((row) => row.text || row.error) ? (
                run.rows
                  .filter((row) => row.text || row.error)
                  .map((row) => (
                    <div
                      key={row.id}
                      className="grid gap-2 rounded-md border border-sidebar-border p-2 text-sm @xl:grid-cols-2 [content-visibility:auto]"
                    >
                      <p className="whitespace-pre-wrap break-words text-muted-foreground">
                        {row.source}
                      </p>
                      <p className="whitespace-pre-wrap break-words">{row.error || row.text}</p>
                    </div>
                  ))
              ) : (
                <p className="text-xs text-muted-foreground">{t('dubActivity.waiting')}</p>
              )}
              {run.error && (
                <p role="alert" className="text-xs text-destructive">
                  {run.error}
                </p>
              )}
              {run.status === 'failed' &&
                run.retry &&
                activity.runs
                  .filter((r) => r.target === run.target && r.purpose === run.purpose)
                  .at(-1)?.id === run.id && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={
                      busy || running || session.jobId !== run.jobId || Boolean(session.recovery)
                    }
                    onClick={() => void run.retry?.()}
                  >
                    {t('common.retry')} · {run.target}
                  </Button>
                )}
            </div>
          ))}
        </div>
      </div>
    </AgentDockFrame>
  );
}
