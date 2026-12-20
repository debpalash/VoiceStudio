import { useState } from 'react';
import { WorkspaceSearch } from '@/components/workspace-search';
import { useTranslation } from 'react-i18next';
import { HistoryIcon, PhoneIncomingIcon, PhoneOutgoingIcon } from 'lucide-react';
import { Skeleton } from '@/components/ui/skeleton';
import { callTime, type CallRecord } from '@/lib/api/calls';
import { cn } from '@/lib/utils';
import { OutcomeBadge } from './call-parts';
import { callPhase, formatDuration } from './call-state';

export function CallHistory({
  calls,
  loading,
  selectedId,
  onSelect,
}: {
  calls: CallRecord[];
  loading: boolean;
  selectedId: string | null;
  onSelect: (call: CallRecord) => void;
}) {
  const { t, i18n } = useTranslation();
  const [query, setQuery] = useState('');
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? calls.filter((call) => [call.to_masked, call.brief].join(' ').toLowerCase().includes(needle))
    : calls;
  const format = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'short' });
  if (loading)
    return (
      <div className="space-y-2 p-3" aria-busy="true">
        {[0, 1, 2].map((key) => (
          <Skeleton key={key} className="h-16 w-full rounded-lg" />
        ))}
      </div>
    );
  if (!calls.length)
    return (
      <div
        role="status"
        className="mx-3 my-4 flex flex-col items-center gap-3 rounded-2xl border border-dashed border-border/70 bg-muted/15 px-4 py-8 text-center"
      >
        <span className="grid size-10 place-items-center rounded-xl bg-primary/10 text-primary">
          <HistoryIcon className="size-5" aria-hidden="true" />
        </span>
        <p className="max-w-xs text-pretty text-sm leading-relaxed text-muted-foreground">
          {t('calls.history_empty')}
        </p>
      </div>
    );
  return (
    <>
      <div className="sticky top-0 z-10 bg-card p-2">
        <WorkspaceSearch value={query} onChange={setQuery} />
      </div>
      {!matches.length && (
        <p role="status" className="p-4 text-center text-sm text-muted-foreground">
          {t('common.no_matches')}
        </p>
      )}
      <ul aria-label={t('calls.history')} className="space-y-1 px-2 pb-2">
        {matches.map((call) => {
          const Icon = call.direction === 'inbound' ? PhoneIncomingIcon : PhoneOutgoingIcon;
          const live = callPhase(call.status) !== 'ended' && !call.ended_at;
          const at = callTime(call.created_at);
          return (
            <li key={call.id}>
              <button
                type="button"
                aria-current={call.id === selectedId ? 'true' : undefined}
                onClick={() => onSelect(call)}
                className={cn(
                  'w-full scroll-mt-12 space-y-1.5 rounded-xl border border-transparent px-3 py-3 text-start outline-none transition-colors hover:bg-accent/55 focus-visible:ring-2 focus-visible:ring-ring',
                  call.id === selectedId &&
                    'border-primary/25 bg-primary/10 shadow-[inset_2px_0_0_var(--primary)]',
                )}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <Icon
                    aria-hidden="true"
                    className={cn(
                      'size-7 shrink-0 rounded-lg p-1.5',
                      call.direction === 'inbound'
                        ? 'bg-success/10 text-success-foreground'
                        : 'bg-primary/10 text-primary',
                    )}
                  />
                  <span className="min-w-0 flex-1 truncate font-mono text-sm">
                    {call.to_masked}
                  </span>
                  {live ? (
                    <span className="inline-flex items-center gap-1 text-xs text-primary">
                      <span
                        aria-hidden="true"
                        className="size-1.5 animate-pulse rounded-full bg-primary motion-reduce:animate-none"
                      />
                      {t('calls.live')}
                    </span>
                  ) : (
                    <OutcomeBadge outcome={call.outcome} />
                  )}
                </span>
                {call.brief && (
                  <span className="line-clamp-2 text-xs leading-relaxed [overflow-wrap:anywhere] text-muted-foreground">
                    {call.brief}
                  </span>
                )}
                <span className="flex flex-wrap gap-x-2 text-[11px] text-muted-foreground tabular-nums">
                  {at !== null && <span>{format.format(at)}</span>}
                  {call.duration_s != null && <span>· {formatDuration(call.duration_s)}</span>}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </>
  );
}
