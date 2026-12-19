import { useEffect, useRef, useState } from 'react';
import { CrashDetails } from '@/components/crash-details';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  BotIcon,
  CheckIcon,
  CopyIcon,
  FolderOpenIcon,
  RefreshCwIcon,
  SearchIcon,
  Trash2Icon,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { apiJson } from '@/lib/api/client';
import { getBridge } from '@/components/bridge';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { logSeverity, stripLogAnsi, type LogSeverity } from '@/lib/log-format';
import { openRepairAgent } from '@/lib/repair-agent-events';
import { cn } from '@/lib/utils';
import { getFrontendLogs, clearFrontendLogs } from '@shared/utils/consoleBuffer';
import { relaxWhenBackendBusy } from '@/lib/status-polling';
import { useAfterPaint } from '@/hooks/use-after-paint';
interface LogResponse {
  lines: string[];
  path?: string;
  exists?: boolean;
}
export function LogSettings() {
  // A long log is a thousand-plus lines; the page and its controls paint first.
  const linesReady = useAfterPaint();
  const { t } = useTranslation();
  const backend = useBackendStatus();
  const [source, setSource] = useState<'backend' | 'frontend'>('backend');
  const [filter, setFilter] = useState('');
  const [confirmClear, setConfirmClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState(false);
  const scroll = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const query = useQuery({
    queryKey: ['settings-logs', source],
    refetchInterval: () => relaxWhenBackendBusy(3000),
    queryFn: (): Promise<LogResponse> =>
      source === 'backend'
        ? apiJson('/system/logs?tail=1000')
        : Promise.resolve({
            lines: getFrontendLogs().map(
              (entry) => `${new Date(entry.t).toISOString()} [${entry.level}] ${entry.msg}\n`,
            ),
          }),
  });
  const lines =
    query.data?.lines ?? (source === 'backend' ? backend.logTail.map((line) => line + '\n') : []);
  const visibleLines = lines.filter((line) =>
    line.toLocaleLowerCase().includes(filter.toLocaleLowerCase()),
  );
  const text = visibleLines.map(stripLogAnsi).join('');
  const problemReport = visibleLines
    .filter((line) => ['error', 'warning'].includes(logSeverity(line)))
    .slice(-40)
    .map(stripLogAnsi)
    .join('');
  // Also once the deferred lines mount, or Logs opens at the oldest line.
  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [text, linesReady]);
  const clear = async () => {
    setBusy(true);
    setFailed(false);
    try {
      if (source === 'frontend') clearFrontendLogs();
      else await apiJson('/system/logs/clear', { method: 'POST' });
      await query.refetch();
      setConfirmClear(false);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="flex h-full min-h-0 min-w-0 flex-col" aria-label={t('settings.logs')}>
      <CrashDetails />
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border/50 px-3 py-2">
        <div className="inline-flex max-w-full flex-wrap items-center gap-0.5 rounded-lg bg-muted/60 p-0.5">
          {(['backend', 'frontend'] as const).map((item) => (
            <Button
              key={item}
              size="sm"
              variant={source === item ? 'secondary' : 'ghost'}
              className="min-h-7 h-auto max-w-full whitespace-normal rounded-md px-2.5 py-1 text-xs"
              aria-pressed={source === item}
              onClick={() => {
                setSource(item);
                setCopied(false);
                setConfirmClear(false);
                setFailed(false);
                follow.current = true;
              }}
            >
              {t('common.' + item)}
            </Button>
          ))}
        </div>
        <label className="flex h-8 min-w-36 flex-1 items-center gap-2 rounded-lg border border-border/60 px-2.5 focus-within:border-ring">
          <SearchIcon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
          <Input
            type="search"
            aria-label={t('common.search')}
            placeholder={t('common.search')}
            value={filter}
            onChange={(event) => {
              setFilter(event.target.value);
              setCopied(false);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setFilter('');
                setCopied(false);
              }
            }}
            className="h-7 min-w-0 border-0 bg-transparent p-0 text-xs shadow-none focus-visible:ring-0 dark:bg-transparent"
          />
        </label>
        <div className="ms-auto flex max-w-full flex-wrap items-center gap-0.5">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('repairAgent.title')}
            title={t('repairAgent.title')}
            disabled={!problemReport}
            onClick={() => openRepairAgent(problemReport)}
          >
            <BotIcon />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('common.refresh')}
            title={t('common.refresh')}
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            <RefreshCwIcon className={query.isFetching ? 'animate-spin' : undefined} />
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t(copied ? 'transcriptions.copied' : 'logs.copy_visible')}
            title={t(copied ? 'transcriptions.copied' : 'logs.copy_visible')}
            disabled={!text}
            onClick={() => {
              setFailed(false);
              void navigator.clipboard
                .writeText(text)
                .then(() => setCopied(true))
                .catch(() => setFailed(true));
            }}
          >
            {copied ? <CheckIcon className="text-success" /> : <CopyIcon />}
          </Button>
          {query.data?.exists && query.data.path && getBridge() && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={t('common.open')}
              title={t('common.open') + ' · ' + query.data.path}
              onClick={() => {
                void getBridge()
                  ?.files.revealPath(query.data!.path!)
                  .catch(() => setFailed(true));
              }}
            >
              <FolderOpenIcon />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t('common.clear')}
            title={t('common.clear')}
            onClick={() => setConfirmClear(true)}
          >
            <Trash2Icon />
          </Button>
        </div>
      </div>
      {confirmClear && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-warning/20 bg-warning/5 px-4 py-2 text-sm">
          <p className="me-auto">
            {t(
              source === 'frontend'
                ? 'settings.clear_frontend_confirm'
                : 'settings.clear_backend_confirm',
            )}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy} onClick={() => void clear()}>
              {t('common.clear')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => setConfirmClear(false)}
            >
              {t('common.cancel')}
            </Button>
          </div>
        </div>
      )}
      {(failed || query.isError) && (
        <p
          role="alert"
          className="shrink-0 border-b border-destructive/20 bg-destructive/5 px-4 py-2 text-sm text-destructive"
        >
          {t('common.error')}
        </p>
      )}
      <div
        ref={scroll}
        role="log"
        aria-live="off"
        aria-label={t('settings.logs')}
        tabIndex={0}
        className="studio-scrollbar min-h-0 min-w-0 flex-1 overflow-auto whitespace-pre-wrap break-words border-0 bg-muted/10 p-3 font-mono text-xs leading-5 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/40"
        onScroll={(event) => {
          const element = event.currentTarget;
          follow.current = element.scrollHeight - element.scrollTop - element.clientHeight < 32;
        }}
      >
        {!linesReady && visibleLines.length > 0 ? (
          <span className="block px-2 text-muted-foreground">{t('preferences.loading')}</span>
        ) : visibleLines.length > 0 ? (
          visibleLines.map((line, index) => {
            const severity = logSeverity(line);
            const severityStyle: Record<LogSeverity, string> = {
              error: 'border-destructive/70 bg-destructive/8 text-destructive-foreground',
              warning: 'border-warning/70 bg-warning/8 text-warning-foreground',
              success: 'border-success/50 text-success-foreground',
              debug: 'border-transparent text-muted-foreground',
              info: 'border-transparent text-foreground/85',
            };
            return (
              <span
                key={`${index}-${line.slice(0, 24)}`}
                data-severity={severity}
                className={cn(
                  'block min-h-5 rounded-r-sm border-l-2 px-2',
                  severityStyle[severity],
                )}
              >
                {stripLogAnsi(line).replace(/\r?\n$/, '') || ' '}
              </span>
            );
          })
        ) : (
          <p className="px-2 py-3 font-sans text-sm text-muted-foreground">
            {filter && lines.length
              ? t('common.no_matches')
              : t(source === 'frontend' ? 'logs.empty_frontend' : 'logs.empty_backend')}
          </p>
        )}
      </div>
    </section>
  );
}
