import { classifyError, urlFor, type ErrorClass } from '@shared/utils/errorDocsMap';
import { ExternalLink } from './external-link';
import { buildIssueSearchUrl } from '@shared/utils/bugReportDocument';
import { Component, useEffect, useState, type ReactNode, type ErrorInfo } from 'react';
import { useTranslation } from 'react-i18next';
import {
  BotIcon,
  CheckIcon,
  ChevronRightIcon,
  CopyIcon,
  Loader2Icon,
  RotateCcwIcon,
  TriangleAlertIcon,
} from 'lucide-react';
import { scrubText } from '@shared/utils/scrub';
import { ReportBug } from './report-bug';
import { Button } from './ui/button';
import { openRepairAgent } from '@/lib/repair-agent-events';
import { captureException } from '@shared/utils/analytics';
import { captureDiagnosticException } from '@/lib/diagnostic-reports';

const MODULE_RETRY_PREFIX = 'voicestudio.moduleRetry:';
const reloadRenderer = () => window.location.reload();

function isModuleLoadError(message: string): boolean {
  return /(?:failed to fetch dynamically imported module|error loading dynamically imported module|importing a module script failed)/i.test(
    message,
  );
}

// Try Again resets the boundary first, which keeps unsaved work. A failed
// dynamic import that React.lazy or the module loader has cached (a lazy route,
// the lazy setup wizard) replays the same rejection at once; only a full
// renderer reload can request that chunk again, so a replay triggers one.
const RESET_REPLAY_MS = 2000;
let moduleErrorReset: { message: string; at: number } | null = null;

function resetReplayedModuleError(message: string): boolean {
  return (
    isModuleLoadError(message) &&
    moduleErrorReset?.message === message &&
    Date.now() - moduleErrorReset.at < RESET_REPLAY_MS
  );
}

function moduleRetryKey(message: string): string {
  return MODULE_RETRY_PREFIX + message.slice(0, 240);
}

function claimModuleRetry(message: string): string | null {
  if (!isModuleLoadError(message)) return null;
  const key = moduleRetryKey(message);
  try {
    if (sessionStorage.getItem(key) === 'attempted') return null;
    sessionStorage.setItem(key, 'pending');
    return key;
  } catch {
    return null;
  }
}

/** Whether this failure is about to reload the renderer (see the effect below),
 * so the card would only flash before the reload. Pure: claims nothing. */
function willReload(message: string): boolean {
  if (!isModuleLoadError(message)) return false;
  if (resetReplayedModuleError(message)) return true;
  try {
    return sessionStorage.getItem(moduleRetryKey(message)) !== 'attempted';
  } catch {
    return false;
  }
}

export function ErrorRecovery({
  error,
  reset,
  reload = reloadRenderer,
}: {
  error: unknown;
  reset: () => void;
  reload?: () => void;
}) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const failure = error instanceof Error ? error : new Error(String(error));
  const report = scrubText([failure.message, failure.stack].filter(Boolean).join('\n'));
  useEffect(() => {
    if (resetReplayedModuleError(failure.message)) {
      reload();
      return;
    }
    moduleErrorReset = null; // the last reset ended in a different outcome
    const retryKey = claimModuleRetry(failure.message);
    if (retryKey) {
      // A failed dynamic-import promise is cached by the module loader. Resetting
      // only the React/TanStack boundary reuses that rejection; one full reload
      // is required to request a stale or briefly unavailable chunk again. The
      // session marker survives the reload so a second failure reaches repair.
      const timer = window.setTimeout(() => {
        sessionStorage.setItem(retryKey, 'attempted');
        reload();
      }, 250);
      return () => window.clearTimeout(timer);
    }
    openRepairAgent(report, true);
  }, [failure.message, report, reload]);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);

  if (willReload(failure.message)) {
    return (
      <div className="flex h-full min-h-64 items-center justify-center p-6">
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2Icon className="size-4 animate-spin" aria-hidden="true" />
          {t('errors.reloading')}
        </p>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-64 items-center justify-center p-6">
      <section
        className="w-full max-w-md rounded-2xl border border-border bg-card p-6 shadow-sm"
        role="alert"
        aria-labelledby="error-recovery-title"
      >
        <div className="flex items-start gap-3">
          <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-destructive/10 text-destructive">
            <TriangleAlertIcon className="size-[18px]" aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1 pt-0.5">
            <h1 id="error-recovery-title" className="text-base font-semibold leading-snug">
              {t('errors.title')}
            </h1>
            <p className="text-sm text-muted-foreground">{t('errors.desc')}</p>
          </div>
        </div>

        <div className="mt-5 flex flex-wrap gap-2">
          <Button
            onClick={() => {
              moduleErrorReset = isModuleLoadError(failure.message)
                ? { message: failure.message, at: Date.now() }
                : null;
              reset();
            }}
          >
            <RotateCcwIcon />
            {t('errors.tryAgain')}
          </Button>
          <Button variant="outline" onClick={() => openRepairAgent(report, true)}>
            <BotIcon />
            {t('repairAgent.title')}
          </Button>
        </div>

        <details className="group mt-5 rounded-lg border border-border bg-muted/30">
          <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium text-muted-foreground hover:text-foreground [&::-webkit-details-marker]:hidden">
            <ChevronRightIcon
              className="size-3.5 transition-transform group-open:rotate-90"
              aria-hidden="true"
            />
            {t('common.details')}
          </summary>
          <div className="space-y-2 border-t border-border px-3 py-2">
            <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-xs">
              {scrubText(failure.message)}
            </pre>
            <Button
              size="xs"
              variant="ghost"
              onClick={() => {
                void navigator.clipboard
                  ?.writeText(report)
                  .then(() => setCopied(true))
                  .catch(() => {});
              }}
            >
              {copied ? <CheckIcon /> : <CopyIcon />}
              {copied ? t('errors.copied') : t('errors.copy')}
            </Button>
          </div>
        </details>

        <div className="mt-4 flex flex-wrap items-center gap-1 border-t border-border pt-3">
          <ExternalLink
            variant="ghost"
            href={urlFor(
              (failure as Error & { errorClass?: ErrorClass }).errorClass ?? classifyError(failure),
            )}
          >
            {t('errors.openDocs')}
          </ExternalLink>
          <ExternalLink variant="ghost" href={buildIssueSearchUrl(failure)}>
            {t('errors.searchIssues')}
          </ExternalLink>
          <ReportBug error={failure} variant="ghost" />
        </div>
      </section>
    </div>
  );
}

export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    captureDiagnosticException(error, 'renderer_crash', 'render');
    captureException(error, 'renderer:react-boundary');
    console.error('[VoiceStudio UI]', error, info.componentStack);
  }
  render() {
    return this.state.error ? (
      <ErrorRecovery error={this.state.error} reset={() => this.setState({ error: null })} />
    ) : (
      this.props.children
    );
  }
}
