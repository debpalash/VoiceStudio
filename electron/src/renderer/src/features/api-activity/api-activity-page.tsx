import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ActivityIcon,
  PauseIcon,
  PlayIcon,
  RefreshCwIcon,
  ShieldIcon,
  Trash2Icon,
} from 'lucide-react';
import { WorkspaceHeader } from '@/components/app-shell/workspace-header';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { useVisibleInterval } from '@/lib/visible-interval';
import { isActivityForbidden, useApiActivity } from './use-api-activity';
import type { ApiActivityStatus } from './types';
import { ActivityRow } from './activity-row';

type ActivityFilter = 'all' | ApiActivityStatus;
const FILTERS: ActivityFilter[] = ['all', 'running', 'completed', 'failed', 'cancelled'];
export function ApiActivityPage() {
  const { t, i18n } = useTranslation();
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState<ActivityFilter>('all');
  const [now, setNow] = useState(Date.now);
  const { activity, clear, reachable } = useApiActivity(paused);
  const forbidden = isActivityForbidden(activity.error);
  const loadFailed = activity.isError || !reachable;
  const updatesPaused = paused || loadFailed;
  const requests = forbidden ? [] : (activity.data?.requests ?? []);
  const hasRunning = requests.some((request) => request.status === 'running');
  useVisibleInterval(() => setNow(Date.now()), 1_000, !updatesPaused && hasRunning);
  const filtered = requests.filter((request) => filter === 'all' || request.status === filter);
  const finished = requests.some((request) => request.status !== 'running');
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1>{t('api_activity.title')}</h1>
      </WorkspaceHeader>
      <div className="@container/activity min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 p-4 @min-[42rem]/activity:p-6 @min-[58rem]/activity:p-8">
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-border/60 bg-card/60 p-4">
            <div>
              <p className="max-w-xl text-sm leading-relaxed">
                {t('api_activity.subtitle')}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span
                className="me-1 inline-flex items-center gap-1.5 rounded-full bg-muted px-2.5 py-1 text-xs font-medium"
                role="status"
              >
                <span
                  className={cn(
                    'size-1.5 rounded-full',
                    updatesPaused ? 'bg-muted-foreground' : 'bg-primary',
                  )}
                  aria-hidden="true"
                />
                {t(
                  !reachable
                    ? 'modelMaintenance.offline'
                    : activity.isError
                      ? 'modelSettings.unavailable'
                      : paused
                        ? 'api_activity.paused'
                        : 'api_activity.live',
                )}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPaused(!paused)}
                aria-pressed={paused}
                disabled={loadFailed}
              >
                {paused ? <PlayIcon /> : <PauseIcon />}
                {t(paused ? 'api_activity.resume' : 'api_activity.pause')}
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  void activity.refetch();
                }}
                disabled={activity.isFetching || !reachable}
              >
                <RefreshCwIcon />
                {t(activity.isError && reachable ? 'common.retry' : 'api_activity.refresh')}
              </Button>
            </div>
          </div>
          <div className="flex items-start gap-2 rounded-lg border border-border/60 bg-muted/20 p-3 text-xs leading-relaxed text-muted-foreground">
            <ShieldIcon className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <p>{t('api_activity.session_note')}</p>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div
              className="flex min-w-0 flex-wrap gap-1 rounded-xl bg-muted/40 p-1"
              aria-label={t('api_activity.status')}
              role="group"
            >
              {FILTERS.map((value) => (
                <Button
                  key={value}
                  variant={filter === value ? 'secondary' : 'ghost'}
                  size="sm"
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                >
                  {t(`api_activity.${value}`)}{' '}
                  <span className="ms-1 rounded-md bg-background/70 px-1.5 text-xs tabular-nums text-muted-foreground">
                    {value === 'all'
                      ? requests.length
                      : requests.filter((request) => request.status === value).length}
                  </span>
                </Button>
              ))}
            </div>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => clear.mutate()}
              disabled={!finished || clear.isPending || loadFailed}
            >
              <Trash2Icon />
              {t('api_activity.clear_finished')}
            </Button>
          </div>
          {clear.isError && (
            <p role="alert" className="text-sm text-destructive">
              {t('api_activity.clear_error')}
            </p>
          )}
          {loadFailed && (
            <p
              role="alert"
              className="rounded-lg border border-destructive/20 bg-destructive/5 p-4 text-sm text-destructive"
            >
              {t(forbidden ? 'api_activity.admin_only' : 'api_activity.load_error')}
            </p>
          )}
          {!forbidden && (!loadFailed || requests.length > 0) &&
            (activity.isPending ? (
              <p role="status" className="py-16 text-center text-sm text-muted-foreground">
                {t(paused ? 'api_activity.paused' : 'api_activity.loading')}
              </p>
            ) : filtered.length ? (
              <section
                className="overflow-hidden rounded-xl border border-border/70"
                aria-label={t('api_activity.request')}
              >
                <div className="hidden grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_9rem_5rem] gap-4 border-b border-border/70 bg-muted/30 px-4 py-2 text-[11px] font-medium text-muted-foreground @min-[42rem]/activity:grid">
                  <span>{t('api_activity.request')}</span>
                  <span>{t('api_activity.engine')}</span>
                  <span>{t('api_activity.status')}</span>
                  <span>{t('api_activity.duration')}</span>
                </div>
                <ul>
                  {filtered.map((request) => (
                    <ActivityRow
                      key={request.id}
                      request={request}
                      now={now}
                      sampledAt={activity.dataUpdatedAt}
                    />
                  ))}
                </ul>
              </section>
            ) : (
              !loadFailed && (
                <div className="flex flex-col items-center rounded-xl border border-dashed border-border px-4 py-16 text-center">
                  <ActivityIcon
                    className="mb-4 size-12 rounded-2xl bg-primary/10 p-3 text-primary"
                    aria-hidden="true"
                  />
                  <h3 className="text-sm font-medium">
                    {t(requests.length ? 'api_activity.no_matches' : 'api_activity.empty_title')}
                  </h3>
                  {!requests.length && (
                    <p className="mt-1 max-w-sm text-sm text-muted-foreground">
                      {t('api_activity.empty_description')}
                    </p>
                  )}
                </div>
              )
            ))}
          {!forbidden && activity.dataUpdatedAt > 0 && (
            <p className="text-xs text-muted-foreground">
              {t('api_activity.updated', {
                time: new Intl.DateTimeFormat(i18n.language, { timeStyle: 'medium' }).format(
                  activity.dataUpdatedAt,
                ),
              })}
            </p>
          )}
          {!forbidden && !!activity.data?.dropped && (
            <p className="text-xs text-muted-foreground">
              {t('api_activity.dropped', { count: activity.data.dropped })}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
