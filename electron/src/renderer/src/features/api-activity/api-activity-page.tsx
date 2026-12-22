import { WorkspaceSearch } from '@/components/workspace-search';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ActivityIcon,
  BanIcon,
  CircleCheckIcon,
  CircleXIcon,
  ListIcon,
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
const FILTER_ICONS = {
  all: ListIcon,
  running: ActivityIcon,
  completed: CircleCheckIcon,
  failed: CircleXIcon,
  cancelled: BanIcon,
};
export function ApiActivityPage() {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState('');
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
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? requests.filter((r) =>
        [
          r.method,
          r.path,
          r.id,
          r.engine,
          r.model,
          r.http_status,
          t(`api_activity.source_${r.source}`),
        ]
          .join(' ')
          .toLowerCase()
          .includes(needle),
      )
    : requests;
  const filtered = matches.filter((request) => filter === 'all' || request.status === filter);
  const finished = requests.some((request) => request.status !== 'running');
  return (
    <div className="flex h-full min-h-0 flex-col">
      <WorkspaceHeader>
        <h1>{t('api_activity.title')}</h1>
      </WorkspaceHeader>
      <div className="@container/activity min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-4 p-4 @min-[42rem]/activity:p-6 @min-[58rem]/activity:p-8">
          <div className="flex flex-wrap items-center gap-2">
            {requests.length > 0 && (
              <div className="min-w-0 max-w-md flex-1 basis-48">
                <WorkspaceSearch value={query} onChange={setQuery} />
              </div>
            )}
            <div className="ms-auto flex items-center gap-1">
              <span
                className={cn(
                  'me-1 inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium',
                  updatesPaused ? 'bg-muted' : 'bg-success/10 text-success-foreground',
                )}
                role="status"
              >
                <span
                  className={cn(
                    'size-1.5 rounded-full',
                    updatesPaused ? 'bg-muted-foreground' : 'bg-current',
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
                variant="ghost"
                aria-label={t(paused ? 'api_activity.resume' : 'api_activity.pause')}
                title={t(paused ? 'api_activity.resume' : 'api_activity.pause')}
                size="icon-sm"
                onClick={() => setPaused(!paused)}
                aria-pressed={paused}
                disabled={loadFailed}
              >
                {paused ? <PlayIcon /> : <PauseIcon />}
              </Button>
              <Button
                variant="ghost"
                aria-label={t(
                  activity.isError && reachable ? 'common.retry' : 'api_activity.refresh',
                )}
                title={t(activity.isError && reachable ? 'common.retry' : 'api_activity.refresh')}
                size="icon-sm"
                onClick={() => {
                  void activity.refetch();
                }}
                disabled={activity.isFetching || !reachable}
              >
                <RefreshCwIcon />
              </Button>
            </div>
          </div>
          {requests.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div
                className="flex min-w-0 flex-wrap gap-1 rounded-xl bg-muted/40 p-1"
                aria-label={t('api_activity.status')}
                role="group"
              >
                {FILTERS.map((value) => {
                  const Icon = FILTER_ICONS[value];
                  const count =
                    value === 'all'
                      ? matches.length
                      : matches.filter((request) => request.status === value).length;
                  const label = t(`api_activity.${value}`);
                  return (
                    <Button
                      key={value}
                      variant={filter === value ? 'secondary' : 'ghost'}
                      size="sm"
                      aria-pressed={filter === value}
                      aria-label={`${label} ${count}`}
                      title={label}
                      onClick={() => setFilter(value)}
                    >
                      <Icon
                        aria-hidden="true"
                        className={cn(
                          value === 'completed' && 'text-success-foreground',
                          value === 'failed' && count > 0 && 'text-destructive',
                          value === 'running' && 'text-primary',
                        )}
                      />
                      {value === 'all' && label}
                      <span className="tabular-nums">{count}</span>
                    </Button>
                  );
                })}
              </div>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={t('api_activity.clear_finished')}
                title={t('api_activity.clear_finished')}
                onClick={() => clear.mutate()}
                disabled={!finished || clear.isPending || loadFailed || !!needle}
              >
                <Trash2Icon />
              </Button>
            </div>
          )}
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
          {/* Always mounted, so a search that finds nothing is announced while focus stays in the field. */}
          <p aria-live="polite" className="sr-only">
            {!forbidden && !loadFailed && needle && requests.length > 0 && !filtered.length
              ? t('api_activity.no_matches')
              : ''}
          </p>
          {!forbidden &&
            (!loadFailed || requests.length > 0) &&
            (activity.isPending ? (
              <p role="status" className="py-16 text-center text-sm text-muted-foreground">
                {t(paused ? 'api_activity.paused' : 'api_activity.loading')}
              </p>
            ) : filtered.length ? (
              <section
                className="overflow-hidden rounded-xl border border-border/70"
                aria-label={t('api_activity.request')}
              >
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
                <div className="flex flex-col items-center rounded-xl bg-muted/20 px-4 py-16 text-center">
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
          <details className="text-xs text-muted-foreground">
            <summary className="flex w-fit cursor-pointer list-none items-center gap-2 rounded-md p-1 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
              <ShieldIcon className="size-3.5" aria-hidden="true" />
              {t('settings.privacy')}
            </summary>
            <div className="max-w-xl space-y-1 px-1 py-2 leading-relaxed">
              <p>{t('api_activity.subtitle')}</p>
              <p>{t('api_activity.session_note')}</p>
              {!forbidden && activity.dataUpdatedAt > 0 && (
                <p>
                  {t('api_activity.updated', {
                    time: new Intl.DateTimeFormat(i18n.language, { timeStyle: 'medium' }).format(
                      activity.dataUpdatedAt,
                    ),
                  })}
                </p>
              )}
            </div>
          </details>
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
