import { useVisibleInterval } from '@/lib/visible-interval';
import { useEffect, useRef, useState } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { BotIcon, ChevronDownIcon, ChevronUpIcon, LoaderCircleIcon, XIcon } from 'lucide-react';
import { Progress } from '@/components/ui/progress';
import { useStickyOpen } from '@/hooks/use-sticky-open';
import { formatElapsed } from '@/lib/format-elapsed';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { cancelDub, useDubSession } from '@/features/dub/dub-session';
import { secondsLeft } from '@/features/dub/agent-batches';
import {
  translationActivity,
  translationDock,
  type TranslationRun,
} from '@/features/dub/translation-activity';
import { AgentDockFrame } from './agent-dock-frame';

/** Silence shorter than this is an agent thinking, not one that has stalled. */
const QUIET_AFTER = 30;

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
  // The Dubbing footer steps aside while this is on screen, so one status and one Cancel show.
  useEffect(() => {
    translationDock.setState(() => ({ visible: true }));
    return () => translationDock.setState(() => ({ visible: false }));
  }, []);
  useEffect(() => {
    if (activity.tab === 'logs' && log.current && following.current)
      log.current.scrollTop = log.current.scrollHeight;
  }, [activity.runs, activity.tab, open]);
  // The lines being translated stay in view as the work moves down the script.
  const activeFrom = latest?.status === 'running' ? latest.active?.from : undefined;
  useEffect(() => {
    if (activity.tab !== 'output' || activeFrom === undefined) return;
    log.current?.querySelector('[data-state="active"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [activeFrom, activity.tab, open]);
  if (!latest) return null;
  const elapsed = Math.max(0, Math.floor(((latest.endedAt || now) - latest.startedAt) / 1000));
  const total = latest.rows.length;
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
  const share = completed / Math.max(1, total);
  // Lines come back a batch at a time, so the bar counts lines that are really
  // done. Before the first batch lands there is nothing to count: it sweeps.
  const percent = !running
    ? share * 100
    : batch
      ? ((batch.current - 1 + share) / batch.total) * 100
      : completed
        ? share * 100
        : null;
  // Lines kept from a failed attempt cost this run no time, so they stay out of the pace.
  const kept = latest.resumed ?? 0;
  const left = running ? secondsLeft(completed - kept, total - kept, elapsed) : null;
  const quiet = Math.max(0, Math.floor((now - (latest.lastOutputAt ?? latest.startedAt)) / 1000));
  const summary = [
    t('dubActivity.progress', { done: completed, total }),
    formatElapsed(elapsed),
    left === null ? '' : t('audiobook.eta', { time: formatElapsed(left) }),
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <AgentDockFrame
      label={t('dub.translate_with_agent')}
      expanded={open}
      resizable
      resizeStorageKey="voicestudio.translation-dock-height"
      initialHeight={280}
    >
      <header className="flex min-h-11 shrink-0 items-center gap-2 px-3">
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
        <BotIcon className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1 text-xs" role="status">
          <p className="truncate font-medium">
            {batch ? `${batch.current}/${batch.total} · ` : ''}
            {status} · {latest.target} · {latest.agent}
          </p>
          <p className="truncate text-muted-foreground tabular-nums">{summary}</p>
        </div>
        {running && percent !== null && (
          <span className="shrink-0 text-sm font-semibold tabular-nums" aria-hidden="true">
            {Math.round(percent)}%
          </span>
        )}
        {running && (
          <Button size="sm" variant="outline" onClick={() => void cancelDub()}>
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
      {running ? (
        <Progress value={percent} aria-label={status} className="shrink-0" />
      ) : (
        <div className="h-px shrink-0 bg-sidebar-border" />
      )}
      <div
        id="translation-agent-details"
        hidden={!open}
        className={open ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}
      >
        <div className="flex shrink-0 items-center gap-1 border-b border-sidebar-border px-3 py-1">
          <div className="flex gap-1" role="tablist" aria-label={t('common.details')}>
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
          {/* Only once the agent has gone quiet: a ticking "last output" is noise while it works. */}
          {latest.status === 'running' && quiet >= QUIET_AFTER && (
            <p className="ml-auto truncate text-xs text-warning tabular-nums">
              {t('dubActivity.last_output', { time: formatElapsed(quiet) })}
            </p>
          )}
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
              ) : (
                <RunLines run={run} />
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

/**
 * A run's lines. While it runs every line shows, so what is done, what the
 * agent is on and what is still waiting can be told apart; afterwards only the
 * lines that came back.
 */
function RunLines({ run }: { run: TranslationRun }) {
  const { t } = useTranslation();
  const live = run.status === 'running';
  const shown = run.rows
    .map((row, index) => ({ row, index }))
    .filter(({ row }) => live || row.text || row.error);
  if (!shown.length)
    return <p className="text-xs text-muted-foreground">{t('dubActivity.waiting')}</p>;
  return (
    <ol className="space-y-1">
      {shown.map(({ row, index }) => {
        const state =
          row.text || row.error
            ? 'done'
            : run.active && index >= run.active.from && index < run.active.to
              ? 'active'
              : 'pending';
        return (
          <li
            key={row.id}
            data-state={state}
            className={cn(
              'grid grid-cols-[2rem_minmax(0,1fr)] gap-x-2 gap-y-1 rounded-md px-2 py-1.5 text-sm [content-visibility:auto] @xl:grid-cols-[2rem_minmax(0,1fr)_minmax(0,1fr)]',
              state === 'active' && 'bg-accent/50',
              state === 'pending' && 'opacity-50',
            )}
          >
            <span className="pt-0.5 font-mono text-xs text-muted-foreground tabular-nums">
              {index + 1}
            </span>
            <p dir="auto" className="whitespace-pre-wrap break-words text-muted-foreground">
              {row.source}
            </p>
            {state === 'done' ? (
              <p
                dir="auto"
                className={cn(
                  'col-start-2 whitespace-pre-wrap break-words @xl:col-start-3',
                  row.error && 'text-destructive',
                )}
              >
                {row.error || row.text}
              </p>
            ) : (
              <span className="col-start-2 flex items-center gap-1.5 text-xs text-muted-foreground @xl:col-start-3">
                {state === 'active' && (
                  <LoaderCircleIcon
                    aria-hidden="true"
                    className="size-3 animate-spin text-primary motion-reduce:animate-none"
                  />
                )}
                {t('dubActivity.state_' + state)}
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}
