import { useTranslation } from 'react-i18next';
import { ChevronRightIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { ApiActivityRequest, ApiActivityStage } from './types';
const STAGE_KEYS: Record<ApiActivityStage, string> = {
  received: 'api_activity.stage_received',
  queued: 'api_activity.stage_queued',
  loading_model: 'api_activity.stage_loading_model',
  generating: 'api_activity.stage_generating',
  encoding: 'api_activity.stage_encoding',
  streaming: 'api_activity.stage_streaming',
  completed: 'api_activity.completed',
  failed: 'api_activity.failed',
  cancelled: 'api_activity.cancelled',
};
const ERROR_KEYS: Record<string, string> = {
  http_error: 'api_activity.error_http',
  internal_error: 'api_activity.error_internal',
  client_disconnected: 'api_activity.error_disconnected',
  stream_error: 'api_activity.error_stream',
};

function duration(milliseconds: number, locale: string): string {
  return new Intl.NumberFormat(locale, {
    maximumFractionDigits: 1,
    style: 'unit',
    unit: 'second',
  }).format(Math.max(0, milliseconds) / 1_000);
}

export function ActivityRow({
  request,
  now,
  sampledAt,
}: {
  request: ApiActivityRequest;
  now: number;
  sampledAt: number;
}) {
  const { t, i18n } = useTranslation();
  const elapsed =
    request.status === 'running'
      ? request.elapsed_ms + Math.max(0, now - sampledAt)
      : request.elapsed_ms;
  const started = new Intl.DateTimeFormat(i18n.language, {
    dateStyle: 'medium',
    timeStyle: 'medium',
  }).format(new Date(request.started_at * 1_000));
  const fields = [
    [t('api_activity.request_id'), request.id],
    [t('api_activity.source'), t(`api_activity.source_${request.source}`)],
    [t('api_activity.started'), started],
    [t('api_activity.http_status'), request.http_status ?? t('api_activity.unknown')],
    [
      t('api_activity.response_size'),
      new Intl.NumberFormat(i18n.language, {
        style: 'unit',
        unit: 'byte',
        notation: 'compact',
        maximumFractionDigits: 1,
      }).format(request.response_bytes),
    ],
  ];
  return (
    <li className="border-b border-border/60 last:border-b-0">
      <details className="group open:bg-primary/5">
        <summary className="grid cursor-pointer list-none grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 px-4 py-3 outline-none hover:bg-muted/30 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring @min-[42rem]/activity:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_9rem_5rem] [&::-webkit-details-marker]:hidden">
          <div className="min-w-0">
            <div className="flex min-w-0 items-center gap-2">
              <span className="rounded bg-primary/10 text-primary px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                {request.method}
              </span>
              <span className="truncate font-mono text-xs" title={request.path}>
                {request.path}
              </span>
            </div>
            <span className="mt-1 block text-xs text-muted-foreground">
              {t(`api_activity.source_${request.source}`)}
            </span>
          </div>
          <div className="col-start-1 row-start-2 min-w-0 text-xs @min-[42rem]/activity:col-auto @min-[42rem]/activity:row-auto">
            <span className="block truncate font-medium" title={request.engine ?? undefined}>
              {request.engine ?? t('api_activity.unknown')}
            </span>
            {request.model && (
              <span className="mt-1 block truncate text-muted-foreground" title={request.model}>
                {request.model}
              </span>
            )}
          </div>
          <div className="col-start-2 row-start-1 text-right text-xs @min-[42rem]/activity:col-auto @min-[42rem]/activity:row-auto">
            <span
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full px-2 py-1 font-medium',
                request.status === 'running'
                  ? 'bg-primary/10 text-primary'
                  : request.status === 'failed'
                    ? 'bg-destructive/10 text-destructive'
                    : 'bg-muted text-muted-foreground',
              )}
            >
              {request.status === 'running' && (
                <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
              )}
              {request.status === 'running'
                ? t(STAGE_KEYS[request.stage])
                : t(`api_activity.${request.status}`)}
            </span>
            {request.http_status !== null && (
              <span className="mt-1 block font-mono text-[11px] text-muted-foreground">
                {t('api_activity.http_status_value', { status: request.http_status })}
              </span>
            )}
          </div>
          <div className="col-start-2 row-start-2 flex items-center justify-end gap-3 text-xs text-muted-foreground @min-[42rem]/activity:col-auto @min-[42rem]/activity:row-auto">
            <span className="tabular-nums">{duration(elapsed, i18n.language)}</span>
            <ChevronRightIcon
              className="size-3.5 transition-transform group-open:rotate-90 motion-reduce:transition-none"
              aria-hidden="true"
            />
            <span className="sr-only">{t('api_activity.details')}</span>
          </div>
        </summary>
        <div className="border-t border-border/40 bg-muted/20 px-4 py-4">
          <dl className="grid gap-x-6 gap-y-3 text-xs @min-[42rem]/activity:grid-cols-2 @min-[58rem]/activity:grid-cols-3">
            {fields.map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="mt-1 [overflow-wrap:anywhere] font-mono text-[11px]">{value}</dd>
              </div>
            ))}
          </dl>
          {request.error_code && (
            <p className="mt-4 text-xs text-destructive">
              {t(ERROR_KEYS[request.error_code] ?? 'api_activity.unknown')}
              <span className="ml-2 font-mono text-[11px]">({request.error_code})</span>
            </p>
          )}
        </div>
      </details>
    </li>
  );
}
